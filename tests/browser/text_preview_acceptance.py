"""Real Chromium text checks and elapsed interaction measurements, loopback only."""

import hashlib
import json
import os
import re
import sys
from pathlib import Path
import socket
import subprocess
import time
import urllib.request

from playwright.sync_api import sync_playwright, expect

TREE = Path(__file__).resolve().parents[2]
ROOT = Path(os.environ["STARDIVE_APP_DATA_DIR"]).resolve()
assert ROOT != TREE and TREE not in ROOT.parents
ROOT.mkdir(parents=True, exist_ok=True)
env = {
    k: v
    for k, v in os.environ.items()
    if not k.startswith(("STARDRIVE_", "STARDIVE_", "NICEGUI_"))
}
env.update(
    STARDIVE_APP_DATA_DIR=str(ROOT),
    STARDRIVE_APP_DATA_DIR=str(ROOT),
    STARDRIVE_APP_SECRET="synthetic-component-test-only",
    PYTHONPATH=str(TREE),
)
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
env["FIXTURE_PORT"] = str(port)
env.pop("PYTEST_CURRENT_TEST", None)
# The trusted runner supplies unmodified upstream 11.11.1 browser assets.
# Never fetch resources from the browser or substitute a mock highlighter.
assets = Path(os.environ["STARDRIVE_BROWSER_HIGHLIGHT_ASSETS"])
highlight_js = (assets / "highlight.min.js").read_bytes()
highlight_css = (assets / "github.min.css").read_bytes()
assert highlight_js and highlight_css, "Fixed highlight.js assets are required"
(ROOT / "text-preview-highlight-assets.json").write_text(
    json.dumps(
        {
            "version": "11.11.1",
            "sha256": {
                "highlight.min.js": hashlib.sha256(highlight_js).hexdigest(),
                "github.min.css": hashlib.sha256(highlight_css).hexdigest(),
            },
        },
        indent=2,
    )
)


def expect_located_match(preview, query, index):
    """Check the actual source range, without consulting the finder state.

    Playwright visibility alone accepts off-screen elements. Require the first
    source rectangle inside the scrollport and browser viewport, and every
    marker rectangle to coincide with the independently reconstructed range.
    Poll because switch state and NiceGUI's local JS arrive asynchronously.
    """
    preview.page.wait_for_function(
        r"""({id, query, index}) => {
            const root = document.getElementById(id), code = root.querySelector('code');
            const text = code.textContent;
            const offsets = [...text.matchAll(new RegExp(query, 'gu'))].map(m => m.index);
            if (offsets.length !== 3) return false;
            const start = offsets[index], end = start + query.length;
            const walker = document.createTreeWalker(code, NodeFilter.SHOW_TEXT);
            const nodes = []; while (walker.nextNode()) nodes.push(walker.currentNode);
            const boundary = offset => {
                for (const node of nodes) {
                    if (offset <= node.length) return [node, offset];
                    offset -= node.length;
                }
                throw new Error('Source boundary missing');
            };
            const range = document.createRange();
            range.setStart(...boundary(start)); range.setEnd(...boundary(end));
            if (range.toString() !== query) return false;
            const rects = [...range.getClientRects()].filter(r => r.width && r.height);
            const markers = [...root.querySelectorAll('.stardrive-find-marker')]
                .map(e => e.getBoundingClientRect()).filter(r => r.width && r.height);
            if (!rects.length || rects.length !== markers.length) return false;
            const aligned = rects.every((r, i) => ['left','top','width','height']
                .every(key => Math.abs(r[key] - markers[i][key]) < 2));
            const bounds = root.getBoundingClientRect(), first = rects[0];
            return aligned && first.top >= Math.max(bounds.top, 0)
                && first.bottom <= Math.min(bounds.top + root.clientHeight, innerHeight)
                && first.left >= Math.max(bounds.left, 0)
                && first.right <= Math.min(bounds.left + root.clientWidth, innerWidth);
        }""",
        arg={"id": preview.get_attribute("id"), "query": query, "index": index},
    )


