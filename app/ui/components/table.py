import asyncio
import time
from functools import wraps
from pathlib import Path
from typing import Optional, Literal

from nicegui import ui, events, app
from nicegui.events import GenericEventArguments
from starlette.formparsers import MultiPartParser

from app.config import settings
from app.core.i18n import _
from app.models.user_model import User
from app.schemas.file_schema import DirMetadata, FileMetadata, FileType, FileSource
from app.security.guards import require_user
from app.services.file_service import (
    StorageManager,
    can_user_store_bytes,
    get_file_icon,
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
from app.ui.theme import theme
from app.utils.platform import normalize_key
from app.utils.size import bytes_to_human_readable
from app.utils.time import timestamp_to_human_readable

size_sort_js = """(a, b, rowA, rowB) => {
    const isDirA = rowA.type === 'dir';
    const isDirB = rowB.type === 'dir';

    // Directories first
    if (isDirA && !isDirB) return -1;
    if (!isDirA && isDirB) return 1;

    // Sort by raw_size
    return rowA.raw_size - rowB.raw_size;
}"""

MultiPartParser.spool_max_size = settings.MULTIPARTPARSER_SPOOL_MAX_SIZE


FILE_ICON_COLORS = {
    "folder": "amber-8",
    "picture_as_pdf": "red-6",
    "image": "teal-6",
    "table_chart": "green-7",
    "folder_zip": "orange-7",
    "audiotrack": "purple-5",
    "movie": "pink-5",
}


def key_event_debounce(wait_time: float):
    def decorator(func):
        last_called = 0

        @wraps(func)
        async def wrapper(*args, **kwargs):
            nonlocal last_called
            now = time.time()
            if now - last_called >= wait_time:
                last_called = now
                return await func(*args, **kwargs)
            return None

        return wrapper

    return decorator


class FileBrowserTable:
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
        upload_component: ui.upload = None,
        upload_dialog: ui.dialog = None,
        upload_dialog_close_button: ui.button = None,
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
        self.pending_display_metadata_path: Optional[str] = None
        self.filters_open = False
        self.search_input: Optional[ui.input] = None
        self.edit_button: Optional[ui.button] = None
        self.new_directory_button: Optional[ui.button] = None
        self.upload_button: Optional[ui.button] = None

        self.upload_component = upload_component
        self.upload_component.on_multi_upload(self.handle_upload)
        self.upload_dialog = upload_dialog
        self.upload_dialog_close_button = upload_dialog_close_button
        self.upload_dialog_close_button.on_click(self.handle_upload_button_click)
        self.on_upload = False

        self.has_dialog_open = False
        self.keyboard_event_registered = False

        self.footer_container = footer_container
        self._refresh_lock = asyncio.Lock()
        self._breadcrumb_generation = object()

        self.file_list = []
        self.name_filter = ""
        self.directory_rows = []

        self._current_path: Path = Path(initial_path, target_path)
        if not get_user_last_path():
            set_user_last_path(self._current_path)

        if not self.file_manager.exists(str(self.current_path)):
            notify.error(_("Path does not exist. Navigating to home directory."))
            self._current_path: Path = Path(initial_path)

        @ui.refreshable
        @require_user
        async def browser_content():
            try:
                self.file_list = self.file_manager.list_files(str(self.current_path))
            except Exception:
                # refreshable has already deleted the previous navigation controls.
                # Keep a recovery entry without presenting stale rows as current data.
                self.file_list = []
                self.directory_rows = []
                self.browser_table = None
                self.footer_container.clear()
                ui.label(_("Failed to load directory."))
                custom_button(
                    text=_("Home"),
                    on_click=lambda: self.goto_func(Path(initial_path)),
                    tooltip=_("Navigate to home directory"),
                )
                return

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
                    ":sort": size_sort_js,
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

            if self.browser_table:
                self.browser_table.clear()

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

            self.browser_table.pagination = {
                "sortBy": "type",
                "descending": False,
                "page": 1,
                "rowsPerPage": 0 if len(self.file_list) < 50 else 15,
            }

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
                    <q-btn icon="info" aria-label="{_("Show file information")}" @keydown.stop @keyup.stop @dblclick.stop @click.stop="$parent.$emit('info', props.row)" class="text-primary" flat dense><q-tooltip>{_("Show file information")}</q-tooltip></q-btn>
                </q-td>
            """,
            )

            self.browser_table.add_slot(
                "body-cell-name",
                """
                <q-td :props="props" class="sd-name">
                  <div class="sd-entry">
                    <q-icon :name="props.row.icon" :color="props.row.icon_color" size="24px" />
                    <div class="sd-entry-text">
                      <button v-if="props.row.type === 'dir' && props.cols.some(c => c.name === 'action')"
                              type="button" @click.stop="$parent.$emit('folder', {name: props.row.raw_name})"
                              @dblclick.stop @keydown.stop @keyup.stop><b>{{ props.row.raw_name }}</b></button>
                      <b v-else>{{ props.row.raw_name }}</b>
                      <small><span v-if="props.row.type === 'file'">{{ props.row.size }} · </span>{{ props.row.updated_at }}</small>
                    </div>
                  </div>
                </q-td>
                """,
            )

            self.directory_rows = [
                {
                    "name": p.name,
                    "icon": (icon := get_file_icon(p.type, p.extension)),
                    "icon_color": FILE_ICON_COLORS.get(icon, "primary"),
                    "raw_name": p.name,
                    "type": p.type,
                    "extension": p.extension if p.extension else "-",
                    "path": p.path,
                    "size": bytes_to_human_readable(p.size) if not p.is_dir else "—",
                    "raw_size": p.size if not p.is_dir else -1,
                    "metadata_size": p.size,
                    "metadata_updated_at": p.custom_updated_at,
                    "created_at": (
                        timestamp_to_human_readable(p.created_at, self.user_timezone)
                    ),
                    "updated_at": (
                        timestamp_to_human_readable(
                            p.custom_updated_at, self.user_timezone
                        )
                    ),
                }
                for p in self.file_list
            ]

            self.browser_table.rows = self.filtered_rows()

            self.footer_container.clear()
            if self.browser_table.rows and not self.is_select_mode:
                click_event = GenericEventArguments(
                    sender=self.browser_table,
                    args=[None, self.browser_table.rows[0], 0],
                    client=app.storage.client,
                )
                await self.handle_row_click(click_event)

            self.browser_table.on("row-click", self.handle_row_click)
            self.browser_table.on("row-dblclick", self.handle_row_double_click)

            self.browser_table.on("folder", self.handle_folder_click)
            self.browser_table.on("info", self.handle_info_button_click)
            self.browser_table.on("preview", self.handle_preview_button_click)

            if not self.keyboard_event_registered:
                ui.context.client.layout.on(
                    "keydown",
                    self.handle_keyboard_event,
                    js_handler="""e => {
                        if (e.defaultPrevented || e.isComposing || e.ctrlKey || e.metaKey || e.altKey ||
                            e.target.closest('input, textarea, button, a, select, [contenteditable], [role="button"], [role="checkbox"]') ||
                            document.querySelector('.q-dialog, .q-menu') ||
                            !['ArrowUp','ArrowDown','Enter','Backspace','Slash','Space'].includes(e.code)) return;
                        e.preventDefault();
                        emit({code: e.code});
                    }""",
                )
                self.keyboard_event_registered = True

            self.browser_table.update()

            if self.pending_display_metadata_path is not None:
                await self._open_metadata_by_path(self.pending_display_metadata_path)
                self.pending_display_metadata_path = None

            return self.browser_table

        self.refresh_func = browser_content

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
                with ui.row().classes("sd-path"):
                    self.render_path(initial_path)
                with ui.row().classes("sd-actions"):
                    self.new_directory_button = ui.button(
                        _("New Directory"),
                        icon="create_new_folder",
                        on_click=self.handle_new_directory_button_click,
                    ).props("outline no-caps")
                    self.upload_button = ui.button(
                        _("Upload files"),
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
                        _("Filter names in this directory"),
                        value=self.name_filter,
                        on_change=self.handle_name_filter_change,
                    )
                    .props("outlined clearable dense")
                    .classes("sd-name-filter")
                )
                with self.search_input.add_slot("prepend"):
                    ui.icon("filter_list")
                self.filter_button = ui.button(
                    _("Filters"), icon="tune", on_click=self.toggle_filters
                ).props("flat no-caps")
                match_label = _("Matching items")
                ui.label().bind_text_from(
                    table,
                    "rows",
                    lambda rows: f"{match_label}: {len(rows)} / {len(self.directory_rows)}",
                ).classes("sd-count").props('role="status"')
                with ui.row().classes("sd-tools"):
                    self.search_button = ui.button(
                        _("Search subfolders"),
                        icon="search",
                        on_click=self.handle_search_button_click,
                    ).props("flat no-caps")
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
        self.apply_filters()

    def apply_filters(self):
        if self.filter_panel is not None:
            self.update_filter_panel()
        self.browser_table.rows = self.filtered_rows()
        visible_names = {row["raw_name"] for row in self.browser_table.rows}
        self.browser_table.selected = [
            row
            for row in self.browser_table.selected
            if row["raw_name"] in visible_names
        ]
        self.browser_table.pagination = {
            **self.browser_table.pagination,
            "page": 1,
        }
        self.footer_container.clear()
        self.browser_table.update()

    async def handle_type_filter_change(self, e):
        self.type_filter = e.value if e.value in ("all", "file", "dir") else "all"
        self.browser_table.selected = []
        self.apply_filters()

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
        self.apply_filters()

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
        self.apply_filters()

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

    async def reset_filters(self):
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
        self.apply_filters()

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
        copy_to_clipboard(
            str(self.current_path), message=_("Path copied to clipboard.")
        )

    async def handle_row_click(self, e: events.GenericEventArguments):
        click_event_params, click_row, click_index = e.args

        if click_row not in self.browser_table.rows:
            return

        self.footer_container.clear()

        # In select mode
        if self.is_select_mode:
            if click_row in self.browser_table.selected:
                self.browser_table.selected.remove(click_row)
            else:
                self.browser_table.selected.append(click_row)
        # In view mode
        else:
            self.browser_table.selected = [click_row]

            shortcuts = [
                ("/", _("Search"), True),
                (
                    (normalize_key("Up"), normalize_key("Down")),
                    _("Move Selection"),
                    True,
                ),
                (normalize_key("Space"), _("Quick Look"), click_row["type"] != "dir"),
                (
                    normalize_key("Enter"),
                    _("Enter Directory"),
                    click_row["type"] == "dir",
                ),
                (normalize_key("Backspace"), _("Back to Parent Directory"), True),
            ]

            if not app.storage.user["is_mobile"]:
                with self.footer_container:
                    with ui.row().classes("gap-2 text-sm items-center"):
                        first_shown = True
                        for key, label, show in shortcuts:
                            if not show:
                                continue
                            if not first_shown:
                                ui.label("|").classes(f"text-[{theme().text_muted}]")

                            def render_kbd(_key) -> str:
                                def k(_k: str) -> str:
                                    return f"<kbd>{_k}</kbd>"

                                if isinstance(key, list):
                                    return " + ".join(k(x) for x in key)

                                if isinstance(key, tuple):
                                    return " / ".join(k(x) for x in key)

                                return k(key)

                            ui.html(render_kbd(key), sanitize=False).classes(
                                f"text-[{theme().text_muted}]"
                            )
                            ui.label(label).classes(f"text-[{theme().text_muted}]")
                            first_shown = False

    async def handle_row_double_click(
        self, e: events.GenericEventArguments, from_keyboard: bool = False
    ):
        if self.is_select_mode:
            return

        if from_keyboard:
            if not self.browser_table.selected:
                return
            click_row = self.browser_table.selected[0]
        else:
            click_event_params, click_row, click_index = e.args
        if click_row not in self.browser_table.rows:
            return
        target_path = click_row["path"]
        file_name = click_row["raw_name"]

        if click_row["type"] == "dir":
            await self.goto_func(Path(target_path))
            return
        else:
            confirm = await ConfirmDialog(
                _("Confirm Download"),
                _(
                    "Are you sure you want to download **`{file_name}`**? To **delete**, **move**, **rename** or **share** this file, please use the **Information** button(i) next to the file row."
                ).format(file_name=file_name),
            ).open()
            if confirm:
                download_url = await generate_download_url(
                    current_user=self.current_user,
                    target_path=target_path,
                    name=file_name,
                    type_=FileType.FILE,
                    source=FileSource.DOWNLOAD,
                )
                if not download_url:
                    return
                ui.navigate.to(download_url)
        return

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

        if new_directory_name:
            check, error_message = validate_filename(
                new_directory_name, allow_subdirs=True
            )
            if not check:
                notify.error(error_message)
                return

            new_directory = self.current_path / new_directory_name
            if self.file_manager.exists(new_directory):
                notify.warning(
                    _(
                        "A directory with the same name already exists. Please choose another name."
                    )
                )
            else:
                try:
                    self.file_manager.create_directory(new_directory)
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
        self.on_upload = not self.on_upload
        if self.on_upload:
            self.upload_dialog.open()
        else:
            is_uploading = await self.upload_component.get_computed_prop("isUploading")
            if is_uploading:
                confirm = await ConfirmDialog(
                    _("Upload in Progress"),
                    _(
                        "Are you sure you want to cancel? This will stop the ongoing upload."
                    ),
                    warning=True,
                ).open()

                if confirm:
                    self.upload_dialog.close()
                else:
                    self.on_upload = not self.on_upload
            else:
                self.upload_dialog.close()

    @require_user
    async def handle_upload(self, e: events.MultiUploadEventArguments):
        uploaded_count = 0
        for f in e.files:
            upload_size = f.size()
            if upload_size is not None:
                allowed, remaining = await can_user_store_bytes(
                    self.current_user, int(upload_size)
                )
                if not allowed:
                    notify.error(
                        _("Storage quota exceeded. Remaining: {remaining}").format(
                            remaining=bytes_to_human_readable(remaining)
                        )
                    )
                    continue

            is_valid, message = validate_filename(f.name, allow_subdirs=True)
            if not is_valid:
                notify.warning(
                    _("Skipped invalid upload path '{path}': {message}").format(
                        path=f.name,
                        message=message,
                    )
                )
                continue

            if self.file_manager.exists(str(self.current_path / f.name)):
                confirm = await ConfirmDialog(
                    _("File Exists: {filename}").format(filename=f.name),
                    _("This file already exists. Do you want to overwrite it?"),
                    warning=True,
                ).open()
                if not confirm:
                    notify.warning(
                        _("Cancelled overwrite: {filename}").format(filename=f.name)
                    )
                    continue

            try:
                await self.file_manager.upload_file(
                    f.iterate(), str(self.current_path / f.name)
                )
            except Exception as up_e:
                notify.error(str(up_e))
            else:
                uploaded_count += 1

        self.upload_component.reset()

        if uploaded_count:
            await self.refresh()

    def handle_edit_button_click(self):
        self.is_select_mode = not self.is_select_mode

        self.footer_container.clear()
        self.browser_table.selected = []
        if self.is_select_mode:
            self.browser_table.columns.remove(self.action_column)
        else:
            self.browser_table.columns.append(self.action_column)
        self.update_selection_mode()

    def update_selection_mode(self):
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

    @require_user
    async def handle_download_button_click(self):
        if not self.browser_table.selected:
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

        if confirm:
            download_url = await generate_download_url(
                current_user=self.current_user,
                target_path=[s["path"] for s in self.browser_table.selected],
                name=[s["raw_name"] for s in self.browser_table.selected],
                type_=FileType.MIXED,
                source=FileSource.DOWNLOAD,
            )
            if not download_url:
                return
            ui.navigate.to(download_url)
        return

    @require_user
    async def handle_move_button_click(self):
        if not self.browser_table.selected:
            notify.warning(_("Please select at least one file"))
            return

        confirm = await MoveDialog(
            self.file_manager,
            [f["raw_name"] for f in self.browser_table.selected],
            self.current_path,
        ).open()
        if confirm:
            # Checks if the target move directory is the same as the current directory.
            if confirm == self.current_path:
                notify.error(
                    _(
                        "Cannot move items to the same folder. Please select a different destination."
                    )
                )
                return

            result = []
            for item in self.browser_table.selected:
                try:
                    self.file_manager.move_file(
                        item["path"], confirm / item["raw_name"]
                    )
                    result.append({"action": "delete", "raw": item, "result": True})
                except Exception as e:
                    notify.error(str(e))
            if len(result) == len(self.browser_table.selected):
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
        if not self.browser_table.selected:
            notify.warning(_("Please select at least one file"))
            return

        confirm = await ConfirmDialog(
            title=_("Delete {count} items").format(
                count=len(self.browser_table.selected)
            ),
            message=[item["raw_name"] for item in self.browser_table.selected],
            warning=True,
        ).open()

        if confirm:
            result = []
            try:
                for item in self.browser_table.selected:
                    if item["type"] == "dir":
                        self.file_manager.delete_directory(item["path"])
                    else:
                        self.file_manager.delete_file(item["path"])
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

    @require_user
    async def handle_search_button_click(self):
        search_dialog = SearchDialog(self.file_manager, self.current_path)
        try:
            select_result = await search_dialog.open()
        finally:
            search_dialog.dispose()

        if not select_result:
            return
        else:
            select_path = Path(select_result.path)

        if select_result.is_dir:
            self.current_path = select_path
        else:
            self.current_path = select_path.parent
            self.pending_display_metadata_path = str(select_path)

        await self.refresh()

    @require_user
    async def handle_info_button_click(
        self,
        e: events.GenericEventArguments,
    ):
        path = e.args.get("path")
        if not path:
            notify.error(_("Missing path"))
            return

        await self._open_metadata_by_path(path)

    async def _open_metadata_by_path(self, path: str):
        item_metadata = self.file_manager.get_file_metadata(path)

        if isinstance(item_metadata, (DirMetadata, FileMetadata)):
            await MetadataDialog(
                self.current_user,
                self.file_manager,
                item_metadata,
                self.current_path,
                self.refresh,
            ).open()
            return
        else:
            notify.error(_("Failed to get file metadata"))

    async def handle_keyboard_event(self, e: GenericEventArguments):
        if self.browser_table is None or self.is_select_mode:
            return

        pressed_key = e.args.get("code")
        match pressed_key:
            # navigation
            case "ArrowUp":
                await self.handle_keyboard_arrow_event("up")
            case "ArrowDown":
                await self.handle_keyboard_arrow_event("down")
            case "Enter":
                await self.handle_row_double_click(e, from_keyboard=True)
            case "Backspace":
                await self.back_func()

            # search
            case "Slash":
                await self.handle_search_button_click()

            # quick look
            case "Space":
                await self.handle_keyboard_space_event()

            # other
            case _:
                pass

    async def handle_preview_button_click(self, e: events.GenericEventArguments):
        if self.is_select_mode:
            return
        path = e.args.get("path") if isinstance(e.args, dict) else None
        await self._open_preview_by_path(path)

    async def handle_keyboard_space_event(self):
        selected = self.browser_table.selected
        if selected:
            await self._open_preview_by_path(selected[0].get("path"))

    @require_user
    async def _open_preview_by_path(self, path):
        if (
            self.has_dialog_open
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
            await MediaDialog(self.file_manager, Path(row["path"])).open()
        except Exception as e:
            notify.error(_("Failed to open preview: {error}").format(error=str(e)))
        finally:
            self.has_dialog_open = False

    def _row_by_name(self, name: str) -> dict | None:
        for row in self.browser_table.rows:
            if row["raw_name"] == name:
                return row
        return None

    @key_event_debounce(0.3)
    async def _scroll_dom_row_into_view(self, index: int):
        await ui.run_javascript(
            f"""
            (function() {{
                const rows = document.querySelectorAll('.sd-files tbody tr');
                const row = rows[{index}];
                if (!row) return;

                const rowRect = row.getBoundingClientRect();
                const viewportHeight = window.innerHeight;
                const margin = 10;

                // 获取 Header 和 Footer 的高度
                const header = document.querySelector('header') || document.querySelector('.q-header');
                const footer = document.querySelector('footer') || document.querySelector('.q-footer');

                const headerHeight = header ? header.offsetHeight : 0;
                const footerHeight = footer ? footer.offsetHeight : 0;

                // 定义安全视口区域
                const safeTop = headerHeight + margin;
                const safeBottom = viewportHeight - footerHeight - margin;

                // 如果 row 的底部超出了安全区域的底部
                if (rowRect.bottom > safeBottom) {{
                    const scrollBy = rowRect.bottom - safeBottom;
                    window.scrollBy({{ top: scrollBy, behavior: 'smooth' }});
                }}
                // 如果 row 的顶部超出了安全区域的顶部
                else if (rowRect.top < safeTop) {{
                    const scrollBy = rowRect.top - safeTop;
                    window.scrollBy({{ top: scrollBy, behavior: 'smooth' }});
                }}
            }})();
        """
        )

    async def handle_keyboard_arrow_event(self, action: Literal["up", "down"]):
        names_in_order = await ui.run_javascript(
            """
            return Array.from(document.querySelectorAll('.sd-files tbody tr'))
                .map(tr => {
                    const b = tr.querySelector('b');
                    return b ? b.textContent : null;
                });
        """
        )

        visible_names = {row["raw_name"] for row in self.browser_table.rows}
        names_in_order = [
            name for name in (names_in_order or []) if name in visible_names
        ]
        if not names_in_order:
            return

        selected = self.browser_table.selected
        current_name = selected[0]["raw_name"] if selected else None

        try:
            idx = names_in_order.index(current_name)
        except ValueError:
            idx = -1

        if idx == -1 and action == "up":
            return
        elif idx == len(names_in_order) - 1 and action == "down":
            return

        if action == "down":
            new_idx = 0 if idx == -1 else min(idx + 1, len(names_in_order) - 1)
        else:
            new_idx = len(names_in_order) - 1 if idx == -1 else max(idx - 1, 0)

        target_name = names_in_order[new_idx]
        target_row = self._row_by_name(target_name)

        if target_row:
            click_event = GenericEventArguments(
                sender=self.browser_table,
                args=[None, target_row, 0],
                client=app.storage.client,
            )
            await self.handle_row_click(click_event)
            await self._scroll_dom_row_into_view(new_idx)
