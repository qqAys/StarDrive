import asyncio
from pathlib import Path
from typing import Optional

from nicegui import ui, events, app
from nicegui.events import GenericEventArguments

from app.core.i18n import _
from app.models.user_model import User
from app.schemas.file_schema import DirMetadata, FileMetadata, FileType, FileSource
from app.security.guards import require_user
from app.services.file_service import (
    StorageManager,
    generate_download_url,
    set_user_last_path,
    validate_filename,
    get_user_last_path,
)
from app.services.user_service import get_user_timezone
from app.ui.components.browser_filters import (
    matches_entry,
    parse_size_range,
    parse_date_range,
    matches_updated_date,
)
from app.ui.components.button import custom_button
from app.ui.components.clipboard import copy_to_clipboard
from app.ui.components.file_controls import FileControls
from app.services.storage_config_service import storage_config
from app import globals
from app.ui.components.dialog import (
    ConfirmDialog,
    MoveDialog,
    InputDialog,
    SearchDialog,
    MetadataDialog,
    MediaDialog,
)
from app.ui.components.notify import notify
from app.ui.components.separator import breadcrumb_separator
from app.ui.components.upload_queue import UploadQueue
from app.ui.components.directory_page import directory_page, PAGE_SIZES
from app.ui.components.directory_cursor import DirectoryCursor, open_directory
from app.storage.common.io import finish_io


