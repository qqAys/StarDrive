from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Callable, Optional

from nicegui import events, ui

from app.core.i18n import _
from app.models.user_model import User
from app.schemas.file_schema import (
    FILE_NAME_FORBIDDEN_CHARS,
    DirMetadata,
    FileMetadata,
    FileSource,
    FileType,
)
from app.security.access_code import generate_access_code
from app.services.file_service import (
    StorageManager,
    delete_download_link,
    generate_download_url,
    get_file_icon,
    get_user_share_links,
)
from app.services.user_service import get_user_timezone
from app.storage.common.io import finish_io
from app.ui.components.clipboard import copy_to_clipboard
from app.ui.components.download import download_file
from app.ui.components.notify import notify
from app.utils.size import bytes_to_human_readable
from app.utils.time import timestamp_to_human_readable, utc_now

FILE_NAME_SLOT = """
<q-td :props="props" class="sd-name">
  <div class="sd-entry">
    <q-icon :name="props.row.icon" size="22px" color="primary"/>
    <b>{{ props.row.name }}</b>
  </div>
</q-td>
"""


class Dialog:
    dialog_props = 'backdrop-filter="blur(2px) brightness(90%)"'
    title_class = "text-lg font-bold break-words max-w-full"

    def __init__(self):
        self.lifecycle_container = ui.element().classes("contents")
        with self.lifecycle_container:
            self.dialog = ui.dialog().props(self.dialog_props)

    def dispose(self):
        if not self.dialog.is_deleted:
            self.dialog.delete()
        if not self.lifecycle_container.is_deleted:
            self.lifecycle_container.delete()

    async def open(self):
        try:
            return await self.dialog
        finally:
            self.dispose()


class InputDialog(Dialog):
    def __init__(
        self,
        title: str,
        input_label: str,
        input_value: str = "",
        message: str | None = None,
    ):
        super().__init__()
        self.title = title
        self.message = message
        self.input_label = input_label
        self.input_value = input_value

    async def open(self) -> str | None:
        with self.dialog, ui.card().classes("w-full"):
            ui.label(self.title).classes(self.title_class)
            if self.message:
                ui.markdown(self.message).classes("break-words max-w-full")
            input_component = ui.input(
                label=self.input_label, value=self.input_value
            ).classes("w-full")
            input_component.props("autofocus outlined").on(
                "keyup.enter", lambda: self.dialog.submit(input_component.value.strip())
            )
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(_("Cancel"), on_click=lambda: self.dialog.submit(None)).props(
                    "flat"
                )
                ui.button(
                    _("Confirm"),
                    on_click=lambda: self.dialog.submit(input_component.value.strip()),
                )
        return await Dialog.open(self)


class ConfirmDialog(Dialog):
    def __init__(
        self, title: str, message: str | list | None = None, warning: bool = False
    ):
        super().__init__()
        self.title = title
        self.message = message
        self.warning = warning

    async def open(self) -> bool:
        with self.dialog, ui.card():
            ui.label(self.title).classes(self.title_class)
            if self.message:
                if isinstance(self.message, str):
                    ui.markdown(self.message).classes("break-words max-w-full")
                elif isinstance(self.message, list):
                    formatted = "\n".join(f"- `{msg}`" for msg in self.message)
                    ui.markdown(formatted).classes("break-words max-w-full")
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(
                    _("Cancel"), on_click=lambda: self.dialog.submit(False)
                ).props("flat autofocus" if self.warning else "flat")
                ui.button(
                    _("Confirm"),
                    on_click=lambda: self.dialog.submit(True),
                    color="negative" if self.warning else "primary",
                ).props("" if self.warning else "autofocus")
        return await Dialog.open(self)


