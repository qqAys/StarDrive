import asyncio
import csv
import hashlib
import html
import json
import shutil
import subprocess
import tempfile
from enum import Enum
from pathlib import Path

from nicegui import ui
from nicegui.events import KeyEventArguments

from app.api.preview import (
    create_preview_file_url,
    create_storage_preview_url,
    find_libreoffice_command,
)
from app.core.i18n import _
from app.core.paths import PREVIEW_CACHE_DIR
from app.services.file_service import (
    StorageManager,
    get_image_info,
)
from app.storage.common.io import finish_io
from app.ui.components.dialog import Dialog
from app.ui.components.label import label
from app.ui.components.preview_assets import (
    CODE_PREVIEW_STYLE_JS,
    HIGHLIGHT_RUNTIME_JS,
    TEXT_FIND_JS,
    TEXT_LAYOUT_WATCH_JS,
    TEXT_LINE_LAYOUT_JS,
)
from app.ui.components.preview_shell import PreviewKeys, preview_bar
from app.ui.theme import theme


class MediaType(Enum):
    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"
    PDF = "pdf"
    TEXT = "text"
    MARKDOWN = "markdown"
    CSV = "csv"
    OFFICE = "office"
    UNSUPPORTED = "unsupported"


IMAGE_PREVIEW_EXTS = {
    ".jpeg",
    ".jpg",
    ".png",
    ".svg",
    ".gif",
    ".webp",
    ".bmp",
    ".tiff",
    ".ico",
}
VIDEO_PREVIEW_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi"}
AUDIO_PREVIEW_EXTS = {".mp3", ".wav", ".ogg", ".flac", ".aac", ".m4a"}
MARKDOWN_PREVIEW_EXTS = {".md", ".markdown"}
CSV_PREVIEW_EXTS = {".csv", ".tsv"}
TEXT_PREVIEW_EXTS = {
    ".txt",
    ".log",
    ".env",
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".java",
    ".go",
    ".rs",
    ".c",
    ".cc",
    ".cpp",
    ".h",
    ".hpp",
    ".cs",
    ".php",
    ".rb",
    ".swift",
    ".kt",
    ".kts",
    ".vue",
    ".svelte",
    ".html",
    ".htm",
    ".css",
    ".scss",
    ".sass",
    ".less",
    ".json",
    ".jsonc",
    ".json5",
    ".xml",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".conf",
    ".properties",
    ".sql",
    ".sh",
    ".bash",
    ".zsh",
    ".ps1",
    ".bat",
    ".dockerfile",
}
TEXT_PREVIEW_FILENAMES = {
    ".dockerignore",
    ".editorconfig",
    ".env",
    ".env.example",
    ".gitattributes",
    ".gitignore",
    "dockerfile",
    "makefile",
    "requirements.txt",
}
OFFICE_PREVIEW_EXTS = {
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".odt",
    ".ods",
    ".odp",
    ".rtf",
}
MAX_TEXT_PREVIEW_BYTES = 1024 * 1024
MAX_LINE_NUMBER_LINES = 2000
MAX_LINE_NUMBER_MIRROR_BYTES = 256 * 1024
MAX_HIGHLIGHT_CHARS = 200_000
MAX_JSON_HIGHLIGHT_CHARS = 80_000
MAX_HIGHLIGHT_LINE_CHARS = 20_000
OFFICE_PREVIEW_CACHE_VERSION = "v2-cjk-fonts"
# Native NiceGUI controls have no API for ranges inside syntax-highlighted code.
# Keep matching and range geometry local to this preview; never rewrite its body.
HIGHLIGHT_LANGUAGE_BY_SUFFIX = {
    ".bash": "bash",
    ".bat": "dos",
    ".c": "c",
    ".cc": "cpp",
    ".cfg": "ini",
    ".conf": "nginx",
    ".cpp": "cpp",
    ".cs": "csharp",
    ".css": "css",
    ".dockerfile": "dockerfile",
    ".env": "properties",
    ".go": "go",
    ".h": "cpp",
    ".hpp": "cpp",
    ".htm": "html",
    ".html": "html",
    ".ini": "ini",
    ".java": "java",
    ".js": "javascript",
    ".json": "json",
    ".json5": "json",
    ".jsonc": "json",
    ".jsx": "javascript",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".less": "less",
    ".log": "plaintext",
    ".php": "php",
    ".properties": "properties",
    ".ps1": "powershell",
    ".py": "python",
    ".rb": "ruby",
    ".rs": "rust",
    ".sass": "scss",
    ".scss": "scss",
    ".sh": "bash",
    ".sql": "sql",
    ".svelte": "xml",
    ".swift": "swift",
    ".toml": "ini",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".vue": "xml",
    ".xml": "xml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".zsh": "bash",
}
HIGHLIGHT_LANGUAGE_BY_FILENAME = {
    ".dockerignore": "dockerfile",
    ".editorconfig": "ini",
    ".env": "properties",
    ".env.example": "properties",
    ".gitattributes": "plaintext",
    ".gitignore": "plaintext",
    "dockerfile": "dockerfile",
    "makefile": "makefile",
    "requirements.txt": "plaintext",
}


