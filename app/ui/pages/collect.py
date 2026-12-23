"""An admitted browser page can send files, but cannot list the target."""

import asyncio
from pathlib import Path

from nicegui import APIRouter, app, ui
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app import globals
from app.core.i18n import _
from app.services.file_service import create_user_storage_manager
from app.services.storage_config_service import storage_config
from app.services.upload_link_service import (
    UploadAdmission,
    active_upload_link,
    record_upload_open,
    valid_folder,
)
from app.services.upload_service import UploadDestination, UploadRejected
from app.storage.base import StorageError
from app.ui.components.base import BaseLayout
from app.ui.components.notify import notify
from app.ui.components.upload_queue import UploadQueue
from app.ui.pages.error_page import render_404
from app.ui.pages.share_access import render_share_access_page
from app.utils.time import datetime_to_human_readable

router = APIRouter(prefix="/collect")


@router.page("/{link_id}")
async def index(link_id: str, request: Request):
    def unavailable():
        render_404(
            request.state.request_uuid,
            _("This upload link is no longer available"),
            _(
                "The link may have expired, reached its open limit, or been disabled or removed."
            ),
            back_button=False,
        )

    active = await active_upload_link(link_id)
    if not active:
        return unavailable()
    link, owner = active
    if link.exhausted:
        return unavailable()

    visitor_id = None
    if not link.anonymous:
        visitor = await globals.get_user_manager().current_user()
        if not visitor:
            return RedirectResponse(
                f"/login/?redirect_to=/collect/{link.id}", status_code=303
            )
        visitor_id = visitor.id

    if link.access_code and not app.storage.user.pop(
        f"collect:{link.id}:access", False
    ):
        return await render_share_access_page(link)

    profile = storage_config.current_profile
    directory = Path(link.path)
    try:
        manager = create_user_storage_manager(owner.id)
    except (StorageError, OSError):
        return unavailable()
    ui.context.client.on_delete(manager.close)
    if (
        not await asyncio.to_thread(valid_folder, manager, link.path, link.path)
        or profile is not storage_config.current_profile
        or not await record_upload_open(link)
    ):
        return unavailable()

    admission = UploadAdmission(link.id, request.session["id"], visitor_id)
    destination = UploadDestination(manager, directory, profile, admission=admission)

    async def open_queue():
        try:
            await destination.check_admission(link.path)
        except UploadRejected:
            notify.error(_("This upload link is no longer available"))
            return
        queue.open(directory)

    async with BaseLayout().render(
        header=True, footer=True, args={"title": _("Upload files and folders")}
    ):
        with ui.card().classes("sd-share w-full mx-auto max-w-2xl"):
            with ui.row(wrap=False).classes("w-full items-center gap-3"):
                ui.icon("drive_folder_upload").classes("text-4xl text-primary shrink-0")
                ui.label(directory.name).classes("text-xl font-bold break-all min-w-0")
            ui.label(
                _("You can add files and folders here. Existing files are skipped.")
            ).classes("sd-count")
            ui.label(
                _("Expires at {time}").format(
                    time=datetime_to_human_readable(link.expires_at_utc)
                )
                if link.expires_at
                else _("Never expires")
            ).classes("sd-count")
            queue = UploadQueue(manager, invitation=destination)
            ui.button(
                _("Upload files and folders"), icon="cloud_upload", on_click=open_queue
            ).classes("w-full")
