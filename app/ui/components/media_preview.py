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
    preview_file_url_prefix,
)
from app.core.i18n import _
from app.core.paths import PREVIEW_CACHE_DIR
from app.services.file_service import (
    StorageManager,
    get_image_info,
)
from app.services.share_preview import MAX_OFFICE_BYTES, SharePreview
from app.storage.common.io import finish_io
from app.ui.components.dialog import Dialog
from app.ui.components.notify import notify
from app.ui.components.preview_assets import (
    CODE_PREVIEW_STYLE_JS,
    HIGHLIGHT_RUNTIME_JS,
    TEXT_FIND_JS,
    TEXT_LAYOUT_WATCH_JS,
    TEXT_LINE_LAYOUT_JS,
)
from app.ui.components.preview_shell import PreviewKeys, preview_bar, preview_button
from app.ui.theme import theme


class ImageViewport(ui.element, component="image_viewport.js"):
    """Use Quasar TouchPan for dragging zoomed images locally."""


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
    shared: SharePreview | None = None

    def __init__(
        self,
        file_manager: StorageManager,
        media_path: Path,
        *,
        shared: SharePreview | None = None,
    ):
        if shared and (
            file_manager is not shared.manager or str(media_path) != shared.path
        ):
            raise ValueError("Mismatched share preview target")
        super().__init__()
        self.shared = shared
        self.file_manager = file_manager
        self.remote_path = str(media_path)
        self.is_streaming_backend = (
            shared is not None or self.file_manager.local_path is None
        )
        self.media_path = (
            Path(media_path)
            if self.is_streaming_backend
            else self.file_manager.local_path(str(media_path))
        )
        self.preview_url = (
            create_storage_preview_url(self.file_manager.user_id, self.remote_path)
            if self.is_streaming_backend and not shared
            else None
        )
        self.suffix = media_path.suffix.lower()
        self.media_type = self._detect_media_type()
        # Show Markdown as source so opening a share never loads embedded links.
        if shared and self.media_type == MediaType.MARKDOWN:
            self.media_type = MediaType.TEXT
        self.preview_error: str | None = None

        with self.lifecycle_container:
            self.keyboard = PreviewKeys(
                on_key=self.handle_key, ignore=["input", "select", "textarea", "button"]
            )
        self.keyboard.props.update(dialogId=self.dialog.id, navigate=False)
        self.video_ref = self.audio_ref = None
        self.image_info = {}

    async def _prepare_shared(self):
        target = self.shared
        if self.media_type == MediaType.OFFICE:
            converter = find_libreoffice_command()
            if not converter:
                self.preview_error = _("Office preview needs LibreOffice")
                return
            async with _office_conversion:
                if not self.dialog.value:
                    return
                size = await target.check_file()
                if size > MAX_OFFICE_BYTES:
                    self.preview_error = _(
                        "Office previews on share links are limited to {size} MiB."
                    ).format(size=MAX_OFFICE_BYTES // (1024 * 1024))
                    return
                try:
                    await finish_io(target.convert_office, converter)
                except subprocess.TimeoutExpired:
                    self.preview_error = _("Preview conversion timed out.")
                    return
                except (OSError, subprocess.CalledProcessError, ValueError):
                    self.preview_error = _("Failed to convert this file for preview.")
                    return
        else:
            size = await target.check_file()
            if self.media_type in (MediaType.TEXT, MediaType.CSV):
                self.prepared_text = (
                    await finish_io(self._read_text_preview) if size else ("", False)
                )
                return
            if self.media_type == MediaType.UNSUPPORTED:
                return
        self.preview_url = f"/api/{preview_file_url_prefix}/share/{target.register()}"

    async def prepare(self):
        if self.shared:
            return await self._prepare_shared()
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
                        allow_share=not self.shared,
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

    def _render_header(self, title: str, *, tools=None, truncated=False):
        with ui.element("header").classes("w-full shrink-0"):
            preview_bar(
                self.dialog,
                Path(self.remote_path).name if self.position else title,
                *(self.position or ()),
                retry=bool(self.position)
                and self.media_type
                in (
                    MediaType.PDF,
                    MediaType.OFFICE,
                    MediaType.VIDEO,
                    MediaType.AUDIO,
                ),
                tools=tools,
                allow_share=not self.shared,
            )
            self._render_text_limit_notice(truncated)

    def _render_text_header(self, preview_id: str, truncated: bool):
        def tools():
            wrap = preview_button("wrap_text", _("Wrap lines")).props(
                "aria-pressed=false"
            )
            wrap.on(
                "click",
                js_handler=f"""event => {{
                    const root = document.getElementById({json.dumps(preview_id)});
                    const active = root.classList.toggle('stardrive-code-preview-wrap');
                    event.currentTarget.setAttribute('aria-pressed', String(active));
                    if (root._refreshTextFind) root._refreshTextFind();
                    else ({TEXT_LINE_LAYOUT_JS})(root);
                }}""",
            )
            find = preview_button("search", _("Find in preview")).props(
                "aria-expanded=false"
            )
            find.on(
                "click",
                js_handler="""event => {
                    const button = event.currentTarget;
                    const panel = button.closest('.sd-preview').querySelector('.sd-preview-find');
                    const input = panel.querySelector('input');
                    const open = !panel.classList.toggle('hidden');
                    button.setAttribute('aria-expanded', String(open));
                    if (open) input.focus();
                    else {
                        input.value = '';
                        input.dispatchEvent(new Event('input', {bubbles:true}));
                    }
                }""",
            )

            self._render_text_find(preview_id)

        self._render_header(
            Path(self.media_path).name, tools=tools, truncated=truncated
        )

    def _render_text_find(self, preview_id: str):
        messages = json.dumps(
            {
                "empty": _("Enter text to find."),
                "none": _("No matches."),
                "count": _("{current} of {total} matches"),
            }
        )
        with ui.row().classes(
            "sd-preview-find hidden w-full items-center gap-2 px-4 py-2"
        ):
            field = (
                ui.input(_("Find in preview"))
                .props("dense outlined maxlength=1000")
                .classes("min-w-0 flex-1")
            )
            field.tooltip(
                _(
                    "Find searches only the loaded preview; matching is literal and case-sensitive (up to 1,000 characters)."
                )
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
                preview_button(icon, title).on(
                    "click", js_handler="() => {" + script(direction) + "}"
                )

    def _set_image_zoom(self, step: int):
        # Scale the layout box, rather than a transform: every edge stays scrollable.
        self.image_zoom_step = max(0, min(6, step))
        percent = 100 + self.image_zoom_step * 50
        self.image_canvas.style(f"width: {percent}%; height: {percent}%")
        self.image_viewport.props["scale"] = percent / 100
        self.image_zoom_label.set_text(f"{percent}%")
        self.image_zoom_out.set_enabled(self.image_zoom_step > 0)
        self.image_zoom_in.set_enabled(self.image_zoom_step < 6)
        self.image_zoom_reset.set_enabled(self.image_zoom_step > 0)

    def _image_tools(self):
        self.image_zoom_out = preview_button(
            "zoom_out",
            _("Zoom out"),
            lambda: self._set_image_zoom(self.image_zoom_step - 1),
        )
        self.image_zoom_label = ui.label("100%").classes("sd-image-scale")
        self.image_zoom_in = preview_button(
            "zoom_in",
            _("Zoom in"),
            lambda: self._set_image_zoom(self.image_zoom_step + 1),
        )
        self.image_zoom_reset = preview_button(
            "fit_screen", _("Fit to window"), lambda: self._set_image_zoom(0)
        )
        if should_render_image_information(self.is_streaming_backend, self.image_info):
            with preview_button("info_outline", _("Image Information")):
                with ui.menu().classes("sd-image-info"):
                    for key, value in self.image_info.items():
                        if key != _("GPS"):
                            with ui.row().classes("w-full gap-2"):
                                ui.label(key).classes("w-24 shrink-0 font-medium")
                                ui.label(str(value)).classes("flex-1 min-w-0 break-all")
                    if _("GPS") in self.image_info:
                        gps = self.image_info[_("GPS")]
                        ui.label(_("Location")).classes("font-medium")
                        location = ui.leaflet(
                            center=(gps["Latitude"], gps["Longitude"]),
                            zoom=15,
                        ).classes("w-full h-48 rounded-lg overflow-hidden")
                        location.marker(latlng=location.center)

    def _render_image(self):
        self.image_zoom_step = 0
        self._render_header(Path(self.media_path).name, tools=self._image_tools)
        self.image_viewport = ImageViewport().classes(
            "w-full overflow-auto stardrive-image-viewport"
        )
        with self.image_viewport:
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

    def _render_video(self):
        self._render_header(Path(self.media_path).name)
        self.video_ref = ui.video(
            self.preview_url or self.media_path,
            controls=True,
            autoplay=False,
        ).classes("w-full max-h-[600px] object-contain bg-black")

        if self.shared:
            self.video_ref.on(
                "error",
                lambda: notify.error(_("Could not load preview.")),
            )

    def _render_audio(self):
        self._render_header(Path(self.media_path).name)
        self.audio_ref = ui.audio(
            self.preview_url or self.media_path,
            controls=True,
            autoplay=False,
        ).classes("w-full")

        if self.shared:
            self.audio_ref.on(
                "error",
                lambda: notify.error(_("Could not load preview.")),
            )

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
        if self.shared:
            preview_id = f"stardrive-code-preview-{self.dialog.id}"
        self.text_preview_id = preview_id
        text, truncated = self.prepared_text or self._read_text_preview()
        # Bound added DOM nodes and serialized mirror bytes independently of the
        # existing read limit. Large previews draw only visible line numbers.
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
        self._render_text_header(preview_id, truncated)
        should_highlight = should_highlight_text(self.media_path, text, truncated)
        if should_highlight:
            ensure_highlight_assets()
        else:
            ensure_code_preview_style()
        # Mirror only the layout; keep the original code intact for copying and highlighting.
        number_width = len(str(line_count))
        virtual = "" if line_mirror else f' data-virtual-lines="{line_count}"'
        escaped = html.escape(text)
        language = detect_highlight_language(self.media_path)
        code_class = f"language-{language}" if language else ""
        highlight_attr = ' data-stardrive-highlight="1"' if should_highlight else ""
        ui.html(
            (
                f'<div id="{preview_id}" class="stardrive-code-preview stardrive-code-preview-numbered w-full h-[75vh] overflow-auto"{virtual} style="--line-number-width: {number_width}ch">'
                f'<pre><code class="{code_class}"{highlight_attr}>{escaped}</code>'
                f'<span class="stardrive-text-lines" aria-hidden="true">{line_mirror}</span></pre>'
                "</div>"
            ),
            sanitize=False,
        ).classes("sd-preview-source w-full").on(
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
        text, truncated = self.prepared_text or self._read_text_preview()
        self._render_header(Path(self.media_path).name, truncated=truncated)
        ensure_highlight_assets()
        with ui.scroll_area().classes("w-full h-[75vh] px-4"):
            ui.markdown(text).classes("stardrive-markdown-preview w-full")

    def _render_csv(self):
        text, truncated = self.prepared_text or self._read_text_preview()
        delimiter = "\t" if self.suffix == ".tsv" else ","
        try:
            rows = list(csv.reader(text.splitlines(), delimiter=delimiter))
        except csv.Error:
            self._render_text()
            return
        if rows and not rows[0]:
            self._render_text()
            return
        self._render_header(Path(self.media_path).name, truncated=truncated)
        if not rows:
            ui.label(_("This file is empty.")).classes("p-6")
            return

        headers = rows[0][:20]
        body_rows = rows[1:201]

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
        if self.shared:
            if self.preview_error:
                self._render_unsupported(self.preview_error)
            else:
                self._render_pdf(self.media_path)
            return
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
