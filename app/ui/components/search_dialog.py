import asyncio
import html
import json
from pathlib import Path
from typing import Optional

from nicegui import events, ui

from app.core.i18n import _
from app.schemas.file_schema import (
    DirMetadata,
    FileMetadata,
    FileType,
)
from app.services.file_service import (
    StorageManager,
    get_file_icon,
)
from app.ui.components.browser_filters import parse_date_range, parse_size_range
from app.ui.components.dialog import Dialog
from app.ui.components.search_cursor import (
    SearchCursor,
    SearchFilters,
    parse_extensions,
)


class SearchDialog(Dialog):
    PAGE_SIZE = 30
    authorize = None
    initial_query = ""
    preview_requested = False
    user_timezone = None
    cursor: SearchCursor | None = None
    filters = SearchFilters()

    def __init__(self, file_service: StorageManager, current_path: Path):
        # NiceGUI places a dialog's lifetime sentinel in the originating slot.
        # Own that slot so disposing this one-shot dialog releases the sentinel too.
        super().__init__()
        self.client = self.dialog.client
        self.search_input: Optional[ui.input] = None
        self.file_manager = file_service
        self.current_path = current_path
        self.last_query: Optional[str] = None
        self.results_list: Optional[ui.list] = None
        self.shown = set()
        self.offset = 0
        self.loading = False
        self.has_more = True
        self.search_task: Optional[asyncio.Task] = None
        self.generation = 0
        self.active = False
        self.suspended = False
        self.disposed = False
        self.reconnect_key = f"search-dialog-{self.dialog.id}"
        self.dialog.on("hide", self.close_search)
        self.dialog.client.on_disconnect(self.pause_search)
        self.dialog.client.on_connect(self.resume_search)

    def pause_search(self):
        if self.disposed or not self.active:
            return
        # Keep the visible dialog usable after a transient connection loss.
        self.suspended = True
        self.invalidate()

    async def resume_search(self):
        if self.disposed:
            return
        self.suspended = False
        if self.active:
            if self.authorize and not await self.authorize():
                self.dialog.close()
                return
            await self.load_more()

    def invalidate(self):
        """Invalidate before cancellation: a backend may finish after cancellation."""
        self.generation += 1
        if self.cursor:
            self.cursor.close()
            self.cursor = None
        if self.search_task:
            self.search_task.cancel()
        self.search_task = None
        self.loading = False

    def close_search(self):
        self.active = False
        self.invalidate()

    def dispose(self):
        """Release the one-shot file-browser dialog, including client callbacks."""
        if self.disposed:
            return
        self.close_search()
        self.disposed = True
        client = self.client
        client.disconnect_handlers.remove(self.pause_search)
        client.connect_handlers.remove(self.resume_search)
        super().dispose()
        if client.has_socket_connection:
            self._update_reconnect_handler(install=False)

    def _update_reconnect_handler(self, *, install: bool):
        # NiceGUI 3.11.1 reconnects with the initial message ID after acknowledgments
        # have pruned it, forcing a page reload (upstream issue #6018 / fix #6019).
        # Keep the workaround scoped to this open dialog and retain replay checks.
        self.client.run_javascript(
            """(() => {
                const manager = window.socket?.io;
                if (!manager) return;
                const handlers = manager.stardriveSearchHandlers ||= {};
                const key = """
            + json.dumps(self.reconnect_key)
            + """;
                if (handlers[key]) {
                    manager.off('reconnect_attempt', handlers[key]);
                    delete handlers[key];
                }
                if ("""
            + json.dumps(install)
            + """) {
                    handlers[key] = () => {
                        manager.opts.query.next_message_id = window.nextMessageId;
                    };
                    manager.on('reconnect_attempt', handlers[key]);
                }
            })();"""
        )

    async def open(self) -> Optional[FileMetadata | DirMetadata | None]:
        if self.disposed:
            raise RuntimeError("Search dialog has been disposed")
        self.close_search()
        self.dialog.clear()
        self.last_query = None
        self.shown.clear()
        self.filters = SearchFilters()
        self.offset = 0
        self.has_more = True
        self.active = True
        with self.dialog, ui.card().tight().classes("sd-search"):
            with ui.row(wrap=False).classes("w-full items-center px-4"):
                self.search_input = (
                    ui.input(
                        label=_("Name (optional)"),
                        value=self.initial_query,
                        on_change=self.on_input_change,
                    )
                    .classes("flex-grow min-w-0")
                    .props("autofocus clearable")
                )
                with self.search_input.add_slot("append"):
                    ui.icon("search")
                ui.button(icon="close", on_click=self.dialog.close).props(
                    "flat round"
                ).props["aria-label"] = _("Close")
            ui.label(
                _("Search from {path}, including subfolders").format(
                    path=(
                        str(self.current_path)
                        if self.current_path.parts
                        else _("My files")
                    )
                )
            ).classes("text-sm sd-muted px-4 break-all")
            self.build_filters()
            with ui.scroll_area(on_scroll=self.on_scroll).classes(
                "w-full flex-1"
            ) as self.scroll:
                self.results_list = (
                    ui.list().classes("w-full").props("bordered separator")
                )
            self.status = (
                ui.label(_("Enter a name or choose filters."))
                .classes("px-4 pb-3 sd-muted")
                .props('role="status" aria-live="polite"')
            )
            self.retry = ui.button(_("Retry search"), on_click=self.load_more).props(
                "flat no-caps"
            )
            self.retry.set_visibility(False)
        if self.initial_query:
            await self.on_input_change()
        self._update_reconnect_handler(install=True)
        try:
            return await self.dialog
        finally:
            self.close_search()

    def build_filters(self):
        with ui.row().classes("w-full items-center justify-between gap-1 px-3 py-1"):
            self.filter_button = ui.button(
                _("Filters"), icon="tune", on_click=self.toggle_filters
            ).props("flat no-caps aria-expanded=false")
            ui.button(
                _("Reset filters"), icon="restart_alt", on_click=self.reset_filters
            ).props("flat no-caps")
        self.summary = ui.label().classes("text-sm sd-muted px-4 pb-2 break-all")
        self.summary.set_visibility(False)
        with ui.grid().classes("sd-search-filters w-full px-4 pb-3") as self.panel:
            self.kind = ui.select(
                {
                    "all": _("All items"),
                    "file": _("Files only"),
                    "dir": _("Folders only"),
                },
                label=_("Entry type"),
                value="all",
                on_change=self.on_input_change,
            ).props("outlined dense")

            def field(label, props=""):
                return ui.input(label, on_change=self.on_input_change).props(
                    "outlined dense clearable " + props
                )

            self.extensions = field(_("Extensions (pdf, txt)"))
            self.minimum = field(_("Minimum size (MiB)"), "inputmode=decimal")
            self.maximum = field(_("Maximum size (MiB)"), "inputmode=decimal")
            self.start = field(_("Updated on or after (YYYY-MM-DD)"))
            self.end = field(_("Updated on or before (YYYY-MM-DD)"))
            self.folder_hint = ui.label(
                _("Size and extension filters only apply to files.")
            ).classes("text-sm sd-muted col-span-full")
            self.folder_hint.set_visibility(False)
        self.panel.set_visibility(False)

    def toggle_filters(self):
        self.panel.set_visibility(not self.panel.visible)
        self.filter_button.props["aria-expanded"] = str(self.panel.visible).lower()
        self.summary.set_visibility(not self.panel.visible and bool(self.summary.text))

    async def reset_filters(self):
        self.kind.set_value("all")
        for control in (
            self.search_input,
            self.extensions,
            self.minimum,
            self.maximum,
            self.start,
            self.end,
        ):
            control.set_value("")
        await self.on_input_change()

    def read_filters(self):
        if self.kind.value not in ("all", "dir", "file"):
            raise ValueError(_("Invalid entry type."))
        folders = self.kind.value == "dir"
        self.folder_hint.set_visibility(folders)
        for field in (self.extensions, self.minimum, self.maximum):
            if folders:
                field.set_value("")
            field.set_enabled(not folders)
        try:
            extensions = parse_extensions(self.extensions.value or "")
        except ValueError:
            raise ValueError(
                _("Enter extensions separated by commas, such as pdf, txt.")
            ) from None
        try:
            sizes = parse_size_range(self.minimum.value, self.maximum.value)
        except ValueError as exc:
            raise ValueError(
                _("Minimum size must not exceed maximum size.")
                if str(exc) == "reversed_range"
                else _("Enter a finite, non-negative size in MiB.")
            ) from None
        try:
            dates = parse_date_range(self.start.value, self.end.value)
        except ValueError as exc:
            raise ValueError(
                _("Start date must not exceed end date.")
                if str(exc) == "reversed_range"
                else _("Enter a valid date in YYYY-MM-DD format.")
            ) from None
        return SearchFilters(self.kind.value, extensions, sizes, dates)

    def update_summary(self, filters):
        parts = []
        if filters.kind != "all":
            parts.append(self.kind.options[filters.kind])
        if filters.extensions:
            parts.append(", ".join(sorted(filters.extensions)))
        if filters.sizes != (None, None):
            parts.append(
                f"{self.minimum.value or '…'} – {self.maximum.value or '…'} MiB"
            )
        if filters.dates != (None, None):
            parts.append(f"{self.start.value or '…'} – {self.end.value or '…'}")
        self.summary.set_text("  /  ".join(parts))
        self.summary.set_visibility(not self.panel.visible and bool(parts))
        self.filter_button.set_text(
            _("Filters") + (f" ({filters.count})" if filters.count else "")
        )

    async def on_input_change(self):
        if not self.active:
            return
        query = (self.search_input.value or "").strip()
        error = ""
        try:
            filters = self.read_filters()
        except ValueError as exc:
            error = str(exc)
            filters = SearchFilters()
        if not error and query == self.last_query and filters == self.filters:
            return
        self.invalidate()
        self.last_query = None if error else query
        self.filters = filters
        self.update_summary(filters)
        self.offset = 0
        self.shown.clear()
        self.has_more = not error and bool(query or filters.count)
        self.scroll.scroll_to(pixels=0)
        self.results_list.clear()
        self.status.set_text(
            error or ("" if self.has_more else _("Enter a name or choose filters."))
        )
        self.retry.set_visibility(False)
        if self.has_more:
            self.search_task = asyncio.create_task(
                self.debounced_search(self.generation)
            )

    async def debounced_search(self, generation):
        await asyncio.sleep(0.6)
        await self.load_more(generation)

    async def load_more(self, generation=None):
        generation = self.generation if generation is None else generation
        if (
            not self.active
            or self.suspended
            or generation != self.generation
            or not (self.last_query or self.filters.count)
            or self.loading
            or not self.has_more
        ):
            return
        self.search_task = asyncio.current_task()
        self.loading = True
        self.retry.set_visibility(False)
        self.status.set_text(_("Searching…"))
        try:
            if self.authorize and not await self.authorize():
                self.dialog.close()
                return
            if not self.active or generation != self.generation:
                return
            if self.cursor is None:
                self.cursor = SearchCursor(
                    self.file_manager,
                    str(self.current_path),
                    self.last_query,
                    self.filters,
                    self.user_timezone,
                    self.shown,
                )
            cursor = self.cursor
            results = await cursor.page(
                min(self.PAGE_SIZE, cursor.MAX_RESULTS - self.offset)
            )
            if not self.active or generation != self.generation:
                return
            if self.authorize and not await self.authorize():
                self.dialog.close()
                return
            if generation != self.generation or not self.active:
                return
            with self.results_list:
                for item in results:
                    with ui.item(
                        on_click=lambda item_=item: self.dialog.submit(item_)
                    ).props("clickable"):
                        with ui.item_section().props("avatar"):
                            ui.icon(
                                get_file_icon(item.type, item.extension),
                                color="primary",
                            )
                        with ui.item_section().classes(
                            "min-w-0 break-all whitespace-normal"
                        ):
                            ui.html(
                                f" <b>{html.escape(item.name)}</b>",
                                sanitize=False,
                            )
                            ui.label(str(item.path)).classes("text-xs break-all")
                        if item.type == FileType.FILE:
                            with ui.item_section().props("side"):
                                button = ui.button(icon="visibility").props(
                                    "round flat"
                                )
                                button.props["aria-label"] = _("Preview file")
                                button.on(
                                    "click",
                                    lambda _, entry=item: self.preview(entry),
                                    js_handler="e=>{e.stopPropagation();emit()}",
                                )

            self.offset += len(results)
            self.shown.update(item.path for item in results)
            if self.offset >= cursor.MAX_RESULTS:
                cursor.close()
                self.has_more = False
                self.status.set_text(
                    _("Showing the first {limit} matches. Refine your search.").format(
                        limit=cursor.MAX_RESULTS
                    )
                )
                return
            if cursor.failed:
                self.show_failure()
                return
            self.has_more = len(results) == self.PAGE_SIZE
            if not self.has_more:
                cursor.close()
            self.status.set_text(
                ""
                if self.has_more
                else (
                    _("No matching results")
                    if not self.offset
                    else _("No more results")
                )
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            if self.active and generation == self.generation:
                self.show_failure()
        finally:
            if self.active and generation == self.generation:
                self.loading = False
                self.search_task = None

    def show_failure(self):
        if self.cursor:
            self.cursor.close()
            self.cursor = None
        self.status.set_text(
            _("Results are incomplete. Retry to continue.")
            if self.offset
            else _("Search failed. Retry to continue.")
        )
        self.retry.set_visibility(True)

    def preview(self, item):
        self.preview_requested = True
        self.dialog.submit(item)

    async def on_scroll(self, e: events.ScrollEventArguments):
        if e.vertical_percentage == 1 and not self.retry.visible and self.offset:
            await self.load_more()
