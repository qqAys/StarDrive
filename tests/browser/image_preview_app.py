"""Loopback-only component fixture; synthetic files, no database or credentials."""

import os
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
from nicegui import app, ui
from fastapi.responses import Response
from app.ui.theme import apply_page_theme
from app.ui.components.media_preview import MediaDialog
import app.ui.components.media_preview as dialogs

ROOT = Path(os.environ["STARDIVE_APP_DATA_DIR"]) / "image-preview-fixture"
ROOT.mkdir(parents=True, exist_ok=True)
for name, size in (("wide", (2400, 1200)), ("tall", (1200, 2400)), ("small", (32, 16))):
    Image.new("RGB", size, "orange").save(ROOT / f"{name}.png")

(ROOT / "missing.png").write_bytes(b"synthetic invalid image")


@app.get("/synthetic/{name}")
def synthetic(name: str):
    if name not in {"wide.png", "tall.png", "small.png"}:
        return Response(status_code=404)
    return Response((ROOT / name).read_bytes(), media_type="image/png")


dialogs.create_storage_preview_url = lambda user, path: f"/synthetic/{path}"


@ui.page("/")
def index():
    apply_page_theme()
    for backend in ("LocalStorage", "AliyunOSSStorage"):
        for name in ("wide", "tall", "small", "missing"):

            async def show(backend=backend, name=name):
                manager = SimpleNamespace(
                    backend_name=backend,
                    user_id="synthetic",
                    local_path=(
                        (lambda path: ROOT / path)
                        if backend == "LocalStorage"
                        else None
                    ),
                )
                await MediaDialog(manager, Path(f"{name}.png")).open()

            ui.button(f"{backend}/{name}", on_click=show)


ui.run(host="127.0.0.1", port=int(os.environ["FIXTURE_PORT"]), reload=False, show=False)