class RenameDialog(InputDialog):
    def __init__(self, current_name: str, old_name: str):
        super().__init__(
            title=_("Rename {name}").format(name=current_name),
            input_label=_("New name"),
            input_value=old_name,
        )
        self.old_name = old_name

    async def open(self) -> str | None:
        with self.dialog, ui.card().classes("w-full"):
            ui.label(self.title).classes(self.title_class)
            ui.input(label=_("Current name"), value=self.old_name).classes(
                "w-full"
            ).disable()
            input_component = (
                ui.input(label=self.input_label, value=self.input_value)
                .classes("w-full")
                .props("autofocus")
            )

            async def on_confirm():
                new_val = input_component.value.strip()
                if not new_val:
                    notify.warning(_("New name cannot be empty"))
                    return
                if new_val == self.old_name:
                    notify.warning(_("New name cannot be the same as the current name"))
                    return
                if any(char in new_val for char in FILE_NAME_FORBIDDEN_CHARS):
                    notify.warning(
                        _("File name cannot contain: {chars}").format(
                            chars=", ".join(FILE_NAME_FORBIDDEN_CHARS)
                        )
                    )
                    return
                if new_val.endswith("."):
                    notify.warning(_("File name cannot end with a dot"))
                    return
                confirm = await ConfirmDialog(
                    title=_("Confirm Rename"),
                    message=_(
                        "Are you sure you want to rename **{old}** to **{new}**?"
                    ).format(old=self.old_name, new=new_val),
                ).open()
                if confirm:
                    self.dialog.submit(new_val)

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(_("Cancel"), on_click=lambda: self.dialog.submit(None)).props(
                    "flat"
                )
                ui.button(_("Confirm"), on_click=on_confirm)
        return await Dialog.open(self)


