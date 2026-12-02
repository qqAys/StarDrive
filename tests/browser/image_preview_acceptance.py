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
                    viewport={"width": width, "height": height}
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
                        container = dialog.locator(".stardrive-image-fullscreen")
                        # QDialog scales during entry. Measure the normal layout
                        # after its animation, not a transient transformed box.
                        page.wait_for_function(
                            "id => { const e=document.getElementById(id); return Math.abs(e.getBoundingClientRect().width-e.offsetWidth)<1; }",
                            arg=container.get_attribute("id"),
                        )
                        initial_bounds = container.bounding_box()
                        metadata = container.locator(":scope > .q-card__section")
                        metadata_count = metadata.count()
                        for index in range(metadata_count):
                            expect(metadata.nth(index)).to_be_visible()
                        fullscreen_started = time.monotonic()
                        for cycle in range(2):
                            dialog.get_by_role(
                                "button", name="Enter fullscreen", exact=True
                            ).click()
                            page.wait_for_function("!!document.fullscreenElement")
                            expect(
                                dialog.get_by_role(
                                    "button", name="Exit fullscreen", exact=True
                                )
                            ).to_be_visible()
                            bounds = page.locator(
                                ".stardrive-image-fullscreen"
                            ).bounding_box()
                            assert bounds["width"] >= width - 2
                            assert bounds["height"] >= height - 2
                            for index in range(metadata_count):
                                expect(metadata.nth(index)).not_to_be_visible()
                            # Exercise zoom and all image edges inside fullscreen.
                            for _ in range(6):
                                dialog.get_by_role(
                                    "button", name="Zoom in", exact=True
                                ).click()
                            expect(
                                dialog.get_by_role("button", name="Zoom in", exact=True)
                            ).to_be_disabled()
                            fullscreen_viewport = container.locator(
                                ".stardrive-image-viewport"
                            )
                            assert fullscreen_viewport.evaluate(
                                "e => e.scrollWidth > e.clientWidth && e.scrollHeight > e.clientHeight"
                            )
                            for x, y in ((0, 0), (1, 0), (1, 1), (0, 1)):
                                assert fullscreen_viewport.evaluate(
                                    "(e,p) => { e.scrollLeft=p[0]*e.scrollWidth; e.scrollTop=p[1]*e.scrollHeight; return (p[0] ? Math.abs(e.scrollLeft+e.clientWidth-e.scrollWidth)<2 : e.scrollLeft===0) && (p[1] ? Math.abs(e.scrollTop+e.clientHeight-e.scrollHeight)<2 : e.scrollTop===0); }",
                                    [x, y],
                                )
                            dialog.get_by_role(
                                "button", name="Fit to window", exact=True
                            ).click()
                            if cycle == 0:
                                dialog.get_by_role(
                                    "button", name="Exit fullscreen", exact=True
                                ).click()
                            else:
                                page.keyboard.press("Escape")
                            page.wait_for_function("!document.fullscreenElement")
                            expect(dialog).to_be_visible()
                            expect(
                                dialog.get_by_role(
                                    "button", name="Enter fullscreen", exact=True
                                )
                            ).to_be_visible()
                            try:
                                page.wait_for_function(
                                    "([id,b]) => { const r=document.getElementById(id).getBoundingClientRect(); return Math.abs(r.width-b.width)<2 && Math.abs(r.height-b.height)<2; }",
                                    arg=[container.get_attribute("id"), initial_bounds],
                                )
                            except BaseException:
                                print(
                                    {
                                        "initial_bounds": initial_bounds,
                                        "restored_bounds": container.bounding_box(),
                                        "backend": backend,
                                        "sample": sample,
                                        "width": width,
                                    },
                                    flush=True,
                                )
                                page.screenshot(
                                    path=str(ROOT / "image-preview-failure.png")
                                )
                                (ROOT / "image-preview-failure.txt").write_text(
                                    page.locator("body").inner_text()
                                )
                                raise
                            for index in range(metadata_count):
                                expect(metadata.nth(index)).to_be_visible()
                        if backend == "LocalStorage" and sample == "wide":
                            page.screenshot(
                                path=str(ROOT / f"image-preview-dialog-{width}.png")
                            )
                        # A second Escape after leaving fullscreen closes even
                        # with focus on each of the previously ignored buttons.
                        for control in ("Zoom in", "Enter fullscreen", "Close"):
                            dialog.get_by_role(
                                "button", name=control, exact=True
                            ).focus()
                            page.keyboard.press("Escape")
                            expect(dialog).not_to_be_visible()
                            page.get_by_role(
                                "button", name=f"{backend}/{sample}", exact=True
                            ).click()
                            expect(dialog).to_be_visible()
                        if backend == "LocalStorage" and sample == "wide":
                            # Unsupported Fullscreen API must also preserve zoom.
                            container.evaluate(
                                "el => { el.requestFullscreen = undefined; }"
                            )
                            dialog.get_by_role(
                                "button", name="Enter fullscreen", exact=True
                            ).click()
                            notice = page.get_by_text(
                                "Fullscreen is unavailable or was denied", exact=True
                            )
                            expect(notice).to_be_visible()
                            page.wait_for_function("!document.fullscreenElement")
                            dialog.get_by_role(
                                "button", name="Zoom in", exact=True
                            ).click()
                            expect(
                                dialog.get_by_text("150%", exact=True)
                            ).to_be_visible()
                            dialog.get_by_role(
                                "button", name="Fit to window", exact=True
                            ).click()
                            expect(notice).not_to_be_visible(timeout=10000)
                        # Deterministic browser rejection; zoom must remain usable.
                        page.locator(".stardrive-image-fullscreen").evaluate(
                            "el => { el.requestFullscreen = () => Promise.reject(new Error('synthetic denial')); }"
                        )
                        dialog.get_by_role(
                            "button", name="Enter fullscreen", exact=True
                        ).click()
                        expect(
                            page.get_by_text(
                                "Fullscreen is unavailable or was denied", exact=True
                            )
                        ).to_be_visible()
                        page.locator(".stardrive-image-fullscreen").evaluate(
                            "el => { delete el.requestFullscreen; }"
                        )
                        fullscreen_seconds = time.monotonic() - fullscreen_started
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
                            "e => e.scrollWidth > e.clientWidth && e.scrollHeight > e.clientHeight"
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
                        dialog.get_by_role(
                            "button", name="Enter fullscreen", exact=True
                        ).click()
                        page.wait_for_function("!!document.fullscreenElement")
                        close.click()
                        page.wait_for_function("!document.fullscreenElement")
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
                                "fullscreen_sequence_seconds": fullscreen_seconds,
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