def detect_preview_media_type(suffix: str) -> MediaType:
    suffix = suffix.lower()
    if suffix in TEXT_PREVIEW_FILENAMES:
        return MediaType.TEXT
    if suffix in IMAGE_PREVIEW_EXTS:
        return MediaType.IMAGE
    if suffix in VIDEO_PREVIEW_EXTS:
        return MediaType.VIDEO
    if suffix in AUDIO_PREVIEW_EXTS:
        return MediaType.AUDIO
    if suffix == ".pdf":
        return MediaType.PDF
    if suffix in MARKDOWN_PREVIEW_EXTS:
        return MediaType.MARKDOWN
    if suffix in CSV_PREVIEW_EXTS:
        return MediaType.CSV
    if suffix in TEXT_PREVIEW_EXTS:
        return MediaType.TEXT
    if suffix in OFFICE_PREVIEW_EXTS:
        return MediaType.OFFICE
    return MediaType.UNSUPPORTED


def detect_highlight_language(path: Path) -> str | None:
    name = path.name.lower()
    return HIGHLIGHT_LANGUAGE_BY_FILENAME.get(
        name, HIGHLIGHT_LANGUAGE_BY_SUFFIX.get(path.suffix.lower())
    )


def ensure_highlight_assets():
    async def apply_highlighting():
        await ui.run_javascript(HIGHLIGHT_RUNTIME_JS)

    ui.timer(0.1, apply_highlighting, once=True)


def ensure_code_preview_style():
    async def apply_style():
        await ui.run_javascript(CODE_PREVIEW_STYLE_JS)

    ui.timer(0.1, apply_style, once=True)


def should_highlight_text(path: Path, text: str, truncated: bool) -> bool:
    language = detect_highlight_language(path)
    if language is None or truncated:
        return False

    text_length = len(text)
    if text_length > MAX_HIGHLIGHT_CHARS:
        return False
    if language == "json" and text_length > MAX_JSON_HIGHLIGHT_CHARS:
        return False
    return not any(len(line) > MAX_HIGHLIGHT_LINE_CHARS for line in text.splitlines())


def build_office_preview_cache_path(source_path: Path) -> Path:
    source_path = source_path.resolve()
    stat = source_path.stat()
    cache_key = hashlib.sha256(
        (
            f"{OFFICE_PREVIEW_CACHE_VERSION}:"
            f"{source_path.as_posix()}:{stat.st_mtime_ns}:{stat.st_size}"
        ).encode("utf-8")
    ).hexdigest()
    return PREVIEW_CACHE_DIR / f"{cache_key}.pdf"


def should_render_image_information(
    is_streaming_backend: bool, image_info: dict[str, object]
) -> bool:
    """Image metadata is only available when the source is a local file."""
    return not is_streaming_backend and bool(image_info)


_office_conversion = asyncio.Lock()