class ShareDialog(Dialog):
    def __init__(
        self,
        metadata: FileMetadata | DirMetadata,
        current_user: User,
        authorize: Callable,
    ):
        super().__init__()
        self.title = _("Share {file}").format(file=metadata.name)
        self.metadata = metadata
        self.authorize = authorize
        self.current_user = current_user

    async def open(self):
        with self.dialog, ui.card().classes("w-full"):
            ui.label(self.title).classes(self.title_class)

            @ui.refreshable
            async def links():
                # Load existing share links
                user_share_links = await get_user_share_links(
                    self.current_user, self.metadata.name
                )
                user_share_links = [
                    link for link in user_share_links if link.path == self.metadata.path
                ]
                share_links = {link.id: link for link in user_share_links}
                links_section = ui.column().classes("w-full")
                links_section.set_visibility(bool(share_links))

                with links_section:
                    ui.separator()
                    count_label = ui.label().classes("text-base font-bold")

                    def update_count_and_visibility():
                        count = len(share_links)
                        count_label.text = _("{count} sharing links").format(
                            count=count
                        )
                        links_section.set_visibility(count > 0)

                    update_count_and_visibility()

                    all_share_link_cards: dict[str, ui.card] = {}

                    async def delete_share_link(download_id: str) -> bool:
                        confirm = await ConfirmDialog(
                            title=_("Confirm Delete"),
                            message=_(
                                "Are you sure you want to delete this share link?"
                            ),
                            warning=True,
                        ).open()
                        if (
                            not confirm
                            or download_id not in share_links
                            or not await self.authorize()
                        ):
                            return False
                        try:
                            await delete_download_link(download_id)
                            # The clicked button lives inside the card being deleted.
                            # Send feedback from the surviving dialog slot.
                            with self.dialog:
                                card = all_share_link_cards.pop(download_id, None)
                                if card:
                                    card.delete()
                                share_links.pop(download_id, None)
                                update_count_and_visibility()
                                notify.success(_("Share link deleted"))
                            return True
                        except Exception as e:
                            notify.error(
                                _("Failed to delete share link: {error}").format(
                                    error=str(e)
                                )
                            )
                            return False

                    # List share links
                    with ui.scroll_area().classes("w-full"):
                        for link in user_share_links:
                            link_url = link.url
                            expire_local = link.expires_at_utc.astimezone(
                                get_user_timezone()
                            ).strftime("%Y-%m-%d %H:%M:%S %Z")
                            with ui.card().classes("w-full") as share_card:
                                ui.input(label=_("Share link"), value=link_url).props(
                                    "readonly dense"
                                ).classes("w-full")
                                with ui.row().classes("w-full items-center gap-3"):
                                    if link.access_code:
                                        ui.label(link.access_code).classes(
                                            "text-sm font-semibold px-3 py-1 rounded bg-blue-100 text-blue-700 select-all"
                                        )
                                    else:
                                        ui.label(_("Public Access")).classes(
                                            "text-xs font-semibold text-green-700 bg-green-100 rounded-full px-3 py-1"
                                        )
                                    ui.label(
                                        _("Expired")
                                        if utc_now() > link.expires_at_utc
                                        else _("Valid")
                                    ).classes(
                                        "text-xs text-white font-semibold bg-red-500 rounded-full px-2 py-0.5"
                                        if utc_now() > link.expires_at_utc
                                        else "text-xs text-white font-semibold bg-green-500 rounded-full px-2 py-0.5"
                                    )
                                    ui.label(
                                        _("Expires at {time}").format(time=expire_local)
                                    ).classes("text-xs text-gray-500")
                                with ui.row().classes("w-full justify-end gap-2"):
                                    ui.button(
                                        _("Copy"),
                                        icon="content_copy",
                                        on_click=lambda url=link_url: copy_to_clipboard(
                                            url, _("Share link copied to clipboard.")
                                        ),
                                    ).props("flat dense")
                                    ui.button(
                                        _("Open"),
                                        icon="open_in_new",
                                        on_click=lambda url=link_url: ui.navigate.to(
                                            url, new_tab=True
                                        ),
                                    ).props("flat dense")
                                    ui.button(
                                        _("Delete"),
                                        icon="delete",
                                        color="red",
                                        on_click=lambda d_id=link.id: delete_share_link(
                                            d_id
                                        ),
                                    ).props("flat dense")
                                all_share_link_cards[link.id] = share_card

            await links()

            # Create new share link
            ui.separator()
            ui.label(_("Create new sharing link")).classes("text-base font-bold")
            user_tz = get_user_timezone()
            now_local = datetime.now(user_tz)
            expire_type = ui.toggle(
                [_("Expire after"), _("Expire after days")], value=_("Expire after")
            )

            with ui.row().classes("w-full justify-between") as datetime_picker:
                date_input = ui.date_input(
                    _("Expire date"), value=now_local.strftime("%Y-%m-%d")
                ).classes("md:w-auto w-full")
                date_input.picker.props[":options"] = (
                    f'date => date >= "{now_local.strftime("%Y/%m/%d")}"'
                )
                time_input = ui.time_input(_("Expire time"), value="00:00").classes(
                    "md:w-auto w-full"
                )
                datetime_picker.set_visibility(True)

            with ui.row().classes("w-full justify-between") as days_picker:
                days = ui.number(
                    _("Expire days"),
                    value=1,
                    min=1,
                    max=365,
                    precision=0,
                    format="%.0f",
                ).classes("w-full")
                days_picker.set_visibility(False)

            expire_type.on_value_change(
                lambda e: (
                    days_picker.set_visibility(e.value == _("Expire after days")),
                    datetime_picker.set_visibility(e.value == _("Expire after")),
                )
            )

            ui.label(_("Access code")).classes("text-base font-bold")
            with ui.row(wrap=False).classes("w-full justify-between"):
                access_enabled = ui.checkbox(_("Generate"), value=False)
                access_input = (
                    ui.input(
                        label=_("Access code"),
                        placeholder=_("Will be generated automatically"),
                    )
                    .props("readonly dense")
                    .classes("w-full")
                )
                with access_input.add_slot("append"):
                    regen_btn = ui.button(_("Regenerate"), icon="refresh").props(
                        "flat dense"
                    )
                    ui.button(
                        _("Copy"),
                        icon="content_copy",
                        on_click=lambda: copy_to_clipboard(
                            access_code, _("Access code copied.")
                        ),
                    ).props("flat dense")
                access_input.set_visibility(False)
                regen_btn.set_visibility(False)
                access_code: str | None = None

                def update_access_ui(enabled: bool):
                    nonlocal access_code
                    access_input.set_visibility(enabled)
                    regen_btn.set_visibility(enabled)
                    if enabled:
                        access_code = generate_access_code()
                        access_input.value = access_code
                    else:
                        access_code = None
                        access_input.value = ""

                def regen_access_code():
                    nonlocal access_code
                    access_code = generate_access_code()
                    access_input.value = access_code

                access_enabled.on_value_change(lambda e: update_access_ui(e.value))
                regen_btn.on_click(regen_access_code)

            async def on_confirm():
                if not create.enabled or not await self.authorize():
                    return
                existing = await get_user_share_links(
                    self.current_user, self.metadata.name
                )
                if sum(link.path == self.metadata.path for link in existing) >= 10:
                    notify.error(
                        _(
                            "Maximum number of share links reached. Delete some before creating a new one."
                        )
                    )
                    return
                if expire_type.value == _("Expire after"):
                    if not date_input.value or not time_input.value:
                        notify.warning(_("Please select a valid expire time"))
                        return
                    selected_dt = (
                        datetime.combine(
                            date.fromisoformat(date_input.value),
                            time(*map(int, time_input.value.split(":"))),
                        )
                        .replace(tzinfo=user_tz)
                        .astimezone(timezone.utc)
                    )
                    if selected_dt < utc_now():
                        notify.warning(_("Expire date cannot be before now"))
                        return
                else:
                    selected_dt = None
                create.disable()
                try:
                    url = await generate_download_url(
                        current_user=self.current_user,
                        target_path=self.metadata.path,
                        name=self.metadata.name,
                        type_=self.metadata.type,
                        source=FileSource.SHARE,
                        expire_datetime_utc=selected_dt,
                        expire_days=None if selected_dt else int(days.value),
                        access_code=access_code,
                    )
                    if url and not self.dialog.is_deleted:
                        await links.refresh()
                        await copy_to_clipboard(url, message=_("Share link copied."))
                finally:
                    if not create.is_deleted:
                        create.enable()

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(_("Cancel"), on_click=lambda: self.dialog.submit(None)).props(
                    "flat"
                )
                create = ui.button(_("Confirm"), on_click=on_confirm)
        return await Dialog.open(self)


