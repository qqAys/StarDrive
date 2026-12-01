from pathlib import Path

from app.ui.components.dialog import (
    CODE_PREVIEW_CSS,
    MAX_HIGHLIGHT_LINE_CHARS,
    MAX_JSON_HIGHLIGHT_CHARS,
    MediaType,
    build_office_preview_cache_path,
    detect_highlight_language,
    detect_preview_media_type,
    should_render_image_information,
    should_highlight_text,
)


def test_detect_preview_media_type_for_common_formats():
    assert detect_preview_media_type(".jpg") == MediaType.IMAGE
    assert detect_preview_media_type(".MP4") == MediaType.VIDEO
    assert detect_preview_media_type(".m4a") == MediaType.AUDIO
    assert detect_preview_media_type(".pdf") == MediaType.PDF
    assert detect_preview_media_type(".md") == MediaType.MARKDOWN
    assert detect_preview_media_type(".csv") == MediaType.CSV
    assert detect_preview_media_type(".py") == MediaType.TEXT
    assert detect_preview_media_type(".tsx") == MediaType.TEXT
    assert detect_preview_media_type(".jsonc") == MediaType.TEXT
    assert detect_preview_media_type(".properties") == MediaType.TEXT
    assert detect_preview_media_type(".env") == MediaType.TEXT
    assert detect_preview_media_type(".gitignore") == MediaType.TEXT
    assert detect_preview_media_type("Dockerfile") == MediaType.TEXT
    assert detect_preview_media_type(".ppt") == MediaType.OFFICE
    assert detect_preview_media_type(".abc") == MediaType.UNSUPPORTED


def test_detect_highlight_language_for_code_and_config_files():
    assert detect_highlight_language(Path("main.py")) == "python"
    assert detect_highlight_language(Path("component.tsx")) == "typescript"
    assert detect_highlight_language(Path("settings.yaml")) == "yaml"
    assert detect_highlight_language(Path("pyproject.toml")) == "ini"
    assert detect_highlight_language(Path(".env")) == "properties"
    assert detect_highlight_language(Path("Dockerfile")) == "dockerfile"


def test_should_skip_expensive_text_highlighting():
    assert should_highlight_text(Path("main.py"), "print('ok')\n", truncated=False)
    assert should_highlight_text(
        Path("settings.json"), '{"ok": true}\n', truncated=False
    )

    large_json = '{"items": [' + ("1," * MAX_JSON_HIGHLIGHT_CHARS) + "0]}"
    assert not should_highlight_text(Path("settings.json"), large_json, truncated=False)
    assert not should_highlight_text(
        Path("settings.json"),
        "a" * (MAX_HIGHLIGHT_LINE_CHARS + 1),
        truncated=False,
    )
    assert not should_highlight_text(Path("main.py"), "print('ok')\n", truncated=True)
    assert not should_highlight_text(
        Path("unknown.txt"), "plain text\n", truncated=False
    )


def test_code_preview_style_supports_wrap_and_dark_mode():
    assert ".stardrive-code-preview-wrap code" in CODE_PREVIEW_CSS
    assert "white-space: pre-wrap" in CODE_PREVIEW_CSS
    assert ".body--dark .stardrive-code-preview pre" in CODE_PREVIEW_CSS


def test_office_preview_cache_key_changes_when_source_changes(tmp_path):
    source = tmp_path / "deck.ppt"
    source.write_bytes(b"first")
    first_cache_path = build_office_preview_cache_path(source)

    source.write_bytes(b"second version")
    second_cache_path = build_office_preview_cache_path(source)

    assert first_cache_path != second_cache_path
    assert first_cache_path.suffix == ".pdf"
    assert second_cache_path.suffix == ".pdf"


def test_image_metadata_panel_is_not_rendered_for_streaming_backends():
    assert not should_render_image_information(True, {})
    assert not should_render_image_information(True, {"Camera": "Example"})
    assert not should_render_image_information(False, {})
    assert should_render_image_information(False, {"Camera": "Example"})


