import asyncio
from pathlib import Path
from typing import Annotated, Callable

from fastapi import Depends
from nicegui import ui, app, APIRouter
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app.core.i18n import _
from app.crud.user_crud import UserCRUD
from app.models.file_download_model import FileDownloadInfo
from app.schemas.file_schema import FileMetadata, DirMetadata, FileSource
from app.services.download_service import verify_download_token
from app.services.file_service import (
    create_user_storage_manager,
    get_file_icon,
    get_download_info,
    record_share_open,
    generate_download_url,
)
from app.storage.base import StorageError
from app.ui.components.base import BaseLayout
from app.ui.components.dialog import ConfirmDialog, FileBrowserDialog
from app.ui.components.notify import notify
from app.ui.pages.error_page import render_404
from app.ui.pages.share_access import render_share_access_page
from app.utils.size import bytes_to_human_readable
from app.utils.time import timestamp_to_human_readable, datetime_to_human_readable

this_page_routes = "/share"


@app.get(this_page_routes)
def browser_index():
    """Redirect the base share route to its index page."""
    return RedirectResponse(f"{this_page_routes}/")


router = APIRouter(prefix=this_page_routes)


@router.page("/{jwt_token}")
async def index(
    validated_data: Annotated[FileDownloadInfo, Depends(verify_download_token)],
    request: Request,
):
    """
    Render a shared file or folder page based on a verified JWT token.

    If the token is invalid or the shared item no longer exists, show a 404 error.
    If an access code is required and hasn't been entered, redirect to the access prompt.
    Otherwise, display metadata and download/browse options for the shared item.
    """

    def unavailable():
        render_404(
            request.state.request_uuid,
            _("This share link is no longer available"),
            _("It may have expired or the item was removed."),
            back_button=False,
        )

    if (
        not validated_data
        or not validated_data.active_share
        or validated_data.exhausted
    ):
        return unavailable()

    from app import globals

    user_manager = globals.get_user_manager()

    async def get_share_by_user():
        """Retrieve the email of the user who created the share."""
        async with user_manager.db_context() as session:
            user = await UserCRUD.get_by_id(session, validated_data.user_id)
            return user.email if user else _("Unknown")

    share_by = None if validated_data.anonymous else await get_share_by_user()

    access_key = f"share:{validated_data.id}:access"
    if validated_data.access_code and not app.storage.user.pop(access_key, False):
        return await render_share_access_page(validated_data, share_by)

    try:
        file_manager = create_user_storage_manager(validated_data.user_id)
        file_info: FileMetadata | DirMetadata = await asyncio.to_thread(
            file_manager.get_file_metadata, validated_data.path
        )
    except (OSError, StorageError):
        return unavailable()
    if file_info.type != validated_data.type or not await record_share_open(
        validated_data.id
    ):
        return unavailable()

    async with BaseLayout().render(
        header=True,
        footer=True,
        args={"title": _("Share")},
    ):
        size_ui = {"label": None, "btn": None}

        file_path = Path(file_info.path)

        async def still_active():
            latest = await get_download_info(validated_data.id)
            if latest and latest.active_share:
                return True
            notify.error(_("This share link is no longer available"))
            return False

        def _kv(label: str, value: str | Callable[[], ui.element]):
            """Helper to render a key-value row in the metadata section."""
            with ui.row(wrap=False).classes(
                "w-full justify-between items-center text-sm"
            ):
                ui.label(label).classes("text-gray-500 dark:text-gray-400")
                if callable(value):
                    value()
                else:
                    ui.label(value).classes("font-medium text-right min-w-0 break-all")

        def size_value():
            """Render the file/folder size with optional calculation button for directories."""
            with ui.row().classes("items-center gap-2 min-h-[24px]"):
                size_text = bytes_to_human_readable(file_info.size or 0)
                size_ui["label"] = ui.label(size_text).classes("font-medium")

                if isinstance(file_info, DirMetadata):
                    size_ui["btn"] = (
                        ui.button(
                            icon="calculate",
                            on_click=calculate_dir_size,
                        )
                        .props("flat dense size=sm")
                        .tooltip(_("Calculate size"))
                    )

                    if file_info.num_children == 0:
                        size_ui["btn"].disable()
                        size_ui["label"].text = _("Empty folder")

        async def calculate_dir_size():
            """Recursively compute and display the total size of a directory."""
            label = size_ui.get("label")
            btn = size_ui.get("btn")
            if not label or not btn or not await still_active():
                return

            label.text = _("Calculating…")
            btn.disable()
            try:
                total_size = await file_manager.get_directory_size(file_info.path)
                label.text = bytes_to_human_readable(total_size)
            finally:
                btn.enable()

        async def on_browse_button_click():
            """Open a file browser dialog for shared directories."""
            if await still_active():
                await FileBrowserDialog(
                    file_manager, file_path, validated_data.id, still_active
                ).open()

        async def on_download_button_click():
            """Prompt confirmation and initiate download for file or folder."""
            if file_info.is_dir:
                confirm = await ConfirmDialog(
                    _("Download folder"),
                    _(
                        "The folder will be compressed into a single archive before download."
                    )
                    + _(" Continue downloading **{name}**?").format(
                        name=file_info.name
                    ),
                ).open()
            else:
                confirm = await ConfirmDialog(
                    _("Download file"),
                    _("Continue downloading **{name}**?").format(name=file_info.name),
                ).open()

            if not confirm or not await still_active():
                return

            download_url = await generate_download_url(
                target_path=file_info.path,
                name=file_info.name,
                type_=file_info.type,
                source=FileSource.DOWNLOAD,
                share_id=validated_data.id,
                base_path=validated_data.path,
            )
            if download_url:
                ui.navigate.to(download_url)
            else:
                notify.error(_("This share link is no longer available"))

        icon = get_file_icon(file_info.type, file_info.extension)

        with ui.card().classes("sd-share w-full mx-auto max-w-3xl"):
            # Header: icon + filename
            with ui.row().classes("items-center gap-3"):
                ui.icon(icon).classes("text-4xl text-primary")
                ui.label(file_info.name).classes("text-xl font-bold break-all")

            ui.separator()

            # Basic info
            with ui.column().classes("w-full gap-2"):
                _kv(_("Type"), _(file_info.type.value))
                _kv(_("Size"), size_value)
                _kv(_("Extension"), file_info.extension or "-")

            ui.separator()

            # Timestamps
            with ui.column().classes("w-full gap-2"):
                _kv(_("Created"), timestamp_to_human_readable(file_info.created_at))
                _kv(_("Modified"), timestamp_to_human_readable(file_info.modified_at))
                _kv(
                    _("Last accessed"),
                    timestamp_to_human_readable(file_info.accessed_at),
                )
                _kv(
                    _("Status updated"),
                    timestamp_to_human_readable(file_info.status_changed_at),
                )

            # Directory-specific info
            if isinstance(file_info, DirMetadata):
                ui.separator()
                with ui.column().classes("w-full gap-2"):
                    _kv(_("Direct children"), str(file_info.num_children))

            ui.separator()

            # Share metadata
            with ui.column().classes("w-full gap-2"):
                if share_by:
                    _kv(_("Shared by"), share_by)
                    _kv(_("Share ID"), validated_data.id)
                    _kv(
                        _("Shared on"),
                        datetime_to_human_readable(validated_data.created_at_utc),
                    )
                _kv(
                    _("Expires on"),
                    (
                        datetime_to_human_readable(validated_data.expires_at_utc)
                        if validated_data.expires_at
                        else _("Never expires")
                    ),
                )

            ui.separator()

            # Action buttons
            with ui.row().classes("w-full justify-end gap-2"):
                if file_info.is_dir:
                    ui.button(
                        _("Browse"), icon="folder_open", on_click=on_browse_button_click
                    )
                ui.button(
                    _("Download"), icon="download", on_click=on_download_button_click
                )

    return None