class FileBrowserDialog(Dialog):
    """File browser dialog for viewing shared folder contents."""

    def __init__(self, file_service: StorageManager, target_path: Path, share_id: str):
        super().__init__()
        self.file_manager = file_service
        self.target_root_path = target_path
        self.share_id = share_id
        self.title_label: Optional[ui.label] = None

    async def open(self):
        with self.dialog, ui.card().classes("w-full"):
            # Header
            with ui.row().classes("w-full justify-between"):
                self.title_label = ui.label().classes(self.title_class)
                ui.button(
                    icon="close", on_click=lambda: self.dialog.submit(None)
                ).props("flat dense")

            with ui.scroll_area().classes("w-full h-[600px]"):
                columns = [
                    {"name": "name", "label": _("Name"), "field": "name"},
                    {
                        "name": "size",
                        "label": _("Size"),
                        "field": "size",
                        "align": "right",
                        "style": "width:0px",
                    },
                ]
                table = ui.table(
                    columns=columns,
                    rows=[],
                    column_defaults={
                        "sortable": False,
                        "align": "left",
                        "required": True,
                    },
                ).classes("w-full")
                table.add_slot("body-cell-name", FILE_NAME_SLOT)
                target_path = self.target_root_path

                # Back to parent button
                with table.add_slot("top-left"):
                    with ui.row().classes("items-center gap-x-2"):
                        ui.button(
                            icon="arrow_upward",
                            on_click=lambda: refresh_table(target_path.parent),
                        ).props("flat dense").tooltip(_("Back to parent directory"))

                # No data message
                with table.add_slot("no-data"):
                    with ui.row().classes("items-center"):
                        ui.icon("warning").classes("text-2xl")
                        ui.label(_("No files or directories found.")).classes(
                            "font-bold"
                        )

                async def refresh_table(path: Path):
                    nonlocal target_path
                    if ".." in path.parts or (
                        path != self.target_root_path
                        and self.target_root_path not in path.parents
                    ):
                        notify.warning(
                            _(
                                "Already at the share root directory. Cannot go back further."
                            )
                        )
                        return
                    if table.props.get("loading"):
                        return
                    table.props("loading inert")
                    try:
                        entries = await finish_io(
                            self.file_manager.list_files, str(path)
                        )
                    except Exception:
                        notify.error(_("Failed to load directory."))
                        return
                    finally:
                        if not table.is_deleted:
                            table.props(remove="loading inert")
                    if table.is_deleted:
                        return
                    target_path = path
                    display_path = (
                        "."
                        if target_path == self.target_root_path
                        else target_path.relative_to(self.target_root_path)
                    )
                    self.title_label.text = _("Browsing {path}").format(
                        path=display_path
                    )
                    rows = []
                    for meta in entries:
                        rows.append(
                            {
                                "name": meta.name,
                                "icon": get_file_icon(meta.type, meta.extension),
                                "raw_name": meta.name,
                                "size": bytes_to_human_readable(meta.size),
                                "is_dir": meta.is_dir,
                            }
                        )
                    table.rows = rows

                async def handle_row_double_click(e: events.GenericEventArguments):
                    click_event_params, click_row, click_index = e.args
                    if click_row not in table.rows:
                        return
                    file_name = click_row["raw_name"]
                    click_path = str(target_path / file_name)
                    if click_row["is_dir"]:
                        await refresh_table(target_path / file_name)
                    else:
                        confirm = await ConfirmDialog(
                            _("Confirm Download"),
                            _("Are you sure you want to download **`{name}`**?").format(
                                name=file_name
                            ),
                        ).open()
                        if confirm:
                            download_url = await generate_download_url(
                                target_path=click_path,
                                name=file_name,
                                type_=FileType.FILE,
                                source=FileSource.DOWNLOAD,
                                share_id=self.share_id,
                                base_path=str(self.target_root_path),
                            )
                            if download_url:
                                ui.navigate.to(download_url)

                table.on("row-dblclick", handle_row_double_click)
                await refresh_table(target_path)
        return await Dialog.open(self)