class FileBrowserTable:
    cursor = None
    profile = None
    controls = None
    count_label: Optional[ui.label] = None
    pending_display_metadata_path: Optional[str] = None
    busy = False
    action_pending = False
    filter_panel: ui.grid | None = None
    type_filter = "all"
    date_bounds = (None, None)
    start_date_text = ""
    end_date_text = ""
    size_bounds = (None, None)
    minimum_size_text = ""
    maximum_size_text = ""

    def __init__(
        self,
        file_manager: StorageManager,
        current_user: User,
        initial_path: str = ".",
        target_path: str = "",
        footer_container: Optional[ui.element] = None,
    ):

        self.file_manager = file_manager
        self.current_user = current_user
        self.user_timezone = get_user_timezone()

        self.browser_table: Optional[ui.table] = None
        self.action_column = {
            "sortable": False,
            "name": "action",
            "label": _("Action"),
            "style": "width: 0px",
            "align": "center",
        }

        self.is_select_mode = False
        self.filters_open = False
        self.search_input: Optional[ui.input] = None
        self.edit_button: Optional[ui.button] = None
        self.new_directory_button: Optional[ui.button] = None
        self.upload_button: Optional[ui.button] = None

        self.upload_queue = UploadQueue(file_manager)
        self.upload_queue.on("finished", self.handle_upload_finished)

        self.has_dialog_open = False
        self.profile = storage_config.current_profile

        self.footer_container = footer_container
        self._refresh_lock = asyncio.Lock()
        ui.context.client.on_delete(self.dispose_listing)
        self._breadcrumb_generation = object()

        self.browser_host = ui.element().classes("contents")
        self.loading = ui.linear_progress().props("indeterminate").classes("w-full")
        self.displayed_path = None
        self.busy = False
        self.name_filter = ""
        self.directory_rows = []

        self._current_path: Path = Path(initial_path, target_path)
        if not get_user_last_path():
            set_user_last_path(self._current_path)

        @ui.refreshable
        @require_user
        async def browser_content():
            # Only the recovery controls belong to this refreshable. Keep the table mounted.
            if not self.owner_matches():
                return
            path = self.current_path
            token = self._breadcrumb_generation
            changed = path != self.displayed_path
            self.loading.set_visibility(True)
            self.busy = True
            if self.browser_table:
                self.browser_table.props("loading inert")
            try:
                if (
                    self.displayed_path is None
                    and path.parts
                    and not await finish_io(self.file_manager.exists, str(path))
                ):
                    if token is not self._breadcrumb_generation:
                        return
                    notify.error(
                        _("Path does not exist. Navigating to home directory.")
                    )
                    self.current_path = path = Path(initial_path)
                self.close_cursor()
                rows = await finish_io(open_directory, self.file_manager, path)
            except Exception:
                if token is not self._breadcrumb_generation:
                    return
                self.directory_rows = []
                self.browser_host.clear()
                self.browser_table = None
                self.footer_container.clear()
                ui.label(_("Failed to load directory.")).props("role=alert")
                with ui.row():
                    ui.button(_("Retry"), icon="refresh", on_click=self.refresh).props(
                        "flat no-caps"
                    )
                    custom_button(
                        text=_("Home"),
                        on_click=lambda: self.goto_func(Path(initial_path)),
                        tooltip=_("Navigate to home directory"),
                    )
                return
            finally:
                self.busy = False
                self.loading.set_visibility(False)
                if self.browser_table:
                    self.browser_table.props(remove="loading inert")
            if (
                token is not self._breadcrumb_generation
                or self.browser_host.is_deleted
                or not self.owner_matches()
            ):
                if isinstance(rows, DirectoryCursor):
                    rows.close()
                return
            if isinstance(rows, DirectoryCursor):
                self.cursor = rows
                self.directory_rows = []
            else:
                self.directory_rows = rows
            self.displayed_path = path
            if self.browser_table is None:
                with self.browser_host:
                    mount()
            else:
                if changed or len(path.parts) > 3:
                    self.path_bar.clear()
                    with self.path_bar:
                        self.render_path(Path(initial_path))
                if changed:
                    ui.run_javascript("window.scrollTo(0,0)")
                    if self.is_select_mode:
                        self.is_select_mode = False
                        self.update_selection_mode()
                    # reset_filters already sorts, paginates and publishes this snapshot.
                    await self.reset_filters(navigating=True)
                    return
            self.browser_table.selected = []
            requested = dict(self.browser_table.pagination)
            if changed:
                requested.update(page=1, sortBy=None, descending=False)
            await self.load_page(requested)

        def mount():
            columns = [
                {
                    "name": "name",
                    "label": _("Name"),
                    "field": "name",
                    "align": "left",
                    "required": True,
                },
                {
                    "name": "type",
                    "label": _("Type"),
                    "field": "type",
                    "classes": "hidden",
                    "headerClasses": "hidden",
                },
                {
                    "name": "extension",
                    "label": _("Extension"),
                    "field": "extension",
                    "classes": "sd-extension",
                    "headerClasses": "sd-extension",
                    "align": "left",
                    "style": "width: 0px",
                },
                {
                    "name": "size",
                    "classes": "sd-size",
                    "headerClasses": "sd-size",
                    "label": _("Size"),
                    "field": "size",
                    "required": True,
                    "align": "right",
                    "style": "width: 0px",
                },
                {
                    "name": "created_at",
                    "label": _("Created At"),
                    "classes": "hidden",
                    "headerClasses": "hidden",
                    "field": "created_at",
                    "style": "width: 0px",
                },
                {
                    "name": "updated_at",
                    "classes": "sd-updated_at",
                    "headerClasses": "sd-updated_at",
                    "label": _("Updated At"),
                    "field": "updated_at",
                    "style": "width: 0px",
                },
                self.action_column,
            ]

            if self.is_select_mode:
                columns.remove(self.action_column)

            self.browser_table = (
                ui.table(
                    columns=columns,
                    rows=[],
                    row_key="raw_name",
                    pagination=0,
                    column_defaults={
                        "sortable": True,
                        "align": "center",
                    },
                )
                .classes("sd-files w-full")
                .props("flat")
            )

            self.browser_table.props["rows-per-page-options"] = list(PAGE_SIZES)
            self.browser_table.on(
                "request",
                self.request_page,
                js_handler="event => emit(event.pagination)",
            )
            self.browser_table.on_select(self.validate_selection)

            no_matches = _(
                "No items match the filters. Reset filters to show all items."
            )
            empty = _("No files found.")
            with self.browser_table.add_slot("no-data"):
                with ui.column().classes("sd-empty w-full items-center"):
                    ui.icon("folder_open", size="42px")
                    ui.label().bind_text_from(
                        self,
                        "directory_rows",
                        lambda value: no_matches if value else empty,
                    ).classes("font-bold")

                    ui.button(_("Reset filters"), on_click=self.reset_filters).props(
                        "flat no-caps"
                    ).bind_visibility_from(self, "directory_rows", bool)

            self.browser_table.props["rows-per-page-label"] = _("Rows per page")
            with self.browser_table.add_slot("top"):
                self.render_toolbar(Path(initial_path))

            self.browser_table.add_slot(
                "body-cell-action",
                f"""
                <q-td :props="props">
                    <q-btn v-if="props.row.type === 'file'" icon="visibility" aria-label="{_("Preview file")}" @click.stop="$parent.$emit('preview', {{path: props.row.path}})" @dblclick.stop @keydown.stop @keyup.stop class="text-primary" flat dense><q-tooltip>{_("Preview file")}</q-tooltip></q-btn>
                    <q-btn class="sd-more" icon="more_horiz" aria-label="{_("More actions")}" aria-haspopup="true" @dblclick.stop flat dense><q-tooltip>{_("More actions")}</q-tooltip></q-btn>
                </q-td>
            """,
            )

            self.browser_table.add_slot(
                "body-cell-name",
                """
                <q-td :props="props" class="sd-name">
                  <div class="sd-entry" :data-path="props.row.path" :data-name="props.row.raw_name" :data-type="props.row.type">
                    <q-icon :name="props.row.icon" :color="props.row.icon_color" size="24px" />
                    <div class="sd-entry-text">
                      <button v-if="props.row.type === 'dir' && props.cols.some(c => c.name === 'action')"
                              type="button" @click.stop="$parent.$emit('folder', {name: props.row.raw_name})"
                              @dblclick.stop @keydown.stop @keyup.stop><b>{{ props.row.raw_name }}</b></button>
                      <b v-else :title="props.row.raw_name" dir="auto">{{ props.row.raw_name }}</b>
                      <small><span v-if="props.row.type === 'file'">{{ props.row.size }} · </span>{{ props.row.updated_at }}</small>
                    </div>
                  </div>
                </q-td>
                """,
            )

            self.controls = FileControls(self.browser_table, self.handle_command)
            self.browser_table.on("row-dblclick", self.handle_row_double_click)

            self.browser_table.on("folder", self.handle_folder_click)
            self.browser_table.on("preview", self.handle_preview_button_click)

            with self.footer_container:
                with ui.row().classes("items-center gap-2"):
                    for key, label in (
                        ("↑ ↓", _("Move Selection")),
                        ("Space", _("Quick Look")),
                        ("F2", _("Rename")),
                        ("/", _("Search")),
                    ):
                        ui.element("kbd").add_slot("default", key)
                        ui.label(label)

        self.refresh_func = browser_content

    def validate_selection(self, _event=None):
        # Quasar selection events include rows supplied by the browser.
        # Resolve to server rows before exposing them to any action.
        table = self.browser_table
        paths = dict.fromkeys(
            r["path"]
            for r in table.selected
            if isinstance(r, dict) and isinstance(r.get("path"), str)
        )
        visible = {r["path"]: r for r in table.rows}
        table.selected = [visible[path] for path in paths if path in visible]

    def close_cursor(self):
        if self.cursor:
            self.cursor.close()
            self.cursor = None

    async def dispose_listing(self):
        self._breadcrumb_generation = object()
        async with self._refresh_lock:
            self.close_cursor()

    async def request_page(self, event):
        if (
            event.sender is not self.browser_table
            or self.busy
            or not isinstance(event.args, dict)
        ):
            return
        self.browser_table.selected = []
        async with self._refresh_lock:
            if event.sender is self.browser_table and self.owner_matches():
                await self.load_page(event.args)

    async def load_page(self, requested):
        table = self.browser_table
        if not self.cursor:
            table.props.pop(":pagination-label", None)
            self.show_page(requested)
            return
        token = self._breadcrumb_generation
        self.busy = True
        table.props("loading inert")
        table.selected = []
        filters = (
            self.name_filter,
            self.type_filter,
            self.size_bounds,
            self.date_bounds,
        )
        try:
            result = await finish_io(
                self.cursor.page,
                requested,
                filters,
                self.user_timezone,
                self.pending_display_metadata_path,
                lambda: token is not self._breadcrumb_generation,
            )
            if (
                not result
                or token is not self._breadcrumb_generation
                or not self.owner_matches()
            ):
                return
            table.rows, table.pagination = result
            self.directory_rows = table.rows
            if self.cursor.complete:
                table.props.pop(":pagination-label", None)
                self.count_label.text = (
                    f"{table.pagination['rowsNumber']} / {self.cursor.count}"
                )
            else:
                table.props[":pagination-label"] = "(a,b) => a + '–' + b"
                self.count_label.text = _("Storage order · sort or filter to scan all")
            self.publish_page()
        except Exception:
            self.close_cursor()
            table.rows = []
            self.directory_rows = []
            self.count_label.text = _(
                "Listing changed or unavailable. Refresh to retry."
            )
            table.update()
        finally:
            self.busy = False
            table.props(remove="loading inert")

    def show_page(self, requested):
        table = self.browser_table
        matches = self.filtered_rows()
        if self.count_label is not None:
            self.count_label.text = f"{len(matches)} / {len(self.directory_rows)}"
        table.rows, table.pagination = directory_page(
            matches,
            requested,
            self.user_timezone,
            locate=self.pending_display_metadata_path,
        )
        self.publish_page()

    def publish_page(self):
        table = self.browser_table
        self.validate_selection()
        table.selected = [r for r in table.rows if r in table.selected]
        if self.controls:
            self.controls.props["revision"] += 1
            if self.pending_display_metadata_path:
                self.controls.run_method(
                    "focusPath", self.pending_display_metadata_path
                )
        table.update()

    def render_path(self, initial_path: Path):
        if not self.current_path.parts:
            ui.label(_("My files")).classes("sd-title")
            return
        custom_button(
            icon="arrow_upward",
            on_click=self.back_func,
            tooltip=_("Back to parent directory"),
        ).props["aria-label"] = _("Back to parent directory")
        custom_button(
            text=_("Home"),
            on_click=lambda: self.goto_func(Path(initial_path)),
            tooltip=_("Navigate to home directory"),
        )
        breadcrumb_separator()

        # Breadcrumb navigation - build cumulative path
        MAX_DISPLAY_PARTS = 3
        path_parts = [p for p in self.current_path.parts if p]
        cumulative_path = Path()

        for index, p in enumerate(path_parts):

            cumulative_path /= p

            target_path = cumulative_path

            is_first = index == 0
            is_second_last = index == len(path_parts) - 2
            is_last = index == len(path_parts) - 1

            should_display_button = (
                len(path_parts) <= MAX_DISPLAY_PARTS
                or is_first
                or is_second_last
                or is_last
            )

            if should_display_button:
                # Navigation button itself
                if not is_last:
                    custom_button(
                        text=p,
                        on_click=lambda path_to_go=target_path: self.goto_func(
                            path_to_go
                        ),
                    )
                    breadcrumb_separator()
                else:
                    custom_button(
                        text=p,
                        on_click=self.copy_path_clipboard,
                        tooltip=str(self.current_path),
                    )

            elif index == 1 and len(path_parts) > MAX_DISPLAY_PARTS:
                self.render_ancestor_menu()
                breadcrumb_separator()

    def render_toolbar(self, initial_path: Path):
        table = self.browser_table
        with ui.column().classes("sd-toolbar w-full"):
            with ui.row().classes("sd-toolbar-line"):
                with ui.row().classes("sd-path") as self.path_bar:
                    self.render_path(initial_path)
                with ui.row().classes("sd-actions"):
                    self.new_directory_button = ui.button(
                        _("New Directory"),
                        icon="create_new_folder",
                        on_click=self.handle_new_directory_button_click,
                    ).props("outline no-caps")
                    self.upload_button = ui.button(
                        _("Upload"),
                        icon="cloud_upload",
                        on_click=self.handle_upload_button_click,
                    ).props("unelevated no-caps")
                    with (
                        ui.row()
                        .classes("sd-batch")
                        .bind_visibility_from(self, "is_select_mode")
                    ):
                        selected = _("Selected: {count}")
                        ui.label().bind_text_from(
                            table,
                            "selected",
                            lambda rows: selected.format(count=len(rows)),
                        ).props('role="status"')
                        ui.button(_("Select page"), on_click=self.select_page).props(
                            "flat no-caps"
                        )
                        ui.button(
                            _("Clear selection"), on_click=self.clear_selection
                        ).props("flat no-caps")
                        for text, icon, callback, color in [
                            (
                                _("Download"),
                                "cloud_download",
                                self.handle_download_button_click,
                                "primary",
                            ),
                            (
                                _("Move"),
                                "drive_file_move",
                                self.handle_move_button_click,
                                "primary",
                            ),
                            (
                                _("Delete"),
                                "delete_outline",
                                self.handle_delete_button_click,
                                "negative",
                            ),
                        ]:
                            ui.button(
                                text, icon=icon, on_click=callback, color=color
                            ).props("flat no-caps").bind_enabled_from(
                                table, "selected", bool
                            )
            with ui.row().classes("sd-toolbar-line"):
                self.search_input = (
                    ui.input(
                        _("This folder"),
                        value=self.name_filter,
                        on_change=self.handle_name_filter_change,
                    )
                    .props("outlined clearable dense debounce=180")
                    .classes("sd-name-filter")
                )
                with self.search_input.add_slot("prepend"):
                    ui.icon("search")
                with self.search_input.add_slot("append"):
                    with ui.button(icon="expand_more").props(
                        "flat dense round"
                    ) as scope:
                        scope.props["aria-label"] = _("Search scope")
                        scope.tooltip(_("Search scope"))
                        with ui.menu():
                            ui.menu_item(
                                _("This folder"),
                                on_click=lambda: self.search_input.run_method("focus"),
                            )
                            ui.menu_item(
                                _("Include subfolders"),
                                on_click=self.handle_search_button_click,
                            )
                            ui.menu_item(_("All my files"), on_click=self.search_all)

                self.filter_button = ui.button(
                    _("Filters"), icon="tune", on_click=self.toggle_filters
                ).props("flat no-caps")
                match_label = _("Matching items")
                self.count_label = ui.label().classes("sd-count").props('role="status"')
                self.count_label.props["aria-label"] = match_label
                self.count_label.tooltip(match_label)
                with ui.row().classes("sd-tools"):
                    refresh = ui.button(icon="refresh", on_click=self.refresh).props(
                        "flat round"
                    )
                    refresh.props["aria-label"] = _("Refresh")
                    refresh.tooltip(_("Refresh"))
                    self.edit_button = ui.button(
                        on_click=self.handle_edit_button_click
                    ).props("flat no-caps")
            with ui.grid().classes("sd-filters w-full") as self.filter_panel:
                self.type_filter_input = ui.select(
                    {
                        "all": _("All items"),
                        "file": _("Files only"),
                        "dir": _("Folders only"),
                    },
                    value=self.type_filter,
                    label=_("Entry type"),
                    on_change=self.handle_type_filter_change,
                ).props("outlined dense")
                self.minimum_size_input = ui.input(
                    _("Minimum size (MiB)"),
                    value=self.minimum_size_text,
                    on_change=self.handle_size_filter_change,
                ).props("outlined clearable dense inputmode=decimal")
                self.maximum_size_input = ui.input(
                    _("Maximum size (MiB)"),
                    value=self.maximum_size_text,
                    on_change=self.handle_size_filter_change,
                ).props("outlined clearable dense inputmode=decimal")
                self.start_date_input = ui.input(
                    _("Updated on or after (YYYY-MM-DD)"),
                    value=self.start_date_text,
                    on_change=self.handle_date_filter_change,
                ).props("outlined clearable dense")
                self.end_date_input = ui.input(
                    _("Updated on or before (YYYY-MM-DD)"),
                    value=self.end_date_text,
                    on_change=self.handle_date_filter_change,
                ).props("outlined clearable dense")
                ui.button(
                    _("Reset filters"), icon="restart_alt", on_click=self.reset_filters
                ).props("flat no-caps")
                self.validate_size_inputs()
                self.validate_date_inputs()
            self.update_filter_panel()
            self.update_selection_mode()

    def toggle_filters(self):
        self.filters_open = not self.filters_open
        self.update_filter_panel()

    def update_filter_panel(self):
        active = sum(
            (
                self.type_filter != "all",
                self.size_bounds != (None, None),
                self.date_bounds != (None, None),
            )
        )
        self.filter_panel.set_visibility(self.filters_open)
        self.filter_button.props["aria-expanded"] = (
            "true" if self.filters_open else "false"
        )
        self.filter_button.set_text(_("Filters") + (f" ({active})" if active else ""))

    @require_user
    async def handle_folder_click(self, e: GenericEventArguments):
        if (
            self.is_select_mode
            or self.busy
            or not self.owner_matches()
            or not self.browser_table
            or e.sender is not self.browser_table
            or app.storage.user.get("user_id") != self.file_manager.user_id
        ):
            return
        name = e.args.get("name") if isinstance(e.args, dict) else None
        row = self._row_by_name(name)
        if row and row["type"] == "dir":
            await self.goto_func(Path(row["path"]))

    @property
    def current_path(self) -> Path:
        return self._current_path

    @current_path.setter
    def current_path(self, new_path: Path):
        old_path = self._current_path

        if old_path != new_path:
            self._current_path = new_path
            self.filters_open = False
            self.name_filter = ""
            self.type_filter = "all"
            self.date_bounds = (None, None)
            self.start_date_text = ""
            self.end_date_text = ""
            self.size_bounds = (None, None)
            self.minimum_size_text = ""
            self.maximum_size_text = ""
            set_user_last_path(new_path)

    def filtered_rows(self) -> list[dict]:
        return [
            row
            for row in self.directory_rows
            if matches_entry(
                row["raw_name"],
                row["type"],
                self.name_filter,
                self.type_filter,
                row.get("metadata_size"),
                *self.size_bounds,
            )
            and matches_updated_date(
                row.get("metadata_updated_at"),
                self.date_bounds,
                getattr(self, "user_timezone", None),
            )
        ]

    async def handle_name_filter_change(self, e):
        self.name_filter = e.value or ""
        await self.filter_page()

    async def filter_page(self):
        if not self.cursor:
            self.apply_filters()
            return
        token = self._breadcrumb_generation
        async with self._refresh_lock:
            if (
                token is self._breadcrumb_generation
                and self.browser_table
                and self.owner_matches()
            ):
                self.update_filter_panel()
                await self.load_page({**self.browser_table.pagination, "page": 1})

    def apply_filters(self):
        if self.filter_panel is not None:
            self.update_filter_panel()
        self.show_page({**self.browser_table.pagination, "page": 1})

    async def handle_type_filter_change(self, e):
        self.type_filter = e.value if e.value in ("all", "file", "dir") else "all"
        self.browser_table.selected = []
        await self.filter_page()

    async def handle_size_filter_change(self, e):
        minimum = self.minimum_size_input.value
        maximum = self.maximum_size_input.value
        self.minimum_size_text = minimum or ""
        self.maximum_size_text = maximum or ""
        bounds = self.validate_size_inputs()
        if bounds is None:
            return
        self.size_bounds = bounds
        self.browser_table.selected = []
        await self.filter_page()

    def validate_size_inputs(self):
        """Restore feedback without changing the last valid filter or selection."""
        error = None
        bounds = None
        try:
            bounds = parse_size_range(
                self.minimum_size_input.value, self.maximum_size_input.value
            )
        except ValueError as exc:
            error = (
                _("Minimum size must not exceed maximum size.")
                if str(exc) == "reversed_range"
                else _("Enter a finite, non-negative size in MiB.")
            )
        for control in (self.minimum_size_input, self.maximum_size_input):
            control.error = error
        return bounds

    async def handle_date_filter_change(self, e):
        self.start_date_text = self.start_date_input.value or ""
        self.end_date_text = self.end_date_input.value or ""
        bounds = self.validate_date_inputs()
        if bounds is None:
            return
        self.date_bounds = bounds
        self.browser_table.selected = []
        await self.filter_page()

    def validate_date_inputs(self):
        error = None
        bounds = None
        try:
            bounds = parse_date_range(
                self.start_date_input.value, self.end_date_input.value
            )
        except ValueError as exc:
            error = (
                _("Start date must not exceed end date.")
                if str(exc) == "reversed_range"
                else _("Enter a valid date in YYYY-MM-DD format.")
            )
        for control in (self.start_date_input, self.end_date_input):
            control.error = error
        return bounds

    async def reset_filters(self, *, navigating=False):
        self.name_filter = ""
        self.type_filter = "all"
        self.browser_table.selected = []
        self.date_bounds = (None, None)
        self.start_date_text = ""
        self.end_date_text = ""
        for control in (
            getattr(self, "start_date_input", None),
            getattr(self, "end_date_input", None),
        ):
            if control is not None:
                control.set_value("")
                control.error = None
        self.search_input.set_value("")
        self.type_filter_input.set_value("all")
        self.size_bounds = (None, None)
        self.minimum_size_text = ""
        self.maximum_size_text = ""
        for control in (
            getattr(self, "minimum_size_input", None),
            getattr(self, "maximum_size_input", None),
        ):
            if control is not None:
                control.set_value("")
                control.error = None
        if navigating:
            self.update_filter_panel()
            request = {**self.browser_table.pagination, "page": 1}
            if self.cursor:
                request.update(sortBy=None, descending=False)
            await self.load_page(request)
        else:
            await self.filter_page()

    def hidden_ancestor_paths(self) -> list[Path]:
        """Return cumulative hidden paths, preserving repeated directory names."""
        parts = self.current_path.parts
        return [Path(*parts[:end]) for end in range(2, len(parts) - 1)]

    def render_ancestor_menu(self):
        generation = self._breadcrumb_generation
        with custom_button(
            text="...", tooltip=_("Navigate to ancestor directory")
        ).props('aria-label="' + _("Navigate to ancestor directory") + '"'):
            with ui.menu() as menu:
                for path in self.hidden_ancestor_paths():
                    ui.menu_item(
                        str(path),
                        on_click=lambda target=path: self.navigate_hidden_ancestor(
                            target, generation, menu
                        ),
                    )

    async def navigate_hidden_ancestor(self, path: Path, generation, menu):
        if generation is not self._breadcrumb_generation:
            return
        if path not in self.hidden_ancestor_paths():
            return
        # Close before navigation, including when loading the destination fails.
        menu.close()
        self._breadcrumb_generation = object()
        await self.goto_func(path)

    async def refresh(self):
        self._breadcrumb_generation = object()
        async with self._refresh_lock:
            if not self.refresh_func.targets:
                await self.refresh_func()
                return
            await self.refresh_func.refresh()

    async def back_func(self):
        if self.current_path.parent == self.current_path:
            notify.warning(_("Already at the root directory. Cannot go back further."))
            return

        await self.goto_func(self.current_path.parent)

    async def goto_func(self, path: Path):
        self.current_path = Path(path)
        await self.refresh()
        return

    @require_user
    async def copy_path_clipboard(self):
        await copy_to_clipboard(
            str(self.current_path), message=_("Path copied to clipboard.")
        )

    def owner_matches(self):
        return (
            app.storage.user.get("user_id") == self.file_manager.user_id
            and self.profile is storage_config.current_profile
        )

    async def authorize(self):
        user = await globals.get_user_manager().current_user()
        if (
            user
            and user.is_active
            and user.id == self.file_manager.user_id
            and self.owner_matches()
        ):
            return True
        notify.error(_("Account or storage changed. Reload this page."))
        return False

    def select_page(self):
        if not self.is_select_mode:
            self.handle_edit_button_click()
        self.browser_table.selected = list(self.browser_table.rows)

    def clear_selection(self):
        self.browser_table.selected = []

    def select_paths(self, action, row, paths):
        if not self.is_select_mode:
            self.handle_edit_button_click()
        selected = dict.fromkeys(item["path"] for item in self.browser_table.selected)
        if isinstance(paths, list):
            selected.update(dict.fromkeys(p for p in paths if isinstance(p, str)))
        if action == "toggle":
            if row["path"] in selected:
                del selected[row["path"]]
            else:
                selected[row["path"]] = None
        visible = {item["path"]: item for item in self.browser_table.rows}
        self.browser_table.selected = [
            visible[path] for path in selected if path in visible
        ]

    @require_user
    async def handle_command(self, event):
        if (
            self.busy
            or self.action_pending
            or event.sender is not self.controls
            or not self.browser_table
            or not isinstance(event.args, dict)
            or not self.owner_matches()
        ):
            return
        action = event.args.get("action")
        if action == "all":
            return self.select_page()
        if action == "done" and self.is_select_mode:
            return self.handle_edit_button_click()
        if action == "back" and not self.is_select_mode:
            return await self.back_func()
        row = next(
            (r for r in self.browser_table.rows if r["path"] == event.args.get("path")),
            None,
        )
        if not row:
            return
        if action in ("toggle", "range"):
            return self.select_paths(action, row, event.args.get("paths"))
        if self.is_select_mode:
            return
        await self.run_action(row, action)

    async def run_action(self, row, action):
        path = row["path"]
        if action == "open" and row["type"] == "dir":
            return await self.goto_func(Path(path))
        if action in ("preview", "open"):
            return await self._open_preview_by_path(path)
        if action == "copy":
            return await copy_to_clipboard(path, message=_("Path copied to clipboard."))
        if action not in ("info", "share", "rename", "move", "delete", "download"):
            return
        if self.action_pending:
            return
        self.action_pending = True
        try:
            await self._open_metadata_by_path(path, action)
        finally:
            self.action_pending = False

    @require_user
    async def handle_row_double_click(self, e):
        if self.is_select_mode or self.busy or not self.owner_matches():
            return
        row = e.args[1]
        if row in self.browser_table.rows:
            await self.run_action(row, "open")

    @require_user
    async def handle_new_directory_button_click(self):
        new_directory_name = await InputDialog(
            _("New Directory"),
            message=_(
                "Please enter the name of the new directory.\n\n"
                "You can use `/` to create subfolders, e.g., `parent/child`."
            ),
            input_label=_("Directory Name"),
        ).open()

        if new_directory_name and await self.authorize():
            check, error_message = validate_filename(
                new_directory_name, allow_subdirs=True
            )
            if not check:
                notify.error(error_message)
                return

            new_directory = self.current_path / new_directory_name
            if await finish_io(self.file_manager.exists, new_directory):
                notify.warning(
                    _(
                        "A directory with the same name already exists. Please choose another name."
                    )
                )
            else:
                try:
                    await finish_io(self.file_manager.create_directory, new_directory)
                except Exception as e:
                    notify.error(
                        _("Failed to create new directory: {error}").format(
                            error=str(e)
                        )
                    )
                    return
                notify.success(
                    _("New directory created successfully: {path}").format(
                        path=new_directory
                    )
                )

        await self.refresh()

    @require_user
    async def handle_upload_button_click(self):
        if self.owner_matches():
            self.upload_queue.open(self.current_path)

    @require_user
    async def handle_upload_finished(self):
        if (
            self.owner_matches()
            and self.upload_queue.destination
            and self.current_path == self.upload_queue.destination.directory
        ):
            await self.refresh()

    def handle_edit_button_click(self):
        self.is_select_mode = not self.is_select_mode

        self.browser_table.selected = []
        if self.is_select_mode:
            self.browser_table.columns.remove(self.action_column)
        else:
            self.browser_table.columns.append(self.action_column)
        self.update_selection_mode()

    def update_selection_mode(self):
        if self.controls:
            self.controls.props["batch"] = self.is_select_mode
        columns = self.browser_table.columns
        if not self.is_select_mode and self.action_column not in columns:
            columns.append(self.action_column)
        self.browser_table.set_selection("multiple" if self.is_select_mode else None)
        self.new_directory_button.set_visibility(not self.is_select_mode)
        self.upload_button.set_visibility(not self.is_select_mode)
        self.edit_button.set_text(
            _("Done") if self.is_select_mode else _("Batch select")
        )
        self.edit_button.props["icon"] = "done" if self.is_select_mode else "checklist"
        self.edit_button.props["aria-pressed"] = (
            "true" if self.is_select_mode else "false"
        )

    async def confirm_batch(self, items):
        if self.busy or not await self.authorize():
            return False
        table = self.browser_table

        def unchanged():
            for item in items:
                current = self.file_manager.get_file_metadata(item["path"])
                if (
                    current.type != item["type"]
                    or current.size != item.get("metadata_size", current.size)
                    or current.custom_updated_at
                    != item.get("metadata_updated_at", current.custom_updated_at)
                ):
                    return False
            return True

        try:
            valid = await finish_io(unchanged)
        except Exception:
            valid = False
        if (
            not valid
            or self.busy
            or table is not self.browser_table
            or items != table.selected
            or not await self.authorize()
        ):
            notify.warning(_("Selection changed. Refresh and select again."))
            return False
        return True

    @require_user
    async def handle_download_button_click(self):
        self.validate_selection()
        items = list(self.browser_table.selected)
        if not items:
            notify.warning(_("Please select at least one file"))
            return

        confirm = await ConfirmDialog(
            _("Download Files"),
            _(
                "You selected multiple items or a folder. "
                "They will be compressed into a **single tar.gz file** for download. "
                "Do you want to continue?"
            ),
        ).open()

        if confirm and await self.confirm_batch(items):
            download_url = await generate_download_url(
                current_user=self.current_user,
                target_path=[s["path"] for s in items],
                name=[s["raw_name"] for s in items],
                type_=FileType.MIXED,
                source=FileSource.DOWNLOAD,
            )
            if not download_url:
                return
            ui.navigate.to(download_url)
        return

    @require_user
    async def handle_move_button_click(self):
        self.validate_selection()
        items = list(self.browser_table.selected)
        if not items:
            notify.warning(_("Please select at least one file"))
            return

        confirm = await MoveDialog(
            self.file_manager,
            [f["raw_name"] for f in items],
            self.current_path,
        ).open()
        if confirm and await self.confirm_batch(items):
            # Checks if the target move directory is the same as the current directory.
            if confirm == self.current_path:
                notify.error(
                    _(
                        "Cannot move items to the same folder. Please select a different destination."
                    )
                )
                return

            result = []
            for item in items:
                try:
                    await finish_io(
                        self.file_manager.move_file,
                        item["path"],
                        confirm / item["raw_name"],
                    )
                    result.append({"action": "delete", "raw": item, "result": True})
                except Exception as e:
                    notify.error(str(e))
            if len(result) == len(items):
                notify.success(_("Moved {count} items").format(count=len(result)))
            else:
                notify.warning(
                    _(
                        "Operation may be partially complete. Check remaining source items and destination copies before retrying."
                    )
                )
        else:
            return

        await self.refresh()

    @require_user
    async def handle_delete_button_click(self):
        self.validate_selection()
        items = list(self.browser_table.selected)
        if not items:
            notify.warning(_("Please select at least one file"))
            return

        confirm = await ConfirmDialog(
            title=_("Delete {count} items").format(count=len(items)),
            message=[item["raw_name"] for item in items],
            warning=True,
        ).open()

        if confirm and await self.confirm_batch(items):
            result = []
            try:
                for item in items:
                    if item["type"] == "dir":
                        await finish_io(
                            self.file_manager.delete_directory, item["path"]
                        )
                    else:
                        await finish_io(self.file_manager.delete_file, item["path"])
                    result.append({"action": "delete", "raw": item, "result": True})
                notify.success(_("Deleted {count} items").format(count=len(result)))
            except Exception as e:
                notify.error(str(e))
                notify.warning(
                    _(
                        "Operation may be partially complete. Check remaining source items and destination copies before retrying."
                    )
                )
        else:
            return

        await self.refresh()

    async def search_all(self):
        await self.handle_search_button_click(root=True)

    @require_user
    async def handle_search_button_click(self, *, root=False):
        if not await self.authorize():
            return
        search_dialog = SearchDialog(
            self.file_manager, Path(".") if root else self.current_path
        )
        search_dialog.initial_query = self.search_input.value or ""
        search_dialog.authorize = self.authorize
        try:
            select_result = await search_dialog.open()
        finally:
            search_dialog.dispose()

        if not select_result or not await self.authorize():
            return
        else:
            select_path = Path(select_result.path)

        if search_dialog.preview_requested:
            await self.show_preview([str(select_path)], 0)
            return
        previous = self.current_path
        if select_result.is_dir:
            self.current_path = select_path
        else:
            self.current_path = select_path.parent
            self.pending_display_metadata_path = str(select_path)

        if self.current_path == previous:
            await self.reset_filters()
        await self.refresh()
        if not select_result.is_dir:
            self.pending_display_metadata_path = None
            if self.current_path == select_path.parent and self.browser_table:
                await self._open_metadata_by_path(str(select_path))

    async def _open_metadata_by_path(self, path, action="info"):
        if not await self.authorize():
            return
        try:
            metadata = await finish_io(self.file_manager.get_file_metadata, path)
        except Exception:
            notify.error(_("Failed to get file metadata"))
            return
        if (
            not isinstance(metadata, (DirMetadata, FileMetadata))
            or not await self.authorize()
        ):
            return
        details = MetadataDialog(
            self.current_user,
            self.file_manager,
            metadata,
            Path(path).parent,
            self.refresh,
            self.authorize,
        )
        await details.dispatch(action)

    async def handle_preview_button_click(self, e: events.GenericEventArguments):
        if self.is_select_mode:
            return
        path = e.args.get("path") if isinstance(e.args, dict) else None
        await self._open_preview_by_path(path)

    @require_user
    async def _open_preview_by_path(self, path):
        if (
            self.busy
            or self.has_dialog_open
            or self.profile is not storage_config.current_profile
            or app.storage.user.get("user_id") != self.file_manager.user_id
            or not isinstance(path, str)
            or not path
        ):
            return
        row = next(
            (
                row
                for row in self.browser_table.rows
                if row.get("path") == path and row.get("type") == "file"
            ),
            None,
        )
        if row is None:
            return

        self.has_dialog_open = True
        try:
            paths = [r["path"] for r in self.browser_table.rows if r["type"] == "file"]
            await self.show_preview(paths, paths.index(path))
        except Exception as e:
            notify.error(_("Failed to open preview: {error}").format(error=str(e)))
        finally:
            self.has_dialog_open = False

    async def show_preview(self, paths, index):
        while 0 <= index < len(paths):
            path = paths[index]
            preview = MediaDialog(self.file_manager, Path(path))
            preview.position = (index, len(paths))
            preview.authorize = self.authorize
            try:
                result = await preview.open()
            finally:
                preview.dispose()
            if result not in ("previous", "next", "retry", "download", "share"):
                return
            if not await self.authorize():
                return
            if result in ("download", "share"):
                return await self._open_metadata_by_path(path, result)
            if result == "previous":
                index = max(0, index - 1)
            elif result == "next":
                index = min(len(paths) - 1, index + 1)

    def _row_by_name(self, name: str) -> dict | None:
        for row in self.browser_table.rows:
            if row["raw_name"] == name:
                return row
        return None
