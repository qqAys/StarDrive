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
from app.ui.components.dialog import Dialog


class SearchDialog(Dialog):
    PAGE_SIZE = 30
    authorize = None
    initial_query = ""
    preview_requested = False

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
            await self.load_more()

    def invalidate(self):
        """Invalidate before cancellation: a backend may finish after cancellation."""
        self.generation += 1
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
        self.offset = 0
        self.has_more = True
        self.active = True
        with self.dialog, ui.card().tight().classes("w-full h-[600px]"):
            with ui.row(wrap=False).classes("w-full items-center px-4"):
                self.search_input = (
                    ui.input(
                        label=_("Search in {folder}").format(
                            folder=self.current_path.name or _("My files")
                        ),
                        value=self.initial_query,
                        on_change=self.on_input_change,
                    )
                    .classes("flex-grow")
                    .props("autofocus")
                )
                with self.search_input.add_slot("append"):
                    ui.icon("search")
                ui.button(icon="close", on_click=self.dialog.close).props(
                    "flat round"
                ).props["aria-label"] = _("Close")
            ui.label(
                _(
                    "Search names in {path} and its subfolders. List filters do not apply."
                ).format(
                    path=(
                        str(self.current_path)
                        if self.current_path.parts
                        else _("My files")
                    )
                )
            ).classes("text-sm sd-muted px-4")
            with ui.scroll_area(on_scroll=self.on_scroll).classes(
                "w-full flex-1 min-h-0"
            ):
                self.results_list = (
                    ui.list().classes("w-full").props("bordered separator")
                )
            self.status = (
                ui.label()
                .classes("px-4 pb-3 sd-muted")
                .props('role="status" aria-live="polite"')
            )
            self.retry = ui.button(_("Retry search"), on_click=self.load_more)
            self.retry.set_visibility(False)
        if self.initial_query:
            await self.on_input_change()
        self._update_reconnect_handler(install=True)
        try:
            return await self.dialog
        finally:
            self.close_search()

    async def on_input_change(self):
        query = self.search_input.value.strip()
        if not self.active or query == self.last_query:
            return
        self.invalidate()
        generation = self.generation
        self.last_query = query
        self.offset = 0
        self.has_more = True
        self.results_list.clear()
        self.status.set_text("")
        self.retry.set_visibility(False)
        if query:
            self.search_task = asyncio.create_task(self.debounced_search(generation))

    async def debounced_search(self, generation):
        await asyncio.sleep(0.6)
        await self.load_more(generation)

    async def load_more(self, generation=None):
        generation = self.generation if generation is None else generation
        if (
            not self.active
            or self.suspended
            or generation != self.generation
            or not self.last_query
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
            results = await self.file_manager.search(
                query=self.last_query,
                remote_path=str(self.current_path),
                offset=self.offset,
                limit=self.PAGE_SIZE,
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
            self.has_more = len(results) == self.PAGE_SIZE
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
                self.status.set_text(_("Search failed. Retry to continue."))
                self.retry.set_visibility(True)
        finally:
            if self.active and generation == self.generation:
                self.loading = False
                self.search_task = None

    def preview(self, item):
        self.preview_requested = True
        self.dialog.submit(item)

    async def on_scroll(self, e: events.ScrollEventArguments):
        if e.vertical_percentage == 1:
            await self.load_more()
