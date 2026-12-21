from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from nicegui.events import KeyboardKey

from app.ui.components.media_preview import (
    MAX_HIGHLIGHT_LINE_CHARS,
    MAX_JSON_HIGHLIGHT_CHARS,
    MediaDialog,
    MediaType,
    build_office_preview_cache_path,
    detect_highlight_language,
    detect_preview_media_type,
    should_highlight_text,
    should_render_image_information,
)
from app.ui.components.preview_assets import CODE_PREVIEW_CSS


def test_quick_look_arrows_respect_media_and_page_boundaries():
    dialog = Mock()
    preview = SimpleNamespace(dialog=dialog, position=(0, 2))

    def press(key):
        MediaDialog.handle_key(
            preview,
            SimpleNamespace(
                action=SimpleNamespace(keydown=True),
                key=KeyboardKey(name=key, code=key, location=0),
            ),
        )

    for media_type in MediaType:
        preview.media_type = media_type
        preview.position = (0, 2)
        press("ArrowUp")
        dialog.submit.assert_not_called()
        press("ArrowDown")
        dialog.submit.assert_called_once_with("next")
        dialog.reset_mock()
        preview.position = (1, 2)
        press("ArrowDown")
        dialog.submit.assert_not_called()
        press("ArrowUp")
        dialog.submit.assert_called_once_with("previous")
        dialog.reset_mock()
        press("ArrowLeft")
        if media_type == MediaType.IMAGE:
            dialog.submit.assert_called_once_with("previous")
        else:
            dialog.submit.assert_not_called()
        dialog.reset_mock()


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
    assert "white-space: break-spaces" in CODE_PREVIEW_CSS
    assert ".body--dark .stardrive-code-preview pre" in CODE_PREVIEW_CSS
    # Both preview types retain their shared surface styles. Numbered padding
    # must win over the later base code padding (also after highlight.js runs).
    from tinycss2 import parse_stylesheet, serialize

    rules = {
        serialize(rule.prelude).strip(): serialize(rule.content)
        for rule in parse_stylesheet(CODE_PREVIEW_CSS, skip_whitespace=True)
        if rule.type == "qualified-rule"
    }
    shared_surface = rules[
        ".stardrive-code-preview pre,\n  .stardrive-markdown-preview pre"
    ]
    assert "border:" in shared_surface
    assert "background:" in shared_surface
    assert (
        "padding-left:"
        in rules[
            ".stardrive-code-preview.stardrive-code-preview-numbered code,\n"
            "  .stardrive-code-preview-numbered .stardrive-text-lines"
        ]
    )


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

    from app.ui.components.media_preview import MediaDialog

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

    from nicegui import Client, ui
    from PIL import Image

    from app.ui.components.media_preview import MediaDialog

    source = tmp_path / "sample.png"
    Image.new("RGB", (32, 16), "red").save(source)
    monkeypatch.setattr(
        "app.ui.components.media_preview.create_storage_preview_url",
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
                        local_path=(
                            (lambda path: source) if backend == "LocalStorage" else None
                        ),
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


def test_text_line_numbers_preserve_body_and_preview_contract(monkeypatch):
    import asyncio
    import html

    from nicegui import Client, ui

    from app.ui.components.media_preview import MediaDialog

    async def check():
        monkeypatch.setattr("nicegui.core.loop", asyncio.get_running_loop())
        monkeypatch.setattr(
            "app.ui.components.media_preview.ensure_highlight_assets", lambda: None
        )
        monkeypatch.setattr(
            "app.ui.components.media_preview.ensure_code_preview_style", lambda: None
        )
        with Client(ui.page("/text-lines-test")) as client:
            try:
                preview = MediaDialog.__new__(MediaDialog)
                preview.media_path = Path("sample.py")
                preview.dialog = ui.dialog()
                for text, count in [
                    ("", 1),
                    ("a\n", 2),
                    ("a\r\n\r\n中文 <>&", 3),
                    ("x" * 21000, 1),
                ]:
                    monkeypatch.setattr(
                        preview, "_read_text_preview", lambda: (text, False)
                    )
                    with ui.column() as container:
                        preview._render_text()
                    rendered = next(
                        e for e in container.descendants() if isinstance(e, ui.html)
                    )
                    assert f">{html.escape(text)}</code>" in rendered.content
                    assert (
                        rendered.content.count('class="stardrive-text-line"') == count
                    )
                    assert 'aria-hidden="true"' in rendered.content
                    assert "stardrive-code-preview-numbered" in rendered.content
                    switches = [
                        e for e in container.descendants() if isinstance(e, ui.switch)
                    ]
                    assert [e.value for e in switches] == [True, False]
                    assert not any(
                        "Preview is limited" in str(getattr(e, "text", ""))
                        for e in container.descendants()
                    )
                    container.delete()

                # Reading errors continue to propagate to the existing preview caller.
                def fail():
                    raise OSError("synthetic read failure")

                monkeypatch.setattr(preview, "_read_text_preview", fail)
                import pytest

                with pytest.raises(OSError, match="synthetic read failure"):
                    preview._render_text()
            finally:
                client.delete()

    asyncio.run(check())


def test_text_read_limits_line_budget_and_switch_events(monkeypatch, tmp_path):
    """Real reads, bounded mirror, registered switch callbacks and text reopening."""
    import asyncio
    from types import SimpleNamespace

    from nicegui import Client, ui

    from app.ui.components.media_preview import (
        MAX_LINE_NUMBER_LINES,
        MAX_LINE_NUMBER_MIRROR_BYTES,
        MAX_TEXT_PREVIEW_BYTES,
        MediaDialog,
    )

    async def check():
        monkeypatch.setattr("nicegui.core.loop", asyncio.get_running_loop())
        monkeypatch.setattr(
            "app.ui.components.media_preview.ensure_highlight_assets", lambda: None
        )
        monkeypatch.setattr(
            "app.ui.components.media_preview.ensure_code_preview_style", lambda: None
        )
        scripts = []

        async def run_script(script):
            scripts.append(script)

        monkeypatch.setattr(ui, "run_javascript", run_script)
        with Client(ui.page("/text-budget")) as client:
            try:
                manager = SimpleNamespace(
                    backend_name="LocalStorage",
                    user_id="synthetic",
                    local_path=lambda path: tmp_path / path,
                )
                path = tmp_path / "sample.py"
                preview = MediaDialog(manager, Path("sample.py"))
                for text, numbered, truncated in [
                    ("print('中文')\r\n", True, False),
                    ("\n" * (MAX_LINE_NUMBER_LINES - 1), True, False),
                    ("\n" * MAX_LINE_NUMBER_LINES, False, False),
                    ("&" * MAX_LINE_NUMBER_MIRROR_BYTES, False, False),
                    ("\n" * MAX_TEXT_PREVIEW_BYTES + "tail", False, True),
                ]:
                    path.write_bytes(text.encode("utf-8"))
                    actual, limited = preview._read_text_preview()
                    assert actual == text.encode("utf-8")[
                        :MAX_TEXT_PREVIEW_BYTES
                    ].decode("utf-8")
                    assert limited is truncated
                    with ui.column() as container:
                        preview._render_text()
                    body = next(
                        e for e in container.descendants() if isinstance(e, ui.html)
                    ).content
                    assert (
                        body.count('class="stardrive-text-line"')
                        <= MAX_LINE_NUMBER_LINES
                    )
                    mirror = body.split('aria-hidden="true">')[1].split(
                        "</span></pre>"
                    )[0]
                    assert len(mirror.encode("utf-8")) <= MAX_LINE_NUMBER_MIRROR_BYTES
                    assert (
                        'data-stardrive-highlight="1"' in body
                    ) is should_highlight_text(path, actual, limited)
                    switches = [
                        e for e in container.descendants() if isinstance(e, ui.switch)
                    ]
                    assert switches[0].enabled is numbered
                    assert switches[0].value is numbered
                    assert (
                        any(
                            "Preview is limited" in str(getattr(e, "text", ""))
                            for e in container.descendants()
                        )
                        is truncated
                    )
                    if numbered:
                        switches[0].set_value(False)
                        switches[1].set_value(True)
                        await asyncio.sleep(0)
                        await asyncio.sleep(0)
                        assert any(
                            "stardrive-code-preview-numbered', false" in js
                            for js in scripts
                        )
                        assert any(
                            "stardrive-code-preview-wrap', true" in js for js in scripts
                        )
                    container.delete()

                # Both local and streaming readers retain exactly the byte limit.
                calls = []
                preview.is_streaming_backend = True
                preview.file_manager = SimpleNamespace(
                    download_file_with_stream=lambda *args: calls.append(args)
                    or iter([b"a" * MAX_TEXT_PREVIEW_BYTES, b"z"])
                )
                assert preview._read_text_preview() == (
                    "a" * MAX_TEXT_PREVIEW_BYTES,
                    True,
                )
                assert calls == [("sample.py", 0, MAX_TEXT_PREVIEW_BYTES + 1)]
                preview.is_streaming_backend = False
                path.unlink()
                import pytest

                with pytest.raises(OSError):
                    await preview.open()
                assert not preview.keyboard.active
                path.write_text("restored\n")

                async def interact(dialog):
                    switches = [
                        e for e in dialog.descendants() if isinstance(e, ui.switch)
                    ]
                    assert [e.value for e in switches] == [True, False]
                    switches[0].set_value(False)
                    switches[1].set_value(True)
                    dialog.submit(None)
                    return None

                monkeypatch.setattr(
                    ui.dialog, "__await__", lambda d: interact(d).__await__()
                )
                timers = []
                for _ in range(2):
                    await preview.open()
                    assert not preview.keyboard.active
                    timer = preview.text_layout_timer
                    # Closing before the initial layout callback must cancel it,
                    # so it cannot install listeners on a later reopened preview.
                    import pytest

                    with pytest.raises(AssertionError, match="canceled timer"):
                        timer.activate()
                    timers.append(timer)
                assert timers[0] is not timers[1]
            finally:
                client.delete()

    asyncio.run(check())


def test_text_find_controls_are_local_and_recreated(monkeypatch):
    """Native controls per render; no new reads or shared search state."""
    import asyncio

    from nicegui import Client, ui

    from app.ui.components.media_preview import MediaDialog

    async def check():
        monkeypatch.setattr("nicegui.core.loop", asyncio.get_running_loop())
        monkeypatch.setattr(
            "app.ui.components.media_preview.ensure_highlight_assets", lambda: None
        )
        monkeypatch.setattr(
            "app.ui.components.media_preview.ensure_code_preview_style", lambda: None
        )
        clients = [Client(ui.page("/find-one")), Client(ui.page("/find-two"))]
        reads = []
        try:
            for client in clients:
                with client:
                    preview = MediaDialog.__new__(MediaDialog)
                    preview.media_path = Path("sample.py")
                    preview.dialog = ui.dialog()

                    def read():
                        reads.append(client.id)
                        return "literal <>& αβ\n", True

                    monkeypatch.setattr(preview, "_read_text_preview", read)
                    for _ in range(2):
                        with ui.column() as container:
                            preview._render_text()
                        fields = [
                            e
                            for e in container.descendants()
                            if isinstance(e, ui.input)
                        ]
                        assert len(fields) == 1
                        assert fields[0].value == ""
                        assert fields[0]._props["maxlength"] == "1000"
                        # Follow the locked NiceGUI Input's emitted value event;
                        # a native `input` listener never updated browser results.
                        find_listeners = [
                            listener
                            for listener in fields[0]._event_listeners.values()
                            if listener.js_handler
                            and "function findText(" in listener.js_handler
                            and listener.type != "keydown"
                        ]
                        assert len(find_listeners) == 1
                        assert find_listeners[0].type == "update:value"
                        assert "event.target" not in find_listeners[0].js_handler
                        statuses = [
                            e
                            for e in container.descendants()
                            if e._props.get("role") == "status"
                        ]
                        assert len(statuses) == 1
                        assert statuses[0].text == "Enter text to find."
                        buttons = [
                            e
                            for e in container.descendants()
                            if isinstance(e, ui.button)
                        ]
                        assert {e._props.get("aria-label") for e in buttons} >= {
                            "Previous match",
                            "Next match",
                        }
                        fields[0].set_value("client-only query")
                        container.delete()
            assert reads == [clients[0].id] * 2 + [clients[1].id] * 2
        finally:
            for client in clients:
                client.delete()

    asyncio.run(check())


def test_close_during_preparation_does_not_reopen(monkeypatch):
    import asyncio
    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from nicegui import Client, ui

    from app.ui.components.media_preview import MediaDialog

    async def scenario():
        monkeypatch.setattr("nicegui.core.loop", asyncio.get_running_loop())
        with Client(ui.page("/preview-close-during-conversion")) as client:
            try:
                manager = SimpleNamespace(local_path=Path)
                preview = MediaDialog(manager, Path("report.docx"))
                preview.position = (0, 1)
                preview.authorize = AsyncMock(return_value=True)
                entered = asyncio.Event()
                release = asyncio.Event()

                async def conversion():
                    entered.set()
                    await release.wait()

                preview.prepare = conversion
                preview._render_office = AsyncMock()
                task = asyncio.create_task(preview.open())
                await asyncio.wait_for(entered.wait(), 2)
                assert preview.dialog.value
                preview.dialog.close()
                release.set()
                await asyncio.wait_for(task, 2)
                assert not preview.dialog.value and not preview.keyboard.active
                preview._render_office.assert_not_awaited()
                preview.dispose()
                assert (
                    preview.lifecycle_container.is_deleted
                    and preview.keyboard.is_deleted
                )
            finally:
                client.delete()

    asyncio.run(scenario())
