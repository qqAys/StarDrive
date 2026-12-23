from pathlib import Path

from nicegui import ui, app

from app.config import settings
from app.core.i18n import _
from app.models.file_download_model import FileDownloadInfo
from app.models.upload_link import UploadLink
from app.schemas.file_schema import FileType
from app.ui.components.base import BaseLayout, auth_card, auth_logo
from app.ui.components.notify import notify


async def render_share_access_page(
    share_info: FileDownloadInfo | UploadLink,
    share_by: str | None = None,
):
    if isinstance(share_info, UploadLink):
        title = _("Upload files and folders")
        name = Path(share_info.path).name
        access_key = f"collect:{share_info.id}:access"
    else:
        item_type = _("Folder") if share_info.type == FileType.DIR else _("File")
        title = _("Access shared {item_type}").format(item_type=item_type.lower())
        name = share_info.name
        access_key = f"share:{share_info.id}:access"

    async with BaseLayout().render(
        header=False,
        footer=True,
        args={"from_login_page": True},
    ):

        async def verify_access_code():
            code = (access_code.value or "").strip()
            if not code:
                notify.warning(_("Access code is required"))
                return

            if code != share_info.access_code:
                notify.error(_("Invalid access code"))
                access_code.value = ""
                return

            notify.success(_("Access granted"))
            app.storage.user[access_key] = True

            ui.timer(
                settings.NICEGUI_TIMER_INTERVAL,
                lambda: ui.navigate.to(ui.context.client.request.url.path),
                once=True,
            )

        with auth_card():
            # Logo
            auth_logo()

            # Title
            ui.label(title).classes("text-2xl font-bold")

            # Subtitle
            ui.label(_("Enter the access code to continue")).classes(
                "stardrive-auth-description text-sm text-gray-500 text-center mb-4"
            )

            # Share info (lightweight)
            with ui.column().classes(
                "stardrive-auth-description w-full text-xs text-gray-500 mb-4 gap-1 break-all"
            ):
                ui.label(_("Name: {name}").format(name=name))

                if not share_info.anonymous and share_info.user_id and share_by:
                    ui.label(_("Shared by {user}").format(user=share_by))

                ui.label(
                    _("Never expires")
                    if share_info.expires_at is None
                    else _("Expires at {time}").format(
                        time=share_info.expires_at_utc.strftime("%Y-%m-%d %H:%M:%S %Z")
                    )
                )

            # Access code input
            access_code = (
                ui.input(
                    _("Access code"),
                )
                .on("keyup.enter", verify_access_code)
                .classes("w-full")
                .props(
                    "autofocus dense outlined input-class=sd-access-code autocomplete=one-time-code"
                )
            )

            with access_code.add_slot("prepend"):
                ui.icon("key")

            # Continue button
            ui.button(
                _("Continue"),
                on_click=verify_access_code,
            ).classes("w-full mt-6 py-2")
