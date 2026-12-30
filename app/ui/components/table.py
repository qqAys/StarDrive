import asyncio
from pathlib import Path
from typing import Optional

from nicegui import app, events, ui
from nicegui.events import GenericEventArguments

from app import globals
from app.core.i18n import _
from app.models.user_model import User
from app.schemas.file_schema import DirMetadata, FileMetadata, FileSource, FileType
from app.security.guards import require_user
from app.services.file_service import (
    StorageManager,
    generate_download_url,
    get_user_last_path,
    set_user_last_path,
    validate_filename,
)
from app.services.storage_config_service import storage_config
from app.services.thumbnail import thumbnail
from app.utils.size import bytes_to_human_readable
from app.services.user_service import get_user_timezone
from app.storage.common.io import finish_io
from app.ui.components.browser_filters import (
    matches_entry,
    matches_updated_date,
    parse_date_range,
    parse_size_range,
)
from app.ui.components.button import custom_button
from app.ui.components.clipboard import copy_to_clipboard
from app.ui.components.dialog import (
    ConfirmDialog,
    InputDialog,
    MetadataDialog,
    MoveDialog,
    validate_move_target,
)
from app.ui.components.directory_cursor import DirectoryCursor, open_directory
from app.ui.components.directory_page import directory_page
from app.ui.components.file_view import mount, render_path
from app.ui.components.folder_tree import BATCH, FolderTree, list_folders
from app.ui.components.media_preview import MediaDialog
from app.ui.components.notify import notify
from app.ui.components.search_dialog import SearchDialog
from app.ui.components.upload_queue import UploadQueue


