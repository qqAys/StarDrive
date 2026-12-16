"""Native event regression and opt-in loopback Chromium acceptance."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys

import pytest


def test_image_preview_controls_event_dispatch(monkeypatch):
    """Exercise registered UI events without requiring external browser tools.

    This is a server-side component regression, not a Chromium receipt. In
    particular, clicking must exercise the registered callbacks rather than
    calling the zoom setter directly (which would miss broken button wiring).
    """
    import asyncio
    from types import SimpleNamespace

    from nicegui import Client, ui
    from app.ui.components.media_preview import MediaDialog

    async def check():
        monkeypatch.setattr("nicegui.core.loop", asyncio.get_running_loop())
        monkeypatch.setattr(
            "app.ui.components.media_preview.create_storage_preview_url",
            lambda user, path: f"/synthetic/{user}/{path}",
        )

        async def interact(dialog):
            preview = current[0]
            images = [e for e in dialog.descendants() if isinstance(e, ui.image)]
            assert len(images) == 1
            assert images[0].source == "/synthetic/sample/unavailable.png"
            # Fullscreen state is reported by the element's browser event.
            from types import SimpleNamespace

            container = preview.image_fullscreen_container
            listeners = [
                listener
                for listener in container._event_listeners.values()
                if listener.type == "fullscreenchange"
            ]
            assert len(listeners) == 1
            container._handle_event({"listener_id": listeners[0].id, "args": True})
            assert preview.image_fullscreen_active
            assert preview.image_fullscreen_button._props["icon"] == "fullscreen_exit"
            preview.handle_key(
                SimpleNamespace(
                    action=SimpleNamespace(keydown=True),
                    key=SimpleNamespace(escape=True, space=False),
                )
            )
            assert preview.keyboard.active
            container._handle_event({"listener_id": listeners[0].id, "args": False})
            assert not preview.image_fullscreen_active
            assert preview.image_fullscreen_button._props["icon"] == "fullscreen"
            # A denied browser request only emits this failure callback.
            notices = []
            monkeypatch.setattr(ui, "notify", lambda *a, **kw: notices.append(a))
            click(preview.image_fullscreen_button)
            assert len(notices) == 1
            assert preview.image_zoom_label.text == "100%"
            assert not preview.image_zoom_out.enabled
            assert not preview.image_zoom_reset.enabled
            # The URL is deliberately unavailable; controls need no image I/O.
            for percent in range(150, 401, 50):
                click(preview.image_zoom_in)
                assert preview.image_zoom_label.text == f"{percent}%"
                assert preview.image_canvas.style["width"] == f"{percent}%"
            assert not preview.image_zoom_in.enabled
            click(preview.image_zoom_out)
            assert preview.image_zoom_label.text == "350%"
            assert preview.image_zoom_in.enabled
            click(preview.image_zoom_reset)
            assert preview.image_zoom_label.text == "100%"
            assert not preview.image_zoom_out.enabled
            assert not preview.image_zoom_reset.enabled
            # Leave zoom changed so reopening proves state and controls reset.
            click(preview.image_zoom_in)
            close = next(
                e
                for e in dialog.descendants()
                if isinstance(e, ui.button) and e._props.get("icon") == "close"
            )
            click(close)
            assert dialog._result is None
            return None

        def click(button):
            assert button.enabled
            listeners = [
                listener
                for listener in button._event_listeners.values()
                if listener.type == "click"
            ]
            assert len(listeners) == 1
            button._handle_event({"listener_id": listeners[0].id, "args": []})

        monkeypatch.setattr(ui.dialog, "__await__", lambda d: interact(d).__await__())
        with Client(ui.page("/image-preview-events")) as client:
            try:
                manager = SimpleNamespace(
                    backend_name="AliyunOSSStorage", local_path=None, user_id="sample"
                )
                preview = MediaDialog(manager, Path("unavailable.png"))
                current = [preview]
                for _ in range(2):
                    await preview.open()
                    assert not preview.keyboard.active
            finally:
                client.delete()

    asyncio.run(check())


def _browser_tools_python():
    tools_python = os.environ.get("STARDRIVE_BROWSER_TOOLS_PYTHON")
    assert tools_python, (
        "Local Chromium acceptance requires STARDRIVE_BROWSER_TOOLS_PYTHON "
        "pointing to a Playwright environment with Chromium installed; "
        "missing browser infrastructure must not skip required acceptance"
    )
    return tools_python


def test_image_preview_browser_requires_tools(monkeypatch):
    monkeypatch.delenv("STARDRIVE_BROWSER_TOOLS_PYTHON", raising=False)
    with pytest.raises(AssertionError, match="Local Chromium acceptance requires"):
        _browser_tools_python()
    monkeypatch.setenv("STARDRIVE_BROWSER_TOOLS_PYTHON", "/synthetic/tools/python")
    assert _browser_tools_python() == "/synthetic/tools/python"


@pytest.mark.external
def test_image_preview_browser():
    # Requires a managed Playwright/Chromium installation. The maintenance
    # runner executes this exact node separately and rejects missing receipts.
    tools_python = _browser_tools_python()
    data_dir = os.environ.get("STARDIVE_APP_DATA_DIR")
    assert data_dir, "Set STARDIVE_APP_DATA_DIR to this run's isolated sample directory"
    tree = Path(__file__).resolve().parents[1]
    root = Path(data_dir).resolve()
    assert root != tree and tree not in root.parents
    root.mkdir(parents=True, exist_ok=True)
    results_path = root / "image-preview-results.json"
    results_path.unlink(missing_ok=True)
    env = {
        **os.environ,
        "STARDIVE_APP_DATA_DIR": str(root),
        "STARDRIVE_BROWSER_APP_PYTHON": os.environ.get(
            "STARDRIVE_BROWSER_APP_PYTHON", sys.executable
        ),
    }
    env.pop("PYTEST_CURRENT_TEST", None)
    with (root / "image-preview-acceptance.log").open("w") as log:
        process = subprocess.Popen(
            [tools_python, str(tree / "tests/browser/image_preview_acceptance.py")],
            cwd=root,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            code = process.wait(timeout=240)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
    assert (
        code == 0
    ), f"Browser acceptance failed; inspect {root / 'image-preview-acceptance.log'}"
    results = json.loads(results_path.read_text())
    expected = {
        (width, backend, sample)
        for width in (1440, 390)
        for backend in ("LocalStorage", "AliyunOSSStorage")
        for sample in ("wide", "tall", "small", "missing")
    }
    assert len(results) == len(expected)
    assert {(r["viewport"][0], r["backend"], r["sample"]) for r in results} == expected
    assert all(r["success"] for r in results)