def test_image_zoom_controls_keep_source_and_boundaries(monkeypatch):
    import asyncio
    from nicegui import Client, ui
    from app.ui.components.dialog import MediaDialog

    async def check():
        monkeypatch.setattr("nicegui.core.loop", asyncio.get_running_loop())
        with Client(ui.page("/image-zoom-test")) as client:
            try:
                # No file access: exercise real NiceGUI elements with synthetic URLs.
                for source in ("/synthetic-local.png", "/synthetic-oss.png"):
                    preview = MediaDialog.__new__(MediaDialog)
                    preview.media_path = Path("sample.png")
                    preview.preview_url = source
                    preview.is_streaming_backend = True
                    preview.image_info = {}
                    preview.dialog = ui.dialog()
                    with ui.column() as container:
                        preview._render_image()
                    images = [
                        e for e in container.descendants() if isinstance(e, ui.image)
                    ]
                    assert len(images) == 1
                    assert images[0].source == source
                    assert preview.image_zoom_step == 0
                    assert not preview.image_zoom_out.enabled
                    assert not preview.image_zoom_reset.enabled
                    for step in range(1, 7):
                        preview._set_image_zoom(step)
                        assert preview.image_zoom_step == step
                    preview._set_image_zoom(100)
                    assert preview.image_zoom_step == 6
                    assert not preview.image_zoom_in.enabled
                    assert preview.image_canvas.style["width"] == "400%"
                    # Controls do not depend on a successful image load.
                    preview._set_image_zoom(5)
                    assert preview.image_zoom_in.enabled
                    preview._set_image_zoom(0)
                    assert preview.image_canvas.style["width"] == "100%"
                    preview._set_image_zoom(-1)
                    assert preview.image_zoom_step == 0
                    preview._set_image_zoom(4)
                    preview._render_image()
                    assert preview.image_zoom_step == 0
            finally:
                client.delete()

    asyncio.run(check())


def test_media_dialog_lifecycle_and_client_isolation(monkeypatch, tmp_path):
    import asyncio
    from types import SimpleNamespace
    from PIL import Image
    from nicegui import Client, ui
    from app.ui.components.dialog import MediaDialog

    source = tmp_path / "sample.png"
    Image.new("RGB", (32, 16), "red").save(source)
    monkeypatch.setattr(
        "app.ui.components.dialog.create_storage_preview_url",
        lambda user, path: f"/synthetic/{user}/{path}",
    )

    async def check():
        monkeypatch.setattr("nicegui.core.loop", asyncio.get_running_loop())
        clients = []
        opened = asyncio.Event()
        released = asyncio.Event()

        async def wait_for_close(dialog):
            opened.set()
            await released.wait()
            return None

        monkeypatch.setattr(
            ui.dialog, "__await__", lambda d: wait_for_close(d).__await__()
        )
        try:
            previews = []
            for backend in ("LocalStorage", "AliyunOSSStorage"):
                with Client(ui.page(f"/lifecycle-{backend}")) as client:
                    clients.append(client)
                    manager = SimpleNamespace(
                        backend_name=backend,
                        user_id=backend,
                        get_full_path=lambda path: source,
                    )
                    preview = MediaDialog(manager, Path("sample.png"))
                    previews.append(preview)
                    assert preview.is_streaming_backend == (backend != "LocalStorage")
                    assert "button" in preview.keyboard._props["ignore"]
                    for _ in range(2):
                        opened.clear()
                        released.clear()
                        task = asyncio.create_task(preview.open())
                        await opened.wait()
                        assert preview.keyboard.active
                        assert preview.image_zoom_step == 0
                        images = [
                            e
                            for e in preview.dialog.descendants()
                            if isinstance(e, ui.image)
                        ]
                        assert (
                            len(images) == 1
                        )  # reopening must not accumulate controls
                        expected = (
                            source if backend == "LocalStorage" else preview.preview_url
                        )
                        # Local ui.image publishes the original local source as a media URL.
                        if backend == "LocalStorage":
                            assert preview.media_path == source
                            assert preview.preview_url is None
                        else:
                            assert images[0].source == expected
                        preview._set_image_zoom(6)
                        released.set()
                        await task
                        assert not preview.keyboard.active
            previews[0]._set_image_zoom(1)
            assert previews[1].image_zoom_step == 6

            # Non-image dispatch and rendering failures share the same cleanup.
            with clients[0]:
                preview = MediaDialog(manager, Path("sample.unknown"))
                called = []
                monkeypatch.setattr(
                    preview, "_render_unsupported", lambda: called.append(True)
                )
                await preview.open()
                assert called == [True]
                assert not preview.keyboard.active

                def fail():
                    raise RuntimeError("synthetic render failure")

                monkeypatch.setattr(preview, "_render_unsupported", fail)
                import pytest

                with pytest.raises(RuntimeError, match="synthetic render failure"):
                    await preview.open()
                assert not preview.keyboard.active
                monkeypatch.setattr(preview, "_render_unsupported", lambda: None)
                opened.clear()
                released.clear()
                task = asyncio.create_task(preview.open())
                await opened.wait()
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert not preview.keyboard.active
        finally:
            for client in clients:
                client.delete()

    asyncio.run(check())