class FileBrowserTable:
    cursor = None
    listing_error = ""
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

        self.thumb_slots = asyncio.Semaphore(2)
        self.thumb_requests = set()
        self.browser_host = ui.element().classes("sd-stage")
        self.initial_loading = (
            ui.linear_progress(show_value=False)
            .props("indeterminate")
            .classes("w-full")
        )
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
            self.initial_loading.set_visibility(self.browser_table is None)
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
                self.initial_loading.set_visibility(False)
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
            self.listing_error = ""
            self.displayed_path = path
            if not changed or self.browser_table is None:
                self.folder_tree = FolderTree()
            folders = (
                self.cursor.initial_folders
                if self.cursor
                else [r["path"] for r in self.directory_rows if r["type"] == "dir"]
            )
            self.folder_tree.reveal(path, map(Path, folders), partial=bool(self.cursor))
            mounted = self.browser_table is not None
            if not mounted:
                with self.browser_host:
                    mount(self, initial_path)
            self.controls.props.update(
                folders=self.folder_tree.rows(), loadingFolder=None
            )
            if mounted:
                if changed or len(path.parts) > 3:
                    self.path_bar.clear()
                    with self.path_bar:
                        render_path(self, Path(initial_path))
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

        self.refresh_func = browser_content

    def quota_label(self):
        quota = self.current_user.quota_bytes
        return (
            bytes_to_human_readable(quota)
            if isinstance(quota, int) and quota > 0
            else _("Unlimited")
        )

    @require_user
    async def handle_tree(self, event):
        if (
            self.busy
            or event.sender is not self.controls
            or event.sender.is_deleted
            or not isinstance(event.args, dict)
            or not await self.authorize()
        ):
            return
        tree = self.folder_tree
        target = event.args.get("path")
        path = tree.visible.get(target) if isinstance(target, str) else None
        action = event.args.get("action")
        if path is None:
            return
        if action == "open":
            await self.goto_func(path)
            return
        if self.controls.props.get("loadingFolder") is not None:
            return
        if action == "more" and path in tree.expanded:
            tree.limits[path] = tree.limits.get(path, BATCH) + BATCH
            load = path in tree.partial
        elif action == "toggle":
            load = not tree.toggle(path)
        else:
            return
        if load:
            generation = self._breadcrumb_generation
            event.sender.props["loadingFolder"] = target
            try:
                children = await finish_io(list_folders, self.file_manager, path)
                if (
                    not await self.authorize()
                    or generation is not self._breadcrumb_generation
                    or event.sender.is_deleted
                ):
                    return
                tree.load(path, children)
            except Exception:
                if generation is self._breadcrumb_generation:
                    notify.error(_("Failed to load directory."))
                return
            finally:
                if (
                    generation is self._breadcrumb_generation
                    and not event.sender.is_deleted
                ):
                    event.sender.props["loadingFolder"] = None
        self.controls.props["folders"] = tree.rows()

    @require_user
    async def navigate_sidebar(self, event):
        if self.busy or event.sender is not self.controls or not await self.authorize():
            return
        target = event.args
        if target == "search":
            await self.search_all()
        elif target in ("shares", "uploads"):
            from app.ui.components.share_dialog import ShareDialog

            await ShareDialog(
                self.current_user,
                self.authorize,
                manager=self.file_manager,
                upload=target == "uploads",
            ).open()
        elif target == "usage":
            if self.controls.props.get("measuring"):
                return
            event.sender.props["measuring"] = True
            try:
                used = await self.file_manager.get_directory_size(".")
                if (
                    event.sender is self.controls
                    and not event.sender.is_deleted
                    and await self.authorize()
                ):
                    event.sender.props["usage"] = bytes_to_human_readable(used)
                    quota = self.current_user.quota_bytes
                    event.sender.props["ratio"] = (
                        min(1, used / quota) if quota > 0 else None
                    )
            except Exception:
                notify.error(_("Could not calculate usage."))
            finally:
                if not event.sender.is_deleted:
                    event.sender.props["measuring"] = False

    async def sort_by(self, field):
        async with self._refresh_lock:
            if self.browser_table and self.owner_matches():
                request = self.browser_table.pagination
                self.browser_table.selected = []
                await self.load_page(
                    {
                        **request,
                        "page": 1,
                        "sortBy": field,
                        "descending": request.get("sortBy") == field
                        and not request.get("descending"),
                    }
                )

    @require_user
    async def load_thumbnail(self, event):
        controls = event.sender
        data = event.args
        if (
            controls is not self.controls
            or self.busy
            or not isinstance(data, dict)
            or data.get("revision") != controls.props["revision"]
            or not self.owner_matches()
        ):
            return
        row = next(
            (r for r in self.browser_table.rows if r["path"] == data.get("path")), None
        )
        if not row or row["icon"] != "image" or row["path"] in self.thumb_requests:
            return
        self.thumb_requests.add(row["path"])

        def active():
            return (
                controls is self.controls
                and not controls.is_deleted
                and data["revision"] == controls.props["revision"]
                and self.owner_matches()
            )

        async with self.thumb_slots:
            if not active() or not await self.authorize():
                return
            try:
                image = await finish_io(thumbnail, self.file_manager, row)
            except Exception:
                return
            if image and active():
                controls.run_method(
                    "showThumbnail", data["revision"], row["path"], image
                )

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
        if self.listing_error:
            return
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
                self.count_label.text = _("Storage order. Sort or filter to scan all.")
            self.publish_page()
        except Exception:
            self.close_cursor()
            table.rows = []
            self.directory_rows = []
            self.listing_error = _("Listing changed or unavailable. Refresh to retry.")
            self.count_label.text = self.listing_error
            self.controls.props["revision"] += 1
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
            self.update_scrolling()
            self.thumb_requests = set()
            self.controls.props["current"] = str(self.current_path)
            self.controls.props["revision"] += 1
            if self.pending_display_metadata_path:
                self.controls.run_method(
                    "focusPath", self.pending_display_metadata_path
                )
        table.update()

    def update_scrolling(self):
        table = self.browser_table
        virtual = len(table.rows) > 45 and not self.controls.props.get("grid")
        table.props["virtual-scroll"] = virtual
        table.props["virtual-scroll-item-size"] = 46
        table.props["virtual-scroll-sticky-size-start"] = 40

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
        if getattr(self, "search_input", None) is not None and self.name_filter == (
            e.value or ""
        ):
            return
        self.name_filter = e.value or ""
        await self.filter_page()

    async def filter_page(self):
        if self.listing_error or not self.browser_table:
            return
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

    async def reset_filters(self, *, navigating=False, publish=True):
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
        if not publish:
            self.update_filter_panel()
            return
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
            or (
                "revision" in event.args
                and event.args["revision"] != self.controls.props["revision"]
            )
        ):
            return
        action = event.args.get("action")
        if action == "view":
            self.controls.props["grid"] = not self.controls.props.get("grid")
            self.update_scrolling()
            return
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
        if action not in (
            "info",
            "share",
            "collect",
            "rename",
            "move",
            "delete",
            "download",
        ):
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
        self.edit_button.props["aria-label"] = (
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

            directories = (item["path"] for item in items if item["type"] == "dir")
            if not validate_move_target(confirm, directories):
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
        search_dialog.user_timezone = self.user_timezone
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
            await self.reset_filters(publish=False)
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
            if self.controls and self.has_dialog_open and self.owner_matches():
                self.controls.run_method("focusPath", path, False)
            preview = MediaDialog(self.file_manager, Path(path))
            preview.position = (index, len(paths))
            preview.authorize = self.authorize
            try:
                result = await preview.open()
            finally:
                preview.dispose()
            if result not in ("previous", "next", "retry", "download", "share"):
                if self.controls and self.has_dialog_open and self.owner_matches():
                    self.controls.run_method("focusPath", path)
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
