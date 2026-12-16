"""Synthetic loopback text component fixture; no database or credentials."""

import os
from pathlib import Path
from types import SimpleNamespace

from nicegui import ui
from app.ui.components.media_preview import MediaDialog, MAX_TEXT_PREVIEW_BYTES

ROOT = Path(os.environ["STARDIVE_APP_DATA_DIR"]) / "text-preview-fixture"
ROOT.mkdir(parents=True, exist_ok=True)
SAMPLES = {
    "empty.txt": "",
    "sample.py": 'print("中文 <>&")\r\n\r\n'
    + "long αβ " * 100
    + "\r\n"
    + "trailing spaces"
    + " " * 160
    + "\r\n"
    + "\t" * 24
    + "\r\n"
    + "\r\n".join(
        # Three targets separated by more than a viewport, with long prefixes
        # to exercise horizontal scrolling and soft-wrap geometry as well.
        (
            "# " + "wrap segment " * 24 + "定位目标"
            if i in (10, 70, 130)
            else f"# synthetic filler line {i}"
        )
        for i in range(141)
    )
    + "\r\n",
    "dense.txt": "\n" * MAX_TEXT_PREVIEW_BYTES + "tail",
    "large.txt": "a" * (MAX_TEXT_PREVIEW_BYTES + 10),
}
for name, text in SAMPLES.items():
    (ROOT / name).write_bytes(text.encode("utf-8"))


@ui.page("/")
def index():
    manager = SimpleNamespace(
        backend_name="LocalStorage",
        user_id="synthetic",
        local_path=lambda path: ROOT / path,
    )
    current = None

    async def show(name):
        nonlocal current
        current = MediaDialog(manager, Path(name))
        try:
            await current.open()
        except OSError:
            ui.notify("Synthetic read failure", type="negative")

    for name in (*SAMPLES, "missing.txt"):
        ui.button(name, on_click=lambda name=name: show(name))


ui.run(host="127.0.0.1", port=int(os.environ["FIXTURE_PORT"]), reload=False, show=False)