class MoveDialog(Dialog):
    """Move dialog that returns the selected target folder path."""

    def __init__(self, file_service: StorageManager, files: list, current_path: Path):
        super().__init__()
        self.title_label: Optional[ui.label] = None
        self.file_manager = file_service
        self.files = files
        self.current_path = current_path

    async def open(self):
        with self.dialog, ui.card().classes("w-full"):
            self.title_label = ui.label().classes(self.title_class)
            columns = [{"name": "name", "label": _("Directory"), "field": "name"}]
            dir_table = ui.table(
                columns=columns,
                rows=[],
                column_defaults={"sortable": True, "align": "left", "required": True},
            ).classes("w-full")
            dir_table.add_slot("body-cell-name", FILE_NAME_SLOT)
            target_path = self.current_path

            # Back to parent slot
            with dir_table.add_slot("top-left"):
                with ui.row().classes("items-center gap-x-0"):
                    ui.button(
                        icon="arrow_upward",
                        on_click=lambda: refresh_dir_table(target_path, True),
                    ).props("flat dense").tooltip(_("Back to parent directory"))

            # No data message
            with dir_table.add_slot("no-data"):
                with ui.row().classes("items-center"):
                    ui.icon("warning").classes("text-2xl")
                    ui.label(_("No directories found.")).classes("font-bold")

            async def refresh_dir_table(path: Path, parent: bool = False):
                nonlocal target_path
                if parent:
                    path = path.parent
                if dir_table.props.get("loading"):
                    return
                dir_table.props("loading inert")
                confirm.disable()
                try:
                    entries = await finish_io(self.file_manager.list_files, str(path))
                except Exception:
                    notify.error(_("Failed to load directory."))
                    return
                finally:
                    if not dir_table.is_deleted:
                        dir_table.props(remove="loading inert")
                        confirm.set_enabled(bool(self.title_label.text))
                if dir_table.is_deleted:
                    return
                self.title_label.text = _("Move {items} to {path}").format(
                    items=(
                        f"{len(self.files)} items"
                        if len(self.files) > 1
                        else self.files[0]
                    ),
                    path=str(path),
                )
                confirm.enable()
                rows = []
                for meta_data in entries:
                    if meta_data.is_dir:
                        rows.append(
                            {
                                "name": meta_data.name,
                                "icon": "folder",
                                "path": meta_data.path,
                            }
                        )
                dir_table.rows = rows
                target_path = path

            async def choose_directory(e: events.GenericEventArguments):
                click_event_params, click_row, click_index = e.args
                if click_row in dir_table.rows:
                    await refresh_dir_table(Path(click_row["path"]))

            dir_table.on("row-click", choose_directory)

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(_("Cancel"), on_click=lambda: self.dialog.submit(None)).props(
                    "flat"
                )
                confirm = ui.button(
                    _("Confirm"),
                    on_click=lambda: (
                        self.dialog.submit(target_path) if confirm.enabled else None
                    ),
                )
            await refresh_dir_table(target_path)
        return await Dialog.open(self)


