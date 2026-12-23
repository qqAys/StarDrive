"""Opt-in real Chromium regression for MediaDialog; uses a separate tools env."""

import json
import os
from pathlib import Path
import socket
import subprocess
import time
import urllib.request

from playwright.sync_api import sync_playwright, expect

TREE = Path(__file__).resolve().parents[2]
ROOT = Path(os.environ["STARDIVE_APP_DATA_DIR"]).resolve()
if ROOT == TREE or TREE in ROOT.parents:
    raise ValueError("Browser samples must be outside the source tree")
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
url = f"http://127.0.0.1:{port}"
results = []
with (ROOT / "image-preview-browser.log").open("w") as log:
    env.pop("PYTEST_CURRENT_TEST", None)
    process = subprocess.Popen(
        [
            os.environ["STARDRIVE_BROWSER_APP_PYTHON"],
            str(TREE / "tests/browser/image_preview_app.py"),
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
                if process.poll() is not None:
                    raise RuntimeError("Fixture exited; inspect browser log")
                time.sleep(0.1)
        else:
            raise RuntimeError("Fixture startup timeout")
        with sync_playwright() as pw:
            options = {"headless": True}
            if os.environ.get("STARDRIVE_BROWSER_CHROMIUM"):
                options["executable_path"] = os.environ["STARDRIVE_BROWSER_CHROMIUM"]
            browser = pw.chromium.launch(**options)
            for width, height in ((1440, 900), (390, 844)):
                context = browser.new_context(
                    viewport={"width": width, "height": height}, has_touch=width == 390
                )
                page = context.new_page()
                errors = []
                failed_images = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on(
                    "response",
                    lambda r: (
                        failed_images.append(r.url)
                        if r.status == 404 and "/synthetic/missing.png" in r.url
                        else None
                    ),
                )
                page.goto(url)
                for backend in ("LocalStorage", "AliyunOSSStorage"):
                    for sample in ("wide", "tall", "small", "missing"):
                        started = time.monotonic()
                        if backend == "AliyunOSSStorage" and sample == "missing":
                            with page.expect_response(
                                lambda r: "/synthetic/missing.png" in r.url
                            ) as failed:
                                page.get_by_role(
                                    "button", name=f"{backend}/{sample}", exact=True
                                ).click()
                            assert failed.value.status == 404
                        else:
                            page.get_by_role(
                                "button", name=f"{backend}/{sample}", exact=True
                            ).click()
                        dialog = page.get_by_role("dialog")
                        expect(dialog).to_be_visible()
                        container = dialog.locator(".sd-preview")
                        # QDialog scales during entry. Measure the normal layout
                        # after its animation, not a transient transformed box.
                        page.wait_for_function(
                            "id => { const e=document.getElementById(id); return Math.abs(e.getBoundingClientRect().width-e.offsetWidth)<1; }",
                            arg=container.get_attribute("id"),
                        )
                        metadata = container.locator(":scope > .q-card__section")
                        expect(metadata).to_have_count(0)
                        bar = container.locator(".sd-preview-bar")
                        expect(
                            bar.get_by_role("button", name="Zoom in")
                        ).to_be_visible()
                        info = bar.get_by_role("button", name="Image Information")
                        if backend == "LocalStorage":
                            info.click()
                            expect(page.locator(".sd-image-info")).to_contain_text(
                                "File size"
                            )
                            page.keyboard.press("Escape")
                            expect(page.locator(".sd-image-info")).not_to_be_visible()
                        else:
                            expect(info).to_have_count(0)
                        expect(
                            dialog.get_by_role("button", name="Enter fullscreen")
                        ).to_have_count(0)
                        if backend == "LocalStorage" and sample == "wide":
                            page.screenshot(
                                path=str(ROOT / f"image-preview-dialog-{width}.png")
                            )
                        for control in ("Zoom in", "Close"):
                            dialog.get_by_role(
                                "button", name=control, exact=True
                            ).focus()
                            page.keyboard.press("Escape")
                            expect(dialog).not_to_be_visible()
                            page.get_by_role(
                                "button", name=f"{backend}/{sample}", exact=True
                            ).click()
                            expect(dialog).to_be_visible()
                        zoom = dialog.get_by_role("button", name="Zoom in", exact=True)
                        expect(
                            dialog.get_by_role("button", name="Zoom out", exact=True)
                        ).to_be_disabled()
                        if sample != "missing":
                            expect(dialog.locator("img")).to_have_js_property(
                                "complete", True
                            )
                            assert dialog.locator("img").evaluate(
                                "e => e.naturalWidth > 0"
                            )
                        # Focused Space must zoom rather than close the dialog.
                        zoom.focus()
                        zoom.press("Space")
                        expect(dialog.get_by_text("150%", exact=True)).to_be_visible()
                        for _ in range(5):
                            zoom.click()
                        expect(zoom).to_be_disabled()
                        viewport = dialog.locator("div.overflow-auto")
                        assert viewport.evaluate(
                            "e => e.scrollWidth > e.clientWidth || e.scrollHeight > e.clientHeight"
                        )
                        viewport.evaluate("e=>e.scrollTo(0,0)")
                        box = viewport.bounding_box()
                        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
                        page.mouse.move(x, y)
                        page.mouse.down()
                        page.mouse.move(x - 64, y - 60, steps=8)
                        page.mouse.up()
                        # A wide image can have only a few pixels of vertical travel on a phone.
                        dragged = """e=>
                            e.scrollLeft >= Math.min(30,e.scrollWidth-e.clientWidth) &&
                            e.scrollTop >= Math.min(30,e.scrollHeight-e.clientHeight)"""
                        assert viewport.evaluate(dragged)
                        if width == 390 and sample == "wide":
                            # Quasar finishes mouse gestures asynchronously before a new touch.
                            page.wait_for_timeout(150)
                            viewport.evaluate("e=>e.scrollTo(0,0)")
                            session = context.new_cdp_session(page)
                            for kind, offset in [
                                ("touchStart", 0),
                                ("touchMove", 20),
                                ("touchMove", 70),
                                ("touchMove", 100),
                                ("touchEnd", None),
                            ]:
                                session.send(
                                    "Input.dispatchTouchEvent",
                                    {
                                        "type": kind,
                                        "touchPoints": (
                                            []
                                            if offset is None
                                            else [{"x": x - offset, "y": y - offset}]
                                        ),
                                    },
                                )
                            session.detach()
                            assert viewport.evaluate(dragged)
                        if sample != "missing":
                            assert viewport.evaluate(
                                """e=>{
                              const img = e.querySelector("img");
                              const ratio = img.naturalWidth / img.naturalHeight;
                              const width = Math.min(e.clientWidth, e.clientHeight*ratio)*4;
                              return Math.abs(e.scrollWidth-Math.max(width,e.clientWidth))<2 &&
                                Math.abs(e.scrollHeight-Math.max(width/ratio,e.clientHeight))<2;
                            }"""
                            )
                        # All four corners of the image layout box remain reachable.
                        for x, y in ((0, 0), (1, 0), (1, 1), (0, 1)):
                            assert viewport.evaluate(
                                "(e,p) => { e.scrollLeft=p[0]*e.scrollWidth; e.scrollTop=p[1]*e.scrollHeight; return (p[0] ? Math.abs(e.scrollLeft+e.clientWidth-e.scrollWidth)<2 : e.scrollLeft===0) && (p[1] ? Math.abs(e.scrollTop+e.clientHeight-e.scrollHeight)<2 : e.scrollTop===0); }",
                                [x, y],
                            )
                        if backend == "AliyunOSSStorage" and sample == "missing":
                            assert failed_images
                        dialog.get_by_role(
                            "button", name="Fit to window", exact=True
                        ).click()
                        expect(dialog.get_by_text("100%", exact=True)).to_be_visible()
                        close = dialog.get_by_role("button", name="Close", exact=True)
                        box = close.bounding_box()
                        assert (
                            box and box["y"] >= 0 and box["y"] + box["height"] <= height
                        )
                        close.click()
                        expect(dialog).not_to_be_visible()
                        page.get_by_role(
                            "button", name=f"{backend}/{sample}", exact=True
                        ).click()
                        expect(
                            page.get_by_role("dialog").get_by_text("100%", exact=True)
                        ).to_be_visible()
                        page.get_by_role("dialog").get_by_role(
                            "button", name="Close", exact=True
                        ).click()
                        results.append(
                            {
                                "viewport": [width, height],
                                "backend": backend,
                                "sample": sample,
                                "success": True,
                                "task_seconds": time.monotonic() - started,
                            }
                        )
                # Independent pages own separate dialog state and keyboard listeners.
                other = context.new_page()
                other.goto(url)
                other.get_by_role(
                    "button", name="LocalStorage/wide", exact=True
                ).click()
                page.get_by_role("button", name="LocalStorage/wide", exact=True).click()
                page.get_by_role("dialog").get_by_role(
                    "button", name="Zoom in", exact=True
                ).click()
                expect(
                    other.get_by_role("dialog").get_by_text("100%", exact=True)
                ).to_be_visible()
                page.get_by_role("dialog").get_by_role(
                    "button", name="Close", exact=True
                ).click()
                other.get_by_role("dialog").get_by_role(
                    "button", name="Close", exact=True
                ).click()
                other.close()
                assert not errors, errors
                context.close()
            browser.close()
    finally:
        process.terminate()
        process.wait(timeout=10)
        (ROOT / "image-preview-results.json").write_text(json.dumps(results, indent=2))