def expect_line_alignment(code):
    """Poll all logical lines against independent source ranges after reflow."""
    code.page.wait_for_function(
        r"""id => {
            const code = document.getElementById(id).querySelector('code');
            const lines = [...code.parentElement.querySelectorAll('.stardrive-text-line')];
            const walker = document.createTreeWalker(code, NodeFilter.SHOW_TEXT);
            const nodes = []; while (walker.nextNode()) nodes.push(walker.currentNode);
            const text = code.textContent; let offset = 0;
            const aligned = lines.every((line, i) => {
                let consumed = 0, start;
                for (const node of nodes) {
                    if (offset < consumed + node.length) { start = [node, offset-consumed]; break; }
                    consumed += node.length;
                }
                offset += text.split('\n')[i].length + 1;
                if (!start) return true;
                const range = document.createRange(); range.setStart(...start);
                range.setEnd(start[0], start[1]+1);
                return Math.abs(range.getBoundingClientRect().top-line.getBoundingClientRect().top) < 4;
            });
            const style = getComputedStyle(code);
            const total = lines.reduce((sum, line) => sum+line.getBoundingClientRect().height, 0);
            return lines.length && aligned && Math.abs(code.getBoundingClientRect().height
                - parseFloat(style.paddingTop)-parseFloat(style.paddingBottom)-total) < 2;
        }""",
        arg=code.locator("xpath=../..").get_attribute("id"),
    )


