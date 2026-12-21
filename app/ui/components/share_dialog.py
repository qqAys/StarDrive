from datetime import date, datetime, time, timezone
from typing import Callable

from nicegui import ui

from app.core.i18n import _
from app.models.file_download_model import FileDownloadInfo
from app.models.user_model import User
from app.schemas.file_schema import FileSource, FileMetadata, DirMetadata
from app.security.access_code import generate_access_code
from app.services.file_service import (
    SHARES_PER_PAGE,
    set_share_enabled,
    delete_share_link,
    generate_download_url,
    get_user_share_links,
)
from app.services.user_service import get_user_timezone
from app.ui.components.clipboard import copy_to_clipboard
from app.ui.components.dialog import ConfirmDialog, Dialog
from app.ui.components.notify import notify
from app.utils.time import datetime_to_human_readable, utc_now


class ShareDialog(Dialog):
    """The sidebar and individual files use the same owner controls."""

    def __init__(
        self,
        current_user: User,
        authorize: Callable,
        metadata: FileMetadata | DirMetadata | None = None,
    ):
        super().__init__()
        self.current_user = current_user
        self.authorize = authorize
        self.metadata = metadata
        self.page = 1
        self.search = ""
        self.timezone = get_user_timezone()

    async def refresh(self):
        if self.dialog.is_deleted or not await self.authorize():
            return
        links, total = await get_user_share_links(
            self.current_user,
            self.metadata.path if self.metadata else None,
            search=self.search,
            page=self.page,
        )
        pages = max(1, (total + SHARES_PER_PAGE - 1) // SHARES_PER_PAGE)
        if self.page > pages:
            self.page = pages
            return await self.refresh()
        if self.dialog.is_deleted:
            return
        self.results.clear()
        with self.results:
            with ui.row().classes("w-full items-center justify-between"):
                ui.label(_("{count} sharing links").format(count=total)).classes(
                    "font-semibold"
                )
                if pages > 1:
                    ui.pagination(
                        1, pages, value=self.page, on_change=self.change_page
                    ).props("max-pages=5")
            if not links and not self.metadata:
                ui.label(_("No share links found.")).classes("sd-count")
            for link in links:
                self.render_link(link)

    async def change_page(self, event):
        self.page = event.value
        await self.refresh()

    async def remove(self, link):
        if not await ConfirmDialog(
            _("Confirm Delete"),
            _("Are you sure you want to delete this share link?"),
            warning=True,
        ).open():
            return
        if self.dialog.is_deleted or not await self.authorize():
            return
        with self.dialog:
            if await delete_share_link(self.current_user, link.id):
                notify.success(_("Share link deleted"))
            await self.refresh()

    def render_link(self, link: FileDownloadInfo):
        async def copy():
            if await self.authorize():
                await copy_to_clipboard(link.url, _("Share link copied to clipboard."))

        async def copy_code():
            if await self.authorize():
                await copy_to_clipboard(link.access_code, _("Access code copied."))

        async def visit():
            if await self.authorize():
                ui.navigate.to(link.url, new_tab=True)

        async def toggle():
            if await self.authorize():
                await set_share_enabled(self.current_user, link.id, not link.enabled)
                await self.refresh()

        expired = link.expired
        available = link.active_share and not link.exhausted
        with ui.card().props("flat bordered").classes("w-full gap-2"):
            if not self.metadata:
                ui.label(link.path).classes("font-medium break-all")
            with ui.row().classes("w-full items-center gap-2 text-xs"):
                if expired:
                    status = _("Expired")
                elif link.exhausted:
                    status = _("Limit reached")
                elif not link.enabled:
                    status = _("Disabled")
                else:
                    status = _("Valid")
                ui.badge(status, color="positive" if available else "grey")
                ui.label(
                    _("Opens: {count}").format(count=link.open_count)
                    if link.max_opens is None
                    else _("Opens: {count} / {limit}").format(
                        count=link.open_count, limit=link.max_opens
                    )
                )
                if link.anonymous:
                    ui.badge(_("Anonymous share"), color="secondary")
                ui.label(
                    _("Shared on")
                    + " "
                    + datetime_to_human_readable(link.created_at_utc, self.timezone)
                )
                ui.label(
                    _("Never expires")
                    if link.expires_at is None
                    else _("Expires at {time}").format(
                        time=datetime_to_human_readable(
                            link.expires_at_utc, self.timezone
                        )
                    )
                )
            ui.input(_("Share link"), value=link.url).props(
                "readonly dense outlined"
            ).classes("w-full")
            with ui.row().classes("w-full items-center gap-2"):
                if link.access_code:
                    ui.label(_("Access code") + " " + link.access_code).classes(
                        "select-all"
                    )
                    ui.button(icon="content_copy", on_click=copy_code).props(
                        "flat dense"
                    ).tooltip(_("Copy"))
                else:
                    ui.label(_("Public Access")).classes("sd-count")
                ui.space()
                ui.button(_("Copy"), icon="content_copy", on_click=copy).props(
                    "flat dense"
                ).set_enabled(bool(link.url))
                ui.button(_("Open"), icon="open_in_new", on_click=visit).props(
                    "flat dense"
                ).set_enabled(bool(link.url) and available)
                ui.button(
                    _("Disable") if link.enabled else _("Enable"),
                    icon="pause" if link.enabled else "play_arrow",
                    on_click=toggle,
                ).props("flat dense").set_enabled(not expired)
                ui.button(
                    _("Delete"),
                    icon="delete",
                    color="negative",
                    on_click=lambda: self.remove(link),
                ).props("flat dense")

    async def open(self):
        with self.dialog, ui.card().classes("w-full").style("max-width: 680px"):
            with ui.row(wrap=False).classes("w-full items-center"):
                title = (
                    _("Share {file}").format(file=self.metadata.name)
                    if self.metadata
                    else _("Share history")
                )
                ui.label(title).classes("text-lg font-bold break-all flex-1")
                ui.button(icon="refresh", on_click=self.refresh).props(
                    "flat dense round"
                ).tooltip(_("Refresh"))
                ui.button(icon="close", on_click=self.dialog.close).props(
                    "flat dense round"
                ).props["aria-label"] = _("Close")
            if not self.metadata:

                async def search():
                    self.search = (query.value or "").strip()
                    self.page = 1
                    await self.refresh()

                query = (
                    ui.input(_("Search by path"))
                    .props("outlined clearable dense")
                    .classes("w-full")
                )
                query.on("keyup.enter", search).on("clear", search)
                with query.add_slot("append"):
                    ui.button(icon="search", on_click=search).props(
                        "flat dense round"
                    ).tooltip(_("Search"))
            self.results = ui.column().classes("w-full gap-2")
            await self.refresh()
            if self.metadata:
                self.render_form()
        return await super().open()

    def render_form(self):
        # Create new share link
        ui.separator()
        ui.label(_("Create new sharing link")).classes("text-base font-bold")
        user_tz = get_user_timezone()
        now_local = datetime.now(user_tz)
        expire_type = ui.toggle(
            {
                "days": _("Expire after days"),
                "date": _("Expire after"),
                "never": _("Never expires"),
            },
            value="days",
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
            datetime_picker.set_visibility(False)

        with ui.row().classes("w-full justify-between") as days_picker:
            days = ui.number(
                _("Expire days"),
                value=1,
                min=1,
                max=365,
                precision=0,
                format="%.0f",
            ).classes("w-full")
            days_picker.set_visibility(True)

        expire_type.on_value_change(
            lambda e: (
                days_picker.set_visibility(e.value == "days"),
                datetime_picker.set_visibility(e.value == "date"),
            )
        )

        mode = ui.toggle(
            {
                "unlimited": _("Unlimited"),
                "once": _("One time"),
                "custom": _("Custom limit"),
            },
            value="unlimited",
        )
        limit = ui.number(_("Maximum opens"), min=1, value=2, step=1).classes("w-full")
        limit.bind_visibility_from(mode, "value", lambda value: value == "custom")
        anonymous = ui.switch(_("Anonymous share"))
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
            max_opens = 1 if mode.value == "once" else None
            if mode.value == "custom":
                if (
                    not limit.value
                    or not 1 <= limit.value <= 2**53 - 1
                    or not float(limit.value).is_integer()
                ):
                    notify.warning(_("Enter a positive whole number."))
                    return
                max_opens = int(limit.value)
            records, total = await get_user_share_links(
                self.current_user, self.metadata.path
            )
            if total >= 10:
                notify.error(
                    _(
                        "Maximum number of share links reached. Delete some before creating a new one."
                    )
                )
                return
            if expire_type.value == "date":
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
                    expire_days=(
                        int(days.value) if expire_type.value == "days" else None
                    ),
                    never_expires=expire_type.value == "never",
                    access_code=access_code,
                    anonymous=anonymous.value,
                    max_opens=max_opens,
                )
                if url and not self.dialog.is_deleted:
                    await self.refresh()
                    await copy_to_clipboard(url, message=_("Share link copied."))
            finally:
                if not create.is_deleted:
                    create.enable()

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(_("Cancel"), on_click=lambda: self.dialog.submit(None)).props(
                "flat"
            )
            create = ui.button(_("Confirm"), on_click=on_confirm)