class MetadataDialog(Dialog):
    def __init__(
        self,
        current_user: User,
        file_manager: StorageManager,
        metadata: FileMetadata | DirMetadata,
        current_path: Path,
        refresh_browser_func: Callable,
        authorize: Callable,
    ):
        super().__init__()
        self.current_path = current_path
        self.metadata = metadata
        self.is_dir = self.metadata.is_dir
        self.file_manager = file_manager
        self.current_user = current_user
        self.refresh_browser = refresh_browser_func
        self.authorize = authorize
        self.size_label: ui.label | None = None
        self.calc_btn: ui.button | None = None
        self.user_timezone = get_user_timezone()

    async def dispatch(self, action):
        try:
            if action == "info":
                action = await self.open()
            handlers = {
                "rename": self.on_rename_button_click,
                "delete": self.on_delete_button_click,
                "move": self.on_move_button_click,
                "download": self.on_download_button_click,
                "share": self.on_share_button_click,
            }
            if action in handlers and await self.authorize():
                await handlers[action]()
        finally:
            self.dispose()

    async def open(self):
        with self.dialog, ui.card().classes("sd-details w-full"):
            with ui.row().classes("w-full justify-between"):
                ui.label(_("Metadata")).classes(self.title_class)
                ui.button(
                    icon="close", on_click=lambda: self.dialog.submit(None)
                ).props("flat round dense").props["aria-label"] = _("Close")

            with ui.element("section").classes("w-full"):
                with ui.list().props("dense").classes("w-full"):
                    info = {
                        _("Name"): self.metadata.name,
                        _("Path"): self.metadata.path,
                        _("Type"): _("Folder") if self.is_dir else _("File"),
                        _("Size"): bytes_to_human_readable(self.metadata.size),
                        **(
                            {_("Direct children"): self.metadata.num_children}
                            if self.is_dir and self.file_manager.local_path
                            else {}
                        ),
                        _("Extension"): self.metadata.extension or "-",
                        _("Accessed"): timestamp_to_human_readable(
                            self.metadata.accessed_at, self.user_timezone
                        ),
                        _("Created"): timestamp_to_human_readable(
                            self.metadata.created_at, self.user_timezone
                        ),
                        _("Modified"): timestamp_to_human_readable(
                            self.metadata.modified_at, self.user_timezone
                        ),
                        _("Status Changed"): timestamp_to_human_readable(
                            self.metadata.status_changed_at, self.user_timezone
                        ),
                    }
                    for k, v in info.items():
                        with ui.item():
                            with ui.row(wrap=False).classes("w-full items-center"):
                                ui.label(k).classes("font-bold w-2/7")
                                if k == _("Size") and self.metadata.is_dir:
                                    self.size_label = ui.label(
                                        _("Click to calculate")
                                    ).classes("w-5/7")
                                    self.calc_btn = (
                                        ui.button(
                                            icon="calculate",
                                            color="green",
                                            on_click=self.calculate_dir_size,
                                        )
                                        .props("flat dense no-caps")
                                        .classes(
                                            "absolute right-0 top-1/2 -translate-y-1/2"
                                        )
                                        .tooltip(_("Calculate directory size"))
                                    )
                                    if (
                                        self.file_manager.local_path
                                        and self.metadata.num_children == 0
                                    ):
                                        self.calc_btn.disable()
                                        self.size_label.text = _("Directory is empty")
                                else:
                                    ui.label(v).classes(
                                        "w-5/7 min-w-0 text-pretty break-all"
                                    )

            with ui.grid(columns=3).classes("w-full gap-1 sd-file-actions"):
                ui.button(
                    _("Move"),
                    icon="drive_file_move",
                    on_click=lambda: self.dialog.submit("move"),
                ).props("flat stack")
                ui.button(
                    _("Rename"),
                    icon="edit",
                    on_click=lambda: self.dialog.submit("rename"),
                ).props("flat stack")
                ui.button(
                    _("Delete"),
                    icon="delete_outline",
                    color="negative",
                    on_click=lambda: self.dialog.submit("delete"),
                ).props("flat stack")
            with ui.grid(columns=2).classes("w-full gap-3 sd-file-actions"):
                ui.button(
                    _("Share"),
                    icon="share",
                    on_click=lambda: self.dialog.submit("share"),
                ).props("outline")
                ui.button(
                    _("Download"),
                    icon="download",
                    on_click=lambda: self.dialog.submit("download"),
                )

        return await self.dialog

    async def calculate_dir_size(self):
        if not await self.authorize() or self.size_label.is_deleted:
            return
        self.calc_btn.disable()
        self.size_label.text = _("Calculating...")
        try:
            dir_size = await self.file_manager.get_directory_size(self.metadata.path)
            if not self.size_label.is_deleted and await self.authorize():
                self.size_label.text = bytes_to_human_readable(dir_size)
        except Exception:
            if not self.size_label.is_deleted:
                self.size_label.text = _("Could not calculate usage.")
        finally:
            if not self.calc_btn.is_deleted:
                self.calc_btn.enable()

    async def on_delete_button_click(self):
        confirm = await ConfirmDialog(
            _("Confirm Delete"),
            _("Are you sure you want to delete **`{name}`**").format(
                name=self.metadata.name
            ),
            warning=True,
        ).open()
        if confirm and await self.authorize():
            try:
                if self.is_dir:
                    await finish_io(
                        self.file_manager.delete_directory, self.metadata.path
                    )
                else:
                    await finish_io(self.file_manager.delete_file, self.metadata.path)
                notify.success(_("Deleted successfully"))
            except Exception as e:
                notify.error(str(e))
                notify.warning(
                    _(
                        "Operation may be partially complete. Check remaining source items and destination copies before retrying."
                    )
                )
            await self.refresh_browser()

    async def on_rename_button_click(self):
        new_name = await RenameDialog(
            current_name=self.metadata.name, old_name=self.metadata.name
        ).open()
        if new_name and await self.authorize():
            new_path = Path(self.metadata.path).parent / new_name
            if await finish_io(self.file_manager.exists, new_path):
                notify.warning(_("A file or folder with this name already exists."))
                return
            try:
                await finish_io(
                    self.file_manager.move_file, self.metadata.path, new_path
                )
                notify.success(_("Renamed successfully"))
            except Exception as e:
                notify.error(str(e))
                notify.warning(
                    _(
                        "Operation may be partially complete. Check remaining source items and destination copies before retrying."
                    )
                )
            await self.refresh_browser()

    async def on_move_button_click(self):
        target_path = await MoveDialog(
            self.file_manager, [self.metadata.name], self.current_path
        ).open()
        if target_path and await self.authorize():
            if target_path == self.current_path:
                notify.error(_("Cannot move to the same folder."))
                return
            try:
                await finish_io(
                    self.file_manager.move_file,
                    self.metadata.path,
                    target_path / self.metadata.name,
                )
                notify.success(
                    _("Moved successfully to {path}").format(
                        path=target_path / self.metadata.name
                    )
                )
            except Exception as e:
                notify.error(str(e))
                notify.warning(
                    _(
                        "Operation may be partially complete. Check remaining source items and destination copies before retrying."
                    )
                )
            await self.refresh_browser()

    async def on_share_button_click(self):
        await ShareDialog(self.metadata, self.current_user, self.authorize).open()

    async def on_download_button_click(self):
        if self.metadata.is_dir:
            message = _(
                "You selected a folder. It will be compressed into a **single tar.gz file**. Download **`{name}.tar.gz`**?"
            ).format(name=self.metadata.name)
        else:
            message = _("Download **`{name}`**?").format(name=self.metadata.name)
        confirm = await ConfirmDialog(_("Confirm Download"), message).open()
        if confirm and await self.authorize():
            if not self.metadata.is_dir:
                await download_file(
                    self.file_manager, self.metadata.path, self.metadata.name
                )
                return
            download_url = await generate_download_url(
                current_user=self.current_user,
                target_path=self.metadata.path,
                name=self.metadata.name,
                type_=self.metadata.type,
                source=FileSource.DOWNLOAD,
            )
            if download_url:
                ui.navigate.to(download_url)