results = []
url = f"http://127.0.0.1:{port}"
with (ROOT / "text-preview-browser.log").open("w") as log:
    process = subprocess.Popen(
        [
            os.environ["STARDRIVE_BROWSER_APP_PYTHON"],
            str(TREE / "tests/browser/text_preview_app.py"),
        ],
        cwd=ROOT,
        env=env,
        stdout=log,
        stderr=log,
    )
    try:
        for _ in range(200):
            try:
                urllib.request.urlopen(url, timeout=1).close()
                break
            except OSError:
                assert process.poll() is None, "Fixture exited"
                time.sleep(0.1)
        else:
            raise AssertionError("Fixture startup timeout")
        with sync_playwright() as pw:
            options = {"headless": True}
            if os.environ.get("STARDRIVE_BROWSER_CHROMIUM"):
                options["executable_path"] = os.environ["STARDRIVE_BROWSER_CHROMIUM"]
            browser = pw.chromium.launch(**options)
            for highlight_mode in ("loaded", "failed"):
                for width, height in ((1440, 900), (390, 844)):
                    context = browser.new_context(
                        viewport={"width": width, "height": height},
                        permissions=["clipboard-read", "clipboard-write"],
                    )

                    # Fulfill only the two exact pinned CDN URLs from local bytes.
                    # All other non-loopback traffic remains blocked in both modes.
                    delayed_scripts = []
                    delay_highlight = False

                    def route_resource(route):
                        requested = route.request.url
                        prefix = "https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.11.1/"
                        resources = {
                            prefix
                            + "highlight.min.js": (
                                highlight_js,
                                "application/javascript",
                            ),
                            prefix
                            + "styles/github.min.css": (highlight_css, "text/css"),
                        }
                        if requested.startswith(url + "/"):
                            route.continue_()
                        elif highlight_mode == "loaded" and requested in resources:
                            body, content_type = resources[requested]
                            if delay_highlight and requested.endswith(
                                "/highlight.min.js"
                            ):
                                delayed_scripts.append(route)
                            else:
                                route.fulfill(body=body, content_type=content_type)
                        else:
                            route.abort()

                    context.route("**/*", route_resource)
                    page = context.new_page()
                    page.goto(url)
                    for sample in ("empty.txt", "sample.py", "dense.txt", "large.txt"):
                        started = time.monotonic()
                        page.get_by_role("button", name=sample, exact=True).click()
                        dialog = page.get_by_role("dialog")
                        expect(dialog).to_be_visible()
                        code = dialog.locator("code")
                        expect(code).to_be_visible()
                        page.wait_for_function(
                            "!!document.getElementById('stardrive-highlight-style')"
                        )
                        if sample == "sample.py":
                            if highlight_mode == "loaded":
                                expect(code).to_have_attribute(
                                    "data-highlighted", "yes"
                                )
                                expect(code.locator(".hljs-string")).not_to_have_count(
                                    0
                                )
                                assert page.evaluate("hljs.versionString") == "11.11.1"
                                expect(
                                    page.locator("#stardrive-highlight-theme")
                                ).to_have_attribute(
                                    "href",
                                    "https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.11.1/styles/github.min.css",
                                )
                                # A CDN stylesheet is cross-origin even when
                                # fulfilled locally. Check its actual rendered
                                # effect without reading protected cssRules.
                                expect(code.locator(".hljs-string").first).to_have_css(
                                    "color", "rgb(3, 47, 98)"
                                )
                            else:
                                assert (
                                    page.evaluate("typeof window.hljs") == "undefined"
                                )
                                assert code.locator('[class^="hljs-"]').count() == 0
                        opened = time.monotonic() - started
                        original = (
                            (ROOT / "text-preview-fixture" / sample)
                            .read_bytes()[: 1024 * 1024]
                            .decode("utf-8", errors="replace")
                        )
                        # HTML parsers normalize CRLF; clipboard has the same browser
                        # newline normalization, and must contain no generated numbers.
                        expected = original.replace("\r\n", "\n").replace("\r", "\n")
                        assert code.text_content() == expected
                        numbered = dialog.get_by_role(
                            "switch", name="Line numbers", exact=True
                        )
                        wrap = dialog.get_by_role(
                            "switch", name="Wrap lines", exact=True
                        )
                        preview = dialog.locator(".stardrive-code-preview")
                        find = dialog.get_by_role(
                            "textbox", name="Find in preview", exact=True
                        )
                        status = dialog.get_by_role("status")
                        expect(status).to_have_text("Enter text to find.")
                        searched = time.monotonic()
                        find.fill("absent synthetic query")
                        expect(status).to_have_text("No matches.")
                        if sample == "sample.py":
                            find.fill('print("中文')
                            expect(status).to_have_text("1 of 1 matches")
                            find.fill("PRINT")
                            expect(status).to_have_text("No matches.")
                            find.fill("αβ")
                            expect(status).to_have_text("1 of 100 matches")
                            dialog.get_by_role(
                                "button", name="Previous match", exact=True
                            ).click()
                            expect(status).to_have_text("100 of 100 matches")
                            dialog.get_by_role(
                                "button", name="Next match", exact=True
                            ).click()
                            expect(status).to_have_text("1 of 100 matches")
                            find.focus()
                            find.press("Enter")
                            expect(status).to_have_text("2 of 100 matches")
                            find.fill(" ")
                            expect(status).to_have_text(
                                f"1 of {expected.count(' ')} matches"
                            )
                            find.fill("中文 <>&")
                            expect(status).to_have_text("1 of 1 matches")
                            expect(
                                preview.locator(".stardrive-find-marker")
                            ).not_to_have_count(0)
                            assert code.text_content() == expected
                            find.fill("定位目标")
                            expect(status).to_have_text("1 of 3 matches")
                            expect_located_match(preview, "定位目标", 0)
                            first_scroll = preview.evaluate("e => e.scrollTop")
                            previous = dialog.get_by_role(
                                "button", name="Previous match", exact=True
                            )
                            next_match = dialog.get_by_role(
                                "button", name="Next match", exact=True
                            )
                            previous.click()
                            expect(status).to_have_text("3 of 3 matches")
                            expect_located_match(preview, "定位目标", 2)
                            assert (
                                preview.evaluate("e => e.scrollTop")
                                > first_scroll + height
                            )
                            next_match.click()
                            expect(status).to_have_text("1 of 3 matches")
                            expect_located_match(preview, "定位目标", 0)
                            next_match.click()
                            expect(status).to_have_text("2 of 3 matches")
                            expect_located_match(preview, "定位目标", 1)
                            # Keep the query active through every layout change.
                            wrap.click()
                            expect(wrap).to_be_checked()
                            expect(preview).to_have_class(
                                re.compile(".*stardrive-code-preview-wrap.*")
                            )
                            expect_located_match(preview, "定位目标", 1)
                            for resized in ((640, 720), (390, 844), (1440, 900)):
                                page.set_viewport_size(
                                    {"width": resized[0], "height": resized[1]}
                                )
                                expect_located_match(preview, "定位目标", 1)
                                expect_line_alignment(code)
                                expect(status).to_have_text("2 of 3 matches")
                            page.set_viewport_size({"width": width, "height": height})
                            expect_located_match(preview, "定位目标", 1)
                            expect_line_alignment(code)
                            numbered.click()
                            expect(numbered).not_to_be_checked()
                            expect(preview).not_to_have_class(
                                re.compile(".*stardrive-code-preview-numbered.*")
                            )
                            expect_located_match(preview, "定位目标", 1)
                            numbered.click()
                            expect(numbered).to_be_checked()
                            expect(preview).to_have_class(
                                re.compile(".*stardrive-code-preview-numbered.*")
                            )
                            expect_located_match(preview, "定位目标", 1)
                            next_match.click()
                            expect(status).to_have_text("3 of 3 matches")
                            expect_located_match(preview, "定位目标", 2)
                            next_match.click()
                            expect(status).to_have_text("1 of 3 matches")
                            expect_located_match(preview, "定位目标", 0)
                            previous.click()
                            expect(status).to_have_text("3 of 3 matches")
                            expect_located_match(preview, "定位目标", 2)
                            wrap.click()
                            expect(wrap).not_to_be_checked()
                            expect(preview).not_to_have_class(
                                re.compile(".*stardrive-code-preview-wrap.*")
                            )
                            expect_located_match(preview, "定位目标", 2)
                            assert code.text_content() == expected
                        elif sample == "large.txt":
                            find.fill("aa")
                            expect(status).to_have_text("1 of 524288 matches")
                            dialog.get_by_role(
                                "button", name="Previous match", exact=True
                            ).click()
                            expect(status).to_have_text("524288 of 524288 matches")
                            assert preview.evaluate("e => e.scrollLeft > 0")
                        search_seconds = time.monotonic() - searched
                        find.focus()
                        find.press("Escape")
                        expect(find).to_have_value("")
                        expect(status).to_have_text("Enter text to find.")
                        expect(dialog).to_be_visible()
                        expect(preview.locator(".stardrive-find-marker")).to_have_count(
                            0
                        )
                        find.evaluate("e => e.blur()")
                        toggle_seconds = None
                        if sample in ("dense.txt", "large.txt"):
                            expect(numbered).to_be_disabled()
                            expect(
                                dialog.get_by_text(
                                    "Line numbers are unavailable for this large preview.",
                                    exact=True,
                                )
                            ).to_be_visible()
                            assert dialog.locator(".stardrive-text-line").count() == 0
                            expect(
                                dialog.get_by_text(
                                    "Preview is limited to the first 1 MB.", exact=True
                                )
                            ).to_be_visible()
                        else:
                            expect(numbered).to_be_checked()
                            assert dialog.locator(
                                ".stardrive-text-line"
                            ).count() == len(expected.split("\n"))
                            toggled = time.monotonic()
                            # NiceGUI loopback switches update via the server. Click
                            # first, then wait for the authoritative ARIA state.
                            numbered.click()
                            expect(numbered).not_to_be_checked()
                            expect(preview).not_to_have_class(
                                re.compile(".*stardrive-code-preview-numbered.*")
                            )
                            numbered.click()
                            expect(numbered).to_be_checked()
                            expect(preview).to_have_class(
                                re.compile(".*stardrive-code-preview-numbered.*")
                            )
                            toggle_seconds = time.monotonic() - toggled
                            # Exercise Quasar's native keyboard activation as well
                            # as pointer activation, waiting for both server state
                            # and the local preview update after each transition.
                            numbered.focus()
                            numbered.press("Space")
                            expect(numbered).not_to_be_checked()
                            expect(preview).not_to_have_class(
                                re.compile(".*stardrive-code-preview-numbered.*")
                            )
                            numbered.press("Space")
                            expect(numbered).to_be_checked()
                            expect(preview).to_have_class(
                                re.compile(".*stardrive-code-preview-numbered.*")
                            )
                            wrap.click()
                            expect(wrap).to_be_checked()
                            expect(preview).to_have_class(
                                re.compile(".*stardrive-code-preview-wrap.*")
                            )
                            # Compare each mirror line against a range in the intact
                            # code, including the final empty line and wrapped line.
                            alignment = code.evaluate(
                                """e => {
                              const lines=[...e.parentElement.querySelectorAll('.stardrive-text-line')];
                              const walker=document.createTreeWalker(e,NodeFilter.SHOW_TEXT);
                              const nodes=[]; while(walker.nextNode()) nodes.push(walker.currentNode);
                              const text=e.textContent; let offset=0;
                              const drift = [];
                              lines.forEach((line,i)=>{
                                const content=text.split('\\n')[i];
                                let n=0, start;
                                for(const node of nodes){ if(offset<n+node.length){start=[node,offset-n];break;} n+=node.length; }
                                const lineRect=line.getBoundingClientRect();
                                const lineHeight=parseFloat(getComputedStyle(e).lineHeight);
                                if(start){const r=document.createRange();r.setStart(...start);r.setEnd(start[0],Math.min(start[1]+1,start[0].length));
                                  const rect=r.getBoundingClientRect(); if(Math.abs(rect.top-lineRect.top)>lineHeight/2)drift.push({line:i+1,source:rect.top,mirror:lineRect.top,lineHeight});}
                                offset+=content.length+1;
                              });
                              const padding=parseFloat(getComputedStyle(e).paddingTop)+parseFloat(getComputedStyle(e).paddingBottom);
                              const measured=lines.reduce((sum,line)=>sum+line.getBoundingClientRect().height,0);
                              return {drift, heightDelta:e.getBoundingClientRect().height-padding-measured,
                                lineCount:lines.length, lineHeight:getComputedStyle(e).lineHeight};

                            }"""
                            )
                            assert not alignment["drift"], alignment
                            assert abs(alignment["heightDelta"]) < 2, alignment
                            # Every mirror box must follow the source geometry,
                            # including the long highlighted line and terminal blank.
                            assert code.evaluate(
                                """e => [...e.parentElement.querySelectorAll('.stardrive-text-line')]
                                    .every(line => parseFloat(line.style.height) >=
                                        parseFloat(getComputedStyle(e).lineHeight) - 1)"""
                            )
                            if sample == "sample.py":
                                code.evaluate(
                                    "e => {const s=getSelection();s.removeAllRanges();const r=document.createRange();r.selectNodeContents(e);s.addRange(r);}"
                                )
                                # DOM ranges retain terminal newlines that rendered
                                # Selection.toString can omit. The actual clipboard
                                # must still contain every selected source character.
                                assert (
                                    page.evaluate(
                                        "getSelection().getRangeAt(0).toString()"
                                    )
                                    == expected
                                )
                                page.keyboard.press(
                                    "Meta+c"
                                    if sys.platform == "darwin"
                                    else "Control+c"
                                )
                                assert (
                                    page.evaluate("navigator.clipboard.readText()")
                                    == expected
                                )
                                code.evaluate(
                                    """e => {
                                        const walker = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
                                        const first = walker.nextNode();
                                        const range = document.createRange();
                                        range.setStart(first, 0);
                                        let remaining = 12, node = first;
                                        while (node && remaining > node.length) {
                                            remaining -= node.length;
                                            node = walker.nextNode();
                                        }
                                        if (!node) throw new Error('Partial selection exceeds text');
                                        range.setEnd(node, remaining);
                                        const selection = getSelection();
                                        selection.removeAllRanges(); selection.addRange(range);
                                    }"""
                                )
                                page.keyboard.press(
                                    "Meta+c"
                                    if sys.platform == "darwin"
                                    else "Control+c"
                                )
                                assert (
                                    page.evaluate("navigator.clipboard.readText()")
                                    == expected[:12]
                                )
                                page.screenshot(
                                    path=str(
                                        ROOT
                                        / f"text-preview-{highlight_mode}-{width}.png"
                                    )
                                )
                        page.keyboard.press("Escape")
                        expect(dialog).not_to_be_visible()
                        page.get_by_role("button", name=sample, exact=True).click()
                        expect(dialog).to_be_visible()
                        expect(
                            dialog.get_by_role(
                                "textbox", name="Find in preview", exact=True
                            )
                        ).to_have_value("")
                        expect(
                            dialog.get_by_role("switch", name="Wrap lines", exact=True)
                        ).not_to_be_checked()
                        if sample in ("empty.txt", "sample.py"):
                            expect(
                                dialog.get_by_role(
                                    "switch", name="Line numbers", exact=True
                                )
                            ).to_be_checked()
                        page.keyboard.press("Escape")
                        expect(dialog).not_to_be_visible()
                        results.append(
                            dict(
                                highlight_mode=highlight_mode,
                                viewport=[width, height],
                                sample=sample,
                                success=True,
                                open_seconds=opened,
                                search_task_seconds=search_seconds,
                                toggle_roundtrip_seconds=toggle_seconds,
                                task_seconds=time.monotonic() - started,
                            )
                        )
                    if highlight_mode == "loaded":
                        # Hold the real upstream script until an active wrapped
                        # query exists, then check geometry without another input.
                        delay_highlight = True
                        delayed = context.new_page()
                        delayed.goto(url)
                        with delayed.expect_request(
                            "https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.11.1/highlight.min.js"
                        ):
                            delayed.get_by_role(
                                "button", name="sample.py", exact=True
                            ).click()
                        dd = delayed.get_by_role("dialog")
                        dc = dd.locator("code")
                        dp = dd.locator(".stardrive-code-preview")
                        df = dd.get_by_role(
                            "textbox", name="Find in preview", exact=True
                        )
                        df.fill("定位目标")
                        dd.get_by_role("button", name="Next match", exact=True).click()
                        dd.get_by_role("switch", name="Wrap lines", exact=True).click()
                        expect_located_match(dp, "定位目标", 1)
                        expect_line_alignment(dc)
                        assert (
                            delayed_scripts
                        ), "Expected a pending real highlight script"
                        expect(dc).not_to_have_attribute("data-highlighted", "yes")
                        delayed_scripts.pop().fulfill(
                            body=highlight_js, content_type="application/javascript"
                        )
                        expect(dc).to_have_attribute("data-highlighted", "yes")
                        expect_located_match(dp, "定位目标", 1)
                        expect_line_alignment(dc)
                        # Keep a detached reference solely to verify observer cleanup.
                        dp.evaluate("e => { window.closedPreview = e; }")
                        df.focus()
                        df.press("Escape")
                        df.evaluate("e => e.blur()")
                        delayed.keyboard.press("Escape")
                        expect(dd).not_to_be_visible()
                        delayed.wait_for_function(
                            "!window.closedPreview._disposeTextLayout && !window.closedPreview._textFind"
                        )
                        delayed.get_by_role(
                            "button", name="sample.py", exact=True
                        ).click()
                        expect(
                            dd.get_by_role(
                                "textbox", name="Find in preview", exact=True
                            )
                        ).to_have_value("")
                        expect(dd.get_by_role("status")).to_have_text(
                            "Enter text to find."
                        )
                        delayed.close()
                        delay_highlight = False
                    recovery = time.monotonic()
                    page.get_by_role("button", name="missing.txt", exact=True).click()
                    expect(
                        page.get_by_text("Synthetic read failure", exact=True)
                    ).to_be_visible()
                    page.get_by_role("button", name="sample.py", exact=True).click()
                    expect(page.get_by_role("dialog").locator("code")).to_be_visible()
                    results.append(
                        dict(
                            highlight_mode=highlight_mode,
                            viewport=[width, height],
                            sample="recovery",
                            success=True,
                            recovery_seconds=time.monotonic() - recovery,
                        )
                    )
                    # A second client must retain default switches independently.
                    other = context.new_page()
                    other.goto(url)
                    other.get_by_role("button", name="sample.py", exact=True).click()
                    client_switch = page.get_by_role("dialog").get_by_role(
                        "switch", name="Line numbers", exact=True
                    )
                    client_switch.click()
                    expect(client_switch).not_to_be_checked()
                    expect(
                        other.get_by_role("dialog").get_by_role(
                            "switch", name="Line numbers", exact=True
                        )
                    ).to_be_checked()
                    context.close()
            browser.close()
    finally:
        process.terminate()
        process.wait(timeout=10)
        (ROOT / "text-preview-results.json").write_text(json.dumps(results, indent=2))