class MediaDialog(Dialog):
    position = None
    prepared_text = None
    authorize = None

    def __init__(self, file_manager: StorageManager, media_path: Path):
        super().__init__()

        self.file_manager = file_manager
        self.remote_path = str(media_path)
        self.is_streaming_backend = self.file_manager.local_path is None
        self.media_path = (
            Path(media_path)
            if self.is_streaming_backend
            else self.file_manager.local_path(str(media_path))
        )
        self.preview_url = (
            create_storage_preview_url(self.file_manager.user_id, self.remote_path)
            if self.is_streaming_backend
            else None
        )
        self.suffix = media_path.suffix.lower()
        self.media_type = self._detect_media_type()
        self.preview_error: str | None = None

        with self.lifecycle_container:
            self.keyboard = PreviewKeys(
                on_key=self.handle_key, ignore=["input", "select", "textarea", "button"]
            )
        self.keyboard.props.update(dialogId=self.dialog.id, navigate=False)
        self.video_ref = self.audio_ref = None
        self.image_info = {}

    async def prepare(self):
        self.prepared_text = None
        if self.media_type in (MediaType.TEXT, MediaType.CSV, MediaType.MARKDOWN):
            self.prepared_text = await finish_io(self._read_text_preview)
        elif self.media_type == MediaType.IMAGE and not self.is_streaming_backend:
            try:
                self.image_info = await finish_io(
                    get_image_info, self.media_path, self.remote_path
                )
            except Exception:
                self.image_info = {}
        elif self.media_type == MediaType.OFFICE and not self.is_streaming_backend:
            # Serialize LibreOffice on this single instance. The cache is checked inside the lock.
            async with _office_conversion:
                self.converted = await finish_io(self._convert_office_to_pdf)

    # -------------------------
    # type detect
    # -------------------------
    def _detect_media_type(self) -> MediaType:
        media_type = detect_preview_media_type(self.suffix)
        if media_type == MediaType.UNSUPPORTED:
            return detect_preview_media_type(Path(self.media_path).name)
        return media_type

    # -------------------------
    # keyboard
    # -------------------------
    def handle_key(self, e: KeyEventArguments):
        if not e.action.keydown:
            return

        if e.key.escape and getattr(self, "image_fullscreen_active", False):
            return  # The browser consumes Escape to leave fullscreen.
        if e.key.escape:
            self.dialog.close()
        elif self.position:
            index, count = self.position
            image = self.media_type == MediaType.IMAGE
            if index > 0 and (e.key.arrow_up or (image and e.key.arrow_left)):
                self.dialog.submit("previous")
            elif index + 1 < count and (
                e.key.arrow_down or (image and e.key.arrow_right)
            ):
                self.dialog.submit("next")

    # -------------------------
    # open
    # -------------------------
    async def open(self):
        self.keyboard.active = True
        if self.media_type in (MediaType.IMAGE, MediaType.TEXT):
            self.dialog.props("no-esc-dismiss")
        try:
            self.dialog.clear()
            self.keyboard.props.update(
                navigate=bool(self.position and self.position[1] > 1),
                image=self.media_type == MediaType.IMAGE,
            )
            if self.position:
                with (
                    self.dialog,
                    ui.card()
                    .classes("sd-preview-loading items-center")
                    .props(f"data-preview-id={self.dialog.id}"),
                ):
                    ui.label(Path(self.remote_path).name).classes("break-all")
                    ui.spinner()
                    ui.label(_("Preparing preview…")).props("role=status")
                    ui.button(_("Close"), on_click=self.dialog.close).props("flat")
                self.dialog.open()
            try:
                await self.prepare()
            except Exception:
                if not self.position:
                    raise
                if not self.dialog.value:
                    return
                self.dialog.clear()
                with (
                    self.dialog,
                    ui.card()
                    .classes("sd-preview items-center")
                    .props(f"data-preview-id={self.dialog.id}"),
                ):
                    preview_bar(
                        self.dialog,
                        Path(self.remote_path).name,
                        *self.position,
                        image=False,
                    )
                    ui.label(_("Could not load preview.")).props("role=alert")
                    ui.button(_("Retry"), on_click=lambda: self.dialog.submit("retry"))
                return await self.dialog
            if self.position:
                if (
                    not self.dialog.value
                    or not await self.authorize()
                    or not self.dialog.value
                ):
                    return
                self.dialog.clear()
            with (
                self.dialog,
                ui.card()
                .tight()
                .classes("sd-preview w-[1200px] max-w-[90vw]")
                .props(f"data-preview-id={self.dialog.id}"),
            ):
                if self.position:
                    preview_bar(
                        self.dialog,
                        Path(self.remote_path).name,
                        *self.position,
                        image=self.media_type == MediaType.IMAGE,
                        retry=self.media_type
                        in (
                            MediaType.PDF,
                            MediaType.OFFICE,
                            MediaType.VIDEO,
                            MediaType.AUDIO,
                        ),
                    )
                if self.media_type == MediaType.IMAGE:
                    self._render_image()
                elif self.media_type == MediaType.VIDEO:
                    self._render_video()
                elif self.media_type == MediaType.AUDIO:
                    self._render_audio()
                elif self.media_type == MediaType.PDF:
                    self._render_pdf(self.media_path)
                elif self.media_type == MediaType.MARKDOWN:
                    self._render_markdown()
                elif self.media_type == MediaType.CSV:
                    self._render_csv()
                elif self.media_type == MediaType.TEXT:
                    with (
                        ui.column()
                        .classes("w-full gap-0")
                        .on(
                            "keydown",
                            lambda: self.dialog.submit(None),
                            js_handler="event => { if (event.key === 'Escape' && event.target.tagName !== 'INPUT') emit(); }",
                        )
                    ):
                        self._render_text()
                elif self.media_type == MediaType.OFFICE:
                    await self._render_office()
                else:
                    self._render_unsupported()
            return await self.dialog
        finally:
            self.keyboard.active = False
            timer = getattr(self, "text_layout_timer", None)
            if timer is not None:
                timer.cancel()
            preview_id = getattr(self, "text_preview_id", None)
            if preview_id and self.dialog.client.has_socket_connection:
                ui.run_javascript(
                    f"document.getElementById({json.dumps(preview_id)})?._disposeTextLayout?.();"
                )
            container = getattr(self, "image_fullscreen_container", None)
            if container is not None and container.client.has_socket_connection:
                ui.run_javascript(
                    f"if (document.fullscreenElement?.id === 'c{container.id}') "
                    "document.exitFullscreen().catch(() => {});"
                )
            self.image_fullscreen_active = False

    def _render_header(self, title: str):
        if self.position:
            return
        with ui.row().classes("w-full items-center justify-between px-4 py-2"):
            ui.label(title).classes("font-bold break-all")
            ui.button(icon="close", on_click=lambda: self.dialog.submit(None)).props(
                f'flat dense aria-label="{_("Close")}"'
            )

    def _render_text_header(
        self, title: str, preview_id: str, *, numbered: bool = True
    ):
        async def toggle_wrap(event):
            await ui.run_javascript(
                (
                    "document.getElementById("
                    f"{json.dumps(preview_id)}"
                    ")?.classList.toggle('stardrive-code-preview-wrap', "
                    f"{json.dumps(bool(event.value))}"
                    ");"
                    f"({TEXT_LINE_LAYOUT_JS})(document.getElementById({json.dumps(preview_id)}));"
                    f"document.getElementById({json.dumps(preview_id)})?._refreshTextFind?.();"
                )
            )

        async def toggle_line_numbers(event):
            await ui.run_javascript(
                f"document.getElementById({json.dumps(preview_id)})"
                f"?.classList.toggle('stardrive-code-preview-numbered', {json.dumps(bool(event.value))});"
                f"({TEXT_LINE_LAYOUT_JS})(document.getElementById({json.dumps(preview_id)}));"
                f"document.getElementById({json.dumps(preview_id)})?._refreshTextFind?.();"
            )

        with ui.row().classes("w-full items-center justify-between gap-3 px-4 py-2"):
            if not self.position:
                ui.label(title).classes("font-bold break-all min-w-0")
            with ui.row().classes("items-center gap-2"):
                ui.switch(
                    _("Line numbers"), value=numbered, on_change=toggle_line_numbers
                ).props("dense").set_enabled(numbered)
                ui.switch(_("Wrap lines"), value=False, on_change=toggle_wrap).props(
                    "dense"
                )
                if not self.position:
                    ui.button(
                        icon="close", on_click=lambda: self.dialog.submit(None)
                    ).props("flat dense")

    def _render_text_find(self, preview_id: str):
        messages = json.dumps(
            {
                "empty": _("Enter text to find."),
                "none": _("No matches."),
                "count": _("{current} of {total} matches"),
            }
        )
        with ui.row().classes("w-full items-center gap-2 px-4 flex-wrap"):
            field = (
                ui.input(_("Find in preview"))
                .props("dense outlined maxlength=1000")
                .classes("min-w-0 flex-1")
            )
            status = (
                ui.label(_("Enter text to find."))
                .props("role=status aria-live=polite")
                .classes("text-sm")
            )

            def script(action=0, query="null"):
                return (
                    f"({TEXT_FIND_JS})(document.getElementById({json.dumps(preview_id)}), "
                    f"document.getElementById('c{status.id}'), {action}, {query}, {messages});"
                )

            # NiceGUI 3.11's Input emits update:value with the string payload.
            # QInput's native input event is not this component's value contract.
            field.on(
                "update:value",
                js_handler="value => {" + script(query="value ?? ''") + "}",
            )
            field.on(
                "keydown",
                js_handler="event => { if(event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); event.target.value = ''; event.target.dispatchEvent(new Event('input', {bubbles:true})); } else if(event.key === 'Enter') { event.preventDefault(); "
                + script(1)
                + "} }",
            )
            for icon, title, direction in [
                ("arrow_upward", _("Previous match"), -1),
                ("arrow_downward", _("Next match"), 1),
            ]:
                ui.button(icon=icon).props(f'flat dense aria-label="{title}"').on(
                    "click", js_handler="() => {" + script(direction) + "}"
                )
        ui.label(
            _(
                "Find searches only the loaded preview; matching is literal and case-sensitive (up to 1,000 characters)."
            )
        ).classes("text-xs px-4 pb-2")

    def _set_image_zoom(self, step: int):
        # Scale the layout box, rather than a transform: every edge stays scrollable.
        self.image_zoom_step = max(0, min(6, step))
        percent = 100 + self.image_zoom_step * 50
        self.image_canvas.style(f"width: {percent}%; height: {percent}%")
        self.image_zoom_label.set_text(f"{percent}%")
        self.image_zoom_out.set_enabled(self.image_zoom_step > 0)
        self.image_zoom_in.set_enabled(self.image_zoom_step < 6)
        self.image_zoom_reset.set_enabled(self.image_zoom_step > 0)

    def _image_fullscreen_changed(self, event):
        self.image_fullscreen_active = bool(event.args)
        active = self.image_fullscreen_active
        self.image_fullscreen_button.props(
            f'icon={"fullscreen_exit" if active else "fullscreen"} '
            f'aria-label="{_("Exit fullscreen") if active else _("Enter fullscreen")}" '
            f"aria-pressed={str(active).lower()}"
        )

    def _render_image(self):
        self.image_fullscreen_active = False
        self.image_fullscreen_container = ui.column().classes(
            "w-full gap-0 stardrive-image-fullscreen"
        )
        # NiceGUI provides layout/buttons; actual fullscreen needs a browser user
        # gesture. Element-local events disappear with the dialog's content;
        # there are no document listeners to accumulate across opens/clients.
        ui.html(
            """<style>
            .stardrive-image-fullscreen:fullscreen {
                width: 100vw; height: 100dvh; background: var(--q-dark, #1d1d1d);
                color: white; overflow: auto;
            }
            .stardrive-image-fullscreen:fullscreen .stardrive-image-viewport {
                flex: 1 1 0%; height: auto !important; min-height: 0;
            }
            .stardrive-image-fullscreen:fullscreen > .q-card__section {
                display: none;
            }
        </style>""",
            sanitize=False,
        )
        self.image_fullscreen_container.on(
            "fullscreenchange",
            self._image_fullscreen_changed,
            js_handler="(event) => emit(document.fullscreenElement === event.currentTarget)",
        )
        # Keep Escape available on focused buttons (ui.keyboard intentionally
        # ignores them so Space continues to activate the focused control).
        self.image_fullscreen_container.on(
            "keydown",
            lambda: self.dialog.submit(None),
            js_handler="""(event) => {
                if (event.key !== 'Escape') return;
                if (document.fullscreenElement === event.currentTarget) {
                    event.preventDefault();
                    event.stopPropagation();
                    document.exitFullscreen().catch(() => {});
                } else if (!document.fullscreenElement) {
                    event.stopPropagation();
                    emit();
                }
            }""",
        )
        with self.image_fullscreen_container:
            self._render_image_content()

    def _render_image_content(self):
        self._render_header(Path(self.media_path).name)
        self.image_zoom_step = 0
        with ui.row().classes("w-full items-center gap-2 px-4 flex-wrap"):
            self.image_zoom_out = (
                ui.button(
                    icon="zoom_out",
                    on_click=lambda: self._set_image_zoom(self.image_zoom_step - 1),
                )
                .props("flat dense")
                .tooltip(_("Zoom out"))
            )
            self.image_zoom_out.props(f'aria-label="{_("Zoom out")}"')
            self.image_zoom_label = ui.label("100%")
            self.image_zoom_in = (
                ui.button(
                    icon="zoom_in",
                    on_click=lambda: self._set_image_zoom(self.image_zoom_step + 1),
                )
                .props("flat dense")
                .tooltip(_("Zoom in"))
            )
            self.image_zoom_in.props(f'aria-label="{_("Zoom in")}"')
            self.image_zoom_reset = ui.button(
                _("Fit to window"), on_click=lambda: self._set_image_zoom(0)
            ).props("flat dense")
            self.image_fullscreen_button = ui.button(icon="fullscreen").props(
                f'flat dense aria-label="{_("Enter fullscreen")}" aria-pressed=false'
            )
            target = f"c{self.image_fullscreen_container.id}"
            self.image_fullscreen_button.on(
                "click",
                lambda: ui.notify(
                    _("Fullscreen is unavailable or was denied"), type="warning"
                ),
                js_handler=f"""async () => {{
                    const target = document.getElementById({json.dumps(target)});
                    try {{
                        if (document.fullscreenElement === target) {{
                            await document.exitFullscreen();
                        }} else {{
                            if (!target?.requestFullscreen) throw new Error();
                            await target.requestFullscreen();
                        }}
                    }} catch {{ emit(); }}
                }}""",
            )
        with (
            ui.element("div")
            .classes("w-full overflow-auto stardrive-image-viewport")
            .style("height: 55vh; min-height: 0")
        ):
            self.image_canvas = ui.element("div").style("width: 100%; height: 100%")
            with self.image_canvas:
                image = (
                    ui.image(self.preview_url or self.media_path)
                    .props("fit=contain")
                    .style("width: 100%; height: 100%")
                )
                if self.position:
                    with image.add_slot("error"):
                        with ui.column().classes("items-center"):
                            ui.label(_("Could not load preview."))
                            ui.button(
                                _("Retry"), on_click=lambda: self.dialog.submit("retry")
                            )
        self._set_image_zoom(0)

        if not should_render_image_information(
            self.is_streaming_backend, self.image_info
        ):
            return

        with ui.card_section().classes("w-full"):
            with ui.row(wrap=False).classes("w-full items-start gap-6"):
                # 左侧信息
                with ui.column().classes("flex-1 min-w-0"):
                    label(_("Image Information"), extra_classes="text-lg font-bold")

                    with ui.column().classes("gap-2 text-sm"):
                        for k, v in self.image_info.items():
                            if k == _("GPS"):
                                continue
                            with ui.row().classes("gap-2 break-all"):
                                ui.label(k).classes("w-24 shrink-0 font-medium")
                                ui.label(str(v)).classes("flex-1")

                # 右侧地图
                if _("GPS") in self.image_info:
                    gps = self.image_info[_("GPS")]
                    with ui.column().classes("flex-1 min-w-[300px]"):
                        label(_("Location"), extra_classes="text-lg font-bold")

                        m = ui.leaflet(
                            center=(gps["Latitude"], gps["Longitude"]),
                            zoom=15,
                        ).classes("w-full rounded-l overflow-hidden")
                        m.marker(latlng=m.center)

    def _render_video(self):
        self._render_header(Path(self.media_path).name)
        self.video_ref = ui.video(
            self.preview_url or self.media_path,
            controls=True,
            autoplay=False,
        ).classes("w-full max-h-[600px] object-contain bg-black")

    def _render_audio(self):
        self._render_header(Path(self.media_path).name)
        with ui.column().classes("w-full items-center gap-4 p-6"):
            ui.icon("music_note", size="64px")
            ui.label(Path(self.media_path).name).classes("text-lg")

            self.audio_ref = ui.audio(
                self.preview_url or self.media_path,
                controls=True,
                autoplay=False,
            ).classes("w-full")

    def _render_pdf(self, pdf_path: Path | str):
        self._render_header(Path(pdf_path).name)
        preview_url = (
            self.preview_url
            if self.is_streaming_backend
            else create_preview_file_url(pdf_path)
        )
        ui.html(
            f'<iframe title="{html.escape(Path(self.remote_path).name,quote=True)}" src="{preview_url}" class="w-full h-[75vh] border-0"></iframe>',
            sanitize=False,
        ).classes("w-full")

    def _read_text_preview(self) -> tuple[str, bool]:
        if self.is_streaming_backend:
            data = b"".join(
                self.file_manager.download_file_with_stream(
                    self.remote_path, 0, MAX_TEXT_PREVIEW_BYTES + 1
                )
            )
            truncated = len(data) > MAX_TEXT_PREVIEW_BYTES
            return (
                data[:MAX_TEXT_PREVIEW_BYTES].decode("utf-8", errors="replace"),
                truncated,
            )
        with self.media_path.open("rb") as file:
            data = file.read(MAX_TEXT_PREVIEW_BYTES + 1)
        truncated = len(data) > MAX_TEXT_PREVIEW_BYTES
        text = data[:MAX_TEXT_PREVIEW_BYTES].decode("utf-8", errors="replace")
        return text, truncated

    def _render_text_limit_notice(self, truncated: bool):
        if truncated:
            ui.label(
                _("Preview is limited to the first {size} MB.").format(
                    size=MAX_TEXT_PREVIEW_BYTES // (1024 * 1024)
                )
            ).classes("text-xs text-orange-600 px-4 pb-2")

    def _render_text(self):
        preview_id = (
            "stardrive-code-preview-"
            + hashlib.sha256(self.media_path.as_posix().encode("utf-8")).hexdigest()[
                :12
            ]
        )
        self.text_preview_id = preview_id
        text, truncated = self.prepared_text or self._read_text_preview()
        # Bound added DOM nodes and serialized mirror bytes independently of the
        # existing read limit. Large previews retain their original plain body.
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        line_count = normalized.count("\n") + 1
        line_mirror = ""
        if line_count <= MAX_LINE_NUMBER_LINES:
            candidate = "".join(
                f'<span class="stardrive-text-line">{html.escape(line) or "&#8203;"}</span>'
                for line in normalized.split("\n")
            )
            if len(candidate.encode("utf-8")) <= MAX_LINE_NUMBER_MIRROR_BYTES:
                line_mirror = candidate
        numbered = bool(line_mirror)
        self._render_text_header(
            Path(self.media_path).name, preview_id, numbered=numbered
        )
        if not numbered:
            ui.label(_("Line numbers are unavailable for this large preview.")).classes(
                "text-xs text-orange-600 px-4 pb-2"
            )
        self._render_text_find(preview_id)
        self._render_text_limit_notice(truncated)
        should_highlight = should_highlight_text(self.media_path, text, truncated)
        if should_highlight:
            ensure_highlight_assets()
        else:
            ensure_code_preview_style()
        # Mirror only the layout; keep the original code intact for copying and highlighting.
        number_width = len(str(line_count))
        numbered_class = " stardrive-code-preview-numbered" if numbered else ""
        escaped = html.escape(text)
        language = detect_highlight_language(self.media_path)
        code_class = f"language-{language}" if language else ""
        highlight_attr = ' data-stardrive-highlight="1"' if should_highlight else ""
        ui.html(
            (
                f'<div id="{preview_id}" class="stardrive-code-preview{numbered_class} w-full h-[75vh] overflow-auto" style="--line-number-width: {number_width}ch">'
                f'<pre><code class="{code_class}"{highlight_attr}>{escaped}</code>'
                f'<span class="stardrive-text-lines" aria-hidden="true">{line_mirror}</span></pre>'
                "</div>"
            ),
            sanitize=False,
        ).classes("w-full").on(
            "copy",
            js_handler="""event => {
                const selection = window.getSelection();
                const code = event.currentTarget.querySelector('code');
                if (!code || !selection || selection.rangeCount !== 1) return;
                const range = selection.getRangeAt(0);
                if (!code.contains(range.startContainer) ||
                    !code.contains(range.endContainer) || !event.clipboardData) return;
                // Browser rendered selection can omit a trailing newline.
                // Use the selected DOM text, excluding the line-number mirror.
                event.clipboardData.setData('text/plain', range.toString());
                event.preventDefault();
            }""",
        )

        async def watch_layout():
            await ui.run_javascript(
                f"({TEXT_LAYOUT_WATCH_JS})(document.getElementById({json.dumps(preview_id)}));"
            )

        self.text_layout_timer = ui.timer(0.1, watch_layout, once=True)

    def _render_markdown(self):
        self._render_header(Path(self.media_path).name)
        text, truncated = self.prepared_text or self._read_text_preview()
        self._render_text_limit_notice(truncated)
        ensure_highlight_assets()
        with ui.scroll_area().classes("w-full h-[75vh] px-4"):
            ui.markdown(text).classes("stardrive-markdown-preview w-full")

    def _render_csv(self):
        self._render_header(Path(self.media_path).name)
        text, truncated = self.prepared_text or self._read_text_preview()
        self._render_text_limit_notice(truncated)

        delimiter = "\t" if self.suffix == ".tsv" else ","
        rows = list(csv.reader(text.splitlines(), delimiter=delimiter))
        if not rows:
            ui.label(_("This file is empty.")).classes("p-6")
            return

        headers = rows[0][:20]
        body_rows = rows[1:201]
        if not headers:
            self._render_text()
            return

        columns = [
            {
                "name": f"col_{index}",
                "label": header or f"Column {index + 1}",
                "field": f"col_{index}",
                "align": "left",
            }
            for index, header in enumerate(headers)
        ]
        table_rows = [
            {
                f"col_{index}": row[index] if index < len(row) else ""
                for index in range(len(headers))
            }
            for row in body_rows
        ]
        ui.table(columns=columns, rows=table_rows, pagination=20).classes(
            "w-full h-[75vh]"
        )

    async def _render_office(self):
        if not find_libreoffice_command():
            self._render_libreoffice_installation_guide()
            return

        if self.is_streaming_backend:
            self.preview_url = create_storage_preview_url(
                self.file_manager.user_id, self.remote_path, office=True
            )
            self._render_pdf(self.media_path)
            return
        pdf_path, error = self.converted
        if error:
            self._render_unsupported(error)
            ui.button(_("Retry"), on_click=lambda: self.dialog.submit("retry"))
            return
        self._render_pdf(pdf_path)

    def _convert_office_to_pdf(self) -> tuple[Path | None, str | None]:
        converter = find_libreoffice_command()
        if not converter:
            return None, _(
                "Preview is not available for {suffix} files because LibreOffice is not installed."
            ).format(suffix=self.suffix or _("this file type"))

        cache_path = build_office_preview_cache_path(self.media_path)
        if cache_path.exists():
            return cache_path, None

        PREVIEW_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=PREVIEW_CACHE_DIR) as temp_dir:
            command = [
                converter,
                "--headless",
                "--nologo",
                "--nofirststartwizard",
                "--convert-to",
                "pdf",
                "--outdir",
                temp_dir,
                self.media_path.as_posix(),
            ]
            try:
                subprocess.run(
                    command,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
            except subprocess.TimeoutExpired:
                return None, _("Preview conversion timed out.")
            except subprocess.CalledProcessError as error:
                return None, _("Failed to convert this file for preview.")

            generated_pdf = Path(temp_dir) / f"{self.media_path.stem}.pdf"
            if not generated_pdf.exists():
                candidates = list(Path(temp_dir).glob("*.pdf"))
                if not candidates:
                    return None, _("Failed to convert this file for preview.")
                generated_pdf = candidates[0]

            shutil.move(generated_pdf, cache_path)
            return cache_path, None

    def _render_libreoffice_installation_guide(self):
        self._render_header(Path(self.media_path).name)
        with ui.column().classes("w-full items-center gap-5 p-8 text-center"):
            ui.icon("description", size="64px").style(f"color: {theme().warning}")
            with ui.column().classes("items-center gap-1"):
                ui.label(_("Office preview needs LibreOffice")).classes(
                    "text-xl font-bold"
                )
                ui.label(
                    _(
                        "LibreOffice is required on the StarDrive server to preview Word, Excel, and PowerPoint files."
                    )
                ).classes("text-sm text-gray-600 dark:text-gray-300 max-w-[560px]")

            with ui.card().classes(
                "w-full max-w-[560px] text-left bg-blue-50 dark:bg-blue-950"
            ):
                with ui.row(wrap=False).classes("items-start gap-3"):
                    ui.icon("info", size="20px").style(f"color: {theme().info}")
                    ui.label(
                        _(
                            "This is a server configuration step. Visitors do not need to install anything on their own computers."
                        )
                    ).classes("text-sm")

            with ui.column().classes("w-full max-w-[560px] gap-3 text-left"):
                ui.label(
                    _("Ask a server administrator to install LibreOffice:")
                ).classes("font-medium")
                for platform, command in (
                    ("macOS", "brew install --cask libreoffice"),
                    (
                        "Ubuntu / Debian",
                        "sudo apt update && sudo apt install -y libreoffice libreoffice-calc",
                    ),
                    (
                        "Fedora / RHEL",
                        "sudo dnf install -y libreoffice libreoffice-calc",
                    ),
                ):
                    with ui.column().classes("gap-1"):
                        ui.label(platform).classes("text-sm font-medium")
                        ui.label(command).classes(
                            "w-full rounded bg-gray-100 dark:bg-gray-800 px-3 py-2 "
                            "font-mono text-xs break-all"
                        )
                ui.label(
                    _(
                        "For Docker deployments, rebuild and redeploy using this project's Dockerfile; it already includes LibreOffice."
                    )
                ).classes("text-sm text-gray-600 dark:text-gray-300")

            ui.label(
                _("After installation, restart StarDrive and reopen this file.")
            ).classes("text-sm text-gray-600 dark:text-gray-300")
            ui.button(_("Close"), on_click=lambda: self.dialog.submit(None)).props(
                "flat"
            )

    def _render_unsupported(self, message: str | None = None):
        suffix = self.suffix or _("unknown")
        self._render_header(Path(self.media_path).name)
        with ui.column().classes("w-full items-center gap-4 p-8 text-center"):
            ui.icon("visibility_off", size="64px").classes("text-orange-500")
            ui.label(_("Preview unavailable")).classes("text-xl font-bold")
            ui.label(
                message
                or _("Preview is not available for this file type: {suffix}").format(
                    suffix=suffix
                )
            ).classes("text-sm text-gray-600 dark:text-gray-300")
            ui.button(_("Close"), on_click=lambda: self.dialog.submit(None)).props(
                "flat"
            )
