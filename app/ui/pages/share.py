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
from app.schemas.file_schema import FileMetadata, DirMetadata, FileSource, FileType
from app.services.download_service import verify_download_token
from app.services.file_service import (
    create_user_storage_manager,
    get_file_icon,
    record_share_open,
    generate_download_url,
)
from app.services.share_preview import SharePreview, admitted_share
from app.services.storage_config_service import storage_config
from app.storage.base import StorageError
from app.ui.components.base import BaseLayout
from app.ui.components.dialog import ConfirmDialog, FileBrowserDialog
from app.ui.components.media_preview import MediaDialog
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
            _(
                "The link may have expired, reached its open limit, or been disabled or removed."
            ),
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

    profile = storage_config.current_profile
    try:
        file_manager = create_user_storage_manager(validated_data.user_id)
        ui.context.client.on_delete(file_manager.close)
        file_info: FileMetadata | DirMetadata = await asyncio.to_thread(
            file_manager.get_file_metadata, validated_data.path
        )
    except (OSError, StorageError):
        return unavailable()
    if (
        profile is not storage_config.current_profile
        or file_info.type != validated_data.type
        or not await record_share_open(validated_data.id)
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
            if await admitted_share(validated_data, profile):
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
                    file_manager, file_path, still_active, show_preview, download
                ).open()

        current_preview: MediaDialog | None = None

        def close_preview():
            if current_preview:
                current_preview.dialog.close()

        ui.context.client.on_delete(close_preview)

        async def show_preview(paths: list[Path], index: int):
            nonlocal current_preview
            if current_preview:
                return
            while 0 <= index < len(paths):
                path = paths[index]
                target = SharePreview(
                    validated_data,
                    request.session["id"],
                    profile,
                    file_manager,
                    str(path),
                )
                if not await target.authorized():
                    notify.error(_("This share link is no longer available"))
                    return
                if current_preview:
                    return
                preview = MediaDialog(file_manager, path, shared=target)
                current_preview = preview
                preview.position = (index, len(paths))
                preview.authorize = target.authorized
                try:
                    result = await preview.open()
                finally:
                    target.revoke()
                    preview.dispose()
                    current_preview = None
                if result == "download":
                    if await still_active():
                        await download(path)
                    return
                if result == "previous":
                    index -= 1
                elif result == "next":
                    index += 1
                elif result != "retry":
                    return

        async def download(path: Path):
            """Prompt confirmation and initiate download for file or folder."""
            folder = path == file_path and file_info.is_dir
            if path != file_path:
                confirm = await ConfirmDialog(
                    _("Confirm Download"),
                    _("Are you sure you want to download **`{name}`**?").format(
                        name=path.name
                    ),
                ).open()
            elif folder:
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
                target_path=str(path),
                name=path.name,
                type_=FileType.DIR if folder else FileType.FILE,
                source=FileSource.DOWNLOAD,
                share_id=validated_data.id,
                base_path=validated_data.path,
            )
            if download_url:
                ui.navigate.to(download_url)
            else:
                notify.error(_("This share link is no longer available"))

        icon = get_file_icon(file_info.type, file_info.extension)

        with ui.card().classes("sd-share w-full mx-auto max-w-2xl"):
            with ui.row(wrap=False).classes("w-full items-center gap-3"):
                ui.icon(icon).classes("text-4xl text-primary shrink-0")
                ui.label(file_info.name).classes("text-xl font-bold break-all min-w-0")

            with ui.column().classes("w-full gap-2"):
                _kv(_("Size"), size_value)
                if share_by:
                    _kv(_("Shared by"), share_by)
                _kv(
                    _("Expires on"),
                    (
                        datetime_to_human_readable(validated_data.expires_at_utc)
                        if validated_data.expires_at
                        else _("Never expires")
                    ),
                )

            with ui.row().classes("w-full gap-2"):
                if file_info.is_dir:
                    ui.button(
                        _("Browse"), icon="folder_open", on_click=on_browse_button_click
                    ).props("outline").classes("grow")
                else:
                    ui.button(
                        _("Preview file"),
                        icon="visibility",
                        on_click=lambda: show_preview([file_path], 0),
                    ).props("outline").classes("grow")
                ui.button(
                    _("Download"), icon="download", on_click=lambda: download(file_path)
                ).classes("grow")

            ui.separator()
            with (
                ui.expansion(_("Details"), icon="info_outline")
                .props("dense")
                .classes("w-full")
            ):
                _kv(_("Type"), _("Folder") if file_info.is_dir else _("File"))
                if isinstance(file_info, DirMetadata):
                    _kv(_("Direct children"), str(file_info.num_children))
                else:
                    _kv(_("Extension"), file_info.extension or "-")
                for label, stamp in (
                    (_("Created"), file_info.created_at),
                    (_("Modified"), file_info.modified_at),
                    (_("Last accessed"), file_info.accessed_at),
                    (_("Status updated"), file_info.status_changed_at),
                ):
                    if stamp:
                        _kv(label, timestamp_to_human_readable(stamp))
                if share_by:
                    _kv(_("Share ID"), validated_data.id)
                    _kv(
                        _("Shared on"),
                        datetime_to_human_readable(validated_data.created_at_utc),
                    )

    return None
