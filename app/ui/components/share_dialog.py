from datetime import datetime, timedelta, timezone
from typing import Callable

from nicegui import ui
from sqlalchemy.exc import SQLAlchemyError

from app.core.i18n import _
from app.models.file_download_model import FileDownloadInfo
from app.models.user_model import User
from app.schemas.file_schema import FileSource, FileMetadata, DirMetadata
from app.security.access_code import generate_access_code
from app.services.file_service import (
    SHARES_PER_PAGE,
    StorageManager,
    invalid_share_ids,
    delete_share_links,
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
        *,
        manager: StorageManager | None = None,
    ):
        super().__init__()
        self.current_user = current_user
        self.authorize = authorize
        self.metadata = metadata
        self.manager = manager
        self.page = 1
        self.total = 0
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
        self.total = total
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
            if not links:
                ui.label(_("No share links found.")).classes("sd-count")
            for link in links:
                self.render_link(link)

    async def change_page(self, event):
        self.page = event.value
        await self.refresh()

    async def clear_invalid(self, event):
        button = event.sender
        if not button.enabled or self.metadata or not self.manager:
            return
        button.disable()
        try:
            if not await self.authorize():
                return
            ids, incomplete = await invalid_share_ids(self.current_user, self.manager)
            if self.dialog.is_deleted or not await self.authorize():
                return
            if incomplete:
                notify.warning(_("Could not check some files. Their links were kept."))
            if not ids:
                if not incomplete:
                    notify.info(_("No invalid links found."))
                return
            if not await ConfirmDialog(
                _("Clear invalid links"),
                _(
                    "Delete {count} expired, exhausted or invalid links across all pages? This also revokes their downloads."
                ).format(count=len(ids)),
                warning=True,
            ).open():
                return
            if self.dialog.is_deleted or not await self.authorize():
                return
            count = await delete_share_links(self.current_user, ids)
            notify.success(_("Cleared {count} share links.").format(count=count))
            await self.refresh()
        except SQLAlchemyError:
            notify.error(_("Could not clear share links. Please retry."))
        finally:
            if not button.is_deleted:
                button.enable()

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
                with self.dialog:
                    await set_share_enabled(
                        self.current_user, link.id, not link.enabled
                    )
                    await self.refresh()

        expired = link.expired
        available = link.active_share and not link.exhausted
        with ui.card().props("flat bordered").classes("sd-share-record w-full gap-2"):
            if not self.metadata:
                ui.label(link.path).classes("font-semibold break-all")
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
                    ui.icon("key").classes("sd-muted")
                    ui.label(_("Access code")).classes("sd-count")
                    ui.label(link.access_code).classes("sd-access-code select-all")
                    copy_button = ui.button(
                        icon="content_copy", on_click=copy_code
                    ).props("flat dense round")
                    copy_button.tooltip(_("Copy access code"))
                    copy_button.props["aria-label"] = _("Copy access code")
                else:
                    ui.icon("public").classes("sd-muted")
                    ui.label(_("Public Access")).classes("sd-count")
            with ui.row().classes("sd-share-actions w-full justify-end gap-2"):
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
                ).props("flat dense").set_enabled(not expired and not link.exhausted)
                ui.button(
                    _("Delete"),
                    icon="delete",
                    color="negative",
                    on_click=lambda: self.remove(link),
                ).props("flat dense")

    async def open(self):
        with self.dialog, ui.card().classes("sd-share-dialog w-full"):
            with ui.row(wrap=False).classes("w-full items-center"):
                title = (
                    _("Share {file}").format(file=self.metadata.name)
                    if self.metadata
                    else _("Share history")
                )
                ui.label(title).classes("text-lg font-bold break-all flex-1")
                reload = ui.button(icon="refresh", on_click=self.refresh).props(
                    "flat dense round"
                )
                reload.tooltip(_("Refresh"))
                reload.props["aria-label"] = _("Refresh")
                ui.button(icon="close", on_click=self.dialog.close).props(
                    "flat dense round"
                ).props["aria-label"] = _("Close")
            if self.metadata:
                with (
                    ui.tabs()
                    .props("dense no-caps align=left")
                    .classes("w-full") as self.tabs
                ):
                    ui.tab("create", _("New link"))
                    ui.tab("links", _("Share links"))
                with ui.column().classes("w-full gap-3") as form:
                    self.render_form()
                form.bind_visibility_from(
                    self.tabs, "value", lambda value: value == "create"
                )
            else:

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
                ui.button(
                    _("Clear invalid links"),
                    icon="cleaning_services",
                    on_click=self.clear_invalid,
                ).props("flat dense no-caps").classes("self-end")
            self.results = ui.column().classes("w-full gap-3")
            await self.refresh()
            if self.metadata:
                self.tabs.value = "links" if self.total else "create"
                self.results.bind_visibility_from(
                    self.tabs, "value", lambda value: value == "links"
                )
                reload.bind_visibility_from(
                    self.tabs, "value", lambda value: value == "links"
                )
        return await super().open()

    def render_form(self):
        tomorrow = datetime.now(self.timezone) + timedelta(days=1)
        ui.label(_("Validity")).classes("font-semibold")
        expiry = (
            ui.toggle(
                {
                    "days": _("Days"),
                    "date": _("Date and time"),
                    "never": _("Never expires"),
                },
                value="days",
            )
            .props("spread unelevated")
            .classes("w-full")
        )
        days = (
            ui.number(_("Expire days"), value=1, min=1, max=365, step=1)
            .props("outlined dense")
            .classes("w-full")
        )
        days.bind_visibility_from(expiry, "value", lambda v: v == "days")
        with ui.row().classes("w-full gap-2") as picker:
            date_input = (
                ui.date_input(_("Expire date"), value=tomorrow.strftime("%Y-%m-%d"))
                .props("outlined dense")
                .classes("w-full sm:flex-1")
            )
            time_input = (
                ui.time_input(_("Expire time"), value=tomorrow.strftime("%H:%M"))
                .props("outlined dense")
                .classes("w-full sm:flex-1")
            )
        picker.bind_visibility_from(expiry, "value", lambda v: v == "date")

        ui.label(_("Open limit")).classes("font-semibold")
        mode = (
            ui.toggle(
                {
                    "unlimited": _("Unlimited"),
                    "once": _("One time"),
                    "custom": _("Custom"),
                },
                value="unlimited",
            )
            .props("spread unelevated")
            .classes("w-full")
        )
        limit = (
            ui.number(_("Maximum opens"), min=1, value=2, step=1)
            .props("outlined dense")
            .classes("w-full")
        )
        limit.bind_visibility_from(mode, "value", lambda value: value == "custom")
        ui.label(
            _(
                "Opening or refreshing the page counts once. Browsing and downloading do not count."
            )
        ).classes("sd-count").bind_visibility_from(
            mode, "value", lambda v: v != "unlimited"
        )
        ui.separator()
        with ui.row().classes("w-full gap-2 items-center justify-between"):
            access = ui.switch(_("Require access code"))
            anonymous = ui.switch(_("Anonymous share"))
        ui.label(_("Visitors will not see your email address.")).classes(
            "sd-count"
        ).bind_visibility_from(anonymous, "value")

        async def copy_code():
            if await self.authorize():
                await copy_to_clipboard(code.value, _("Access code copied."))

        code = (
            ui.input(_("Access code"))
            .props("readonly dense outlined input-class=sd-access-code")
            .classes("w-full")
        )
        code.bind_visibility_from(access, "value")
        access.on_value_change(
            lambda e: code.set_value(generate_access_code() if e.value else "")
        )
        with code.add_slot("prepend"):
            ui.icon("key")
        with code.add_slot("append"):
            for icon, title, action in (
                (
                    "refresh",
                    _("Regenerate"),
                    lambda: code.set_value(generate_access_code()),
                ),
                ("content_copy", _("Copy"), copy_code),
            ):
                button = ui.button(icon=icon, on_click=action).props("flat round dense")
                button.tooltip(title)
                button.props["aria-label"] = title

        async def on_confirm():
            if not create.enabled:
                return
            create.disable()
            try:
                if await self.authorize():
                    await submit()
            except SQLAlchemyError:
                notify.error(_("Could not save the share link. Refresh and try again."))
            finally:
                if not create.is_deleted:
                    create.enable()

        async def submit():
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
            _links, total = await get_user_share_links(
                self.current_user, self.metadata.path
            )
            if total >= 10:
                notify.error(
                    _(
                        "Maximum number of share links reached. Delete some before creating a new one."
                    )
                )
                return
            selected_dt = None
            duration = None
            if expiry.value == "days":
                if (
                    not days.value
                    or not 1 <= days.value <= 365
                    or not float(days.value).is_integer()
                ):
                    notify.warning(_("Enter a whole number from 1 to 365."))
                    return
                duration = int(days.value)
            elif expiry.value == "date":
                try:
                    selected_dt = (
                        datetime.strptime(
                            f"{date_input.value} {time_input.value}", "%Y-%m-%d %H:%M"
                        )
                        .replace(tzinfo=self.timezone)
                        .astimezone(timezone.utc)
                    )
                except ValueError:
                    notify.warning(_("Please select a valid expire time"))
                    return
                if selected_dt <= utc_now():
                    notify.warning(_("Expire date cannot be before now"))
                    return
            if self.dialog.is_deleted or not await self.authorize():
                return
            url = await generate_download_url(
                current_user=self.current_user,
                target_path=self.metadata.path,
                name=self.metadata.name,
                type_=self.metadata.type,
                source=FileSource.SHARE,
                expire_datetime_utc=selected_dt,
                expire_days=duration,
                never_expires=expiry.value == "never",
                access_code=code.value if access.value else None,
                anonymous=anonymous.value,
                max_opens=max_opens,
            )
            if url and not self.dialog.is_deleted:
                await self.refresh()
                if self.dialog.is_deleted:
                    return
                self.tabs.value = "links"
                if access.value:
                    code.set_value(generate_access_code())
                await copy_to_clipboard(url, message=_("Share link copied."))

        with ui.row().classes("w-full justify-end"):
            create = ui.button(_("Create link"), icon="add_link", on_click=on_confirm)
