from nicegui import ui
from sqlalchemy.exc import SQLAlchemyError

from app.core.i18n import _
from app.services.admin_link_service import (
    ManagedLink,
    delete_link,
    list_links,
    toggle_link,
)
from app.services.file_service import SHARES_PER_PAGE
from app.services.user_service import get_user_timezone
from app.ui.components.dialog import Dialog
from app.ui.components.notify import notify
from app.utils.time import datetime_to_human_readable, ensure_utc


class LinkManagement:
    """Load on entry. Only send display fields and ordinary button events to NiceGUI."""

    def __init__(self, user_manager):
        self.user_manager = user_manager
        self.page = 1
        self.revision = 0
        self.statuses = {
            "all": _("All statuses"),
            "enabled": _("Enabled"),
            "disabled": _("Disabled"),
            "expired": _("Expired"),
            "exhausted": _("Limit reached"),
            "unavailable": _("Unavailable"),
            "other": _("Other storage profile"),
        }
        ui.label(_("Link management")).classes("text-2xl font-bold")
        with (
            ui.tabs(value="share")
            .props("dense no-caps align=left")
            .classes("w-full") as self.tabs
        ):
            ui.tab("share", _("Share links"))
            ui.tab("upload", _("Upload links"))
        with ui.row().classes("w-full items-center gap-2"):
            self.query = (
                ui.input(_("Creator email, file name or path"))
                .props("outlined clearable dense")
                .classes("grow w-full sm:w-64")
            )
            self.status = (
                ui.select(self.status_options(), label=_("Status"), value="all")
                .props("outlined dense")
                .classes("grow sm:grow-0 w-48 max-w-full")
            )
            ui.button(_("Search"), icon="search", on_click=self.search).props(
                "outline no-caps"
            )
            refresh = ui.button(icon="refresh", on_click=self.refresh).props(
                "flat round"
            )
            refresh.props["aria-label"] = _("Refresh")
            refresh.tooltip(_("Refresh"))
        self.results = ui.column().classes("w-full gap-3")
        self.tabs.on_value_change(self.switch_tab)
        self.query.on("keyup.enter", self.search).on("clear", self.search)
        self.status.on_value_change(self.search)

    def status_options(self):
        return {
            key: name
            for key, name in self.statuses.items()
            if key != "other" or self.tabs.value == "upload"
        }

    async def switch_tab(self):
        reset = self.status.value != "all"
        self.status.set_options(self.status_options(), value="all")
        if not reset:  # Otherwise the status change already triggers search.
            await self.search()

    async def search(self):
        self.page = 1
        await self.refresh()

    async def change_page(self, event):
        self.page = event.value
        await self.refresh()

    def clear(self):
        self.revision += 1
        self.results.clear()

    def denied(self):
        with self.results:
            self.clear()
            notify.error(_("You don’t have access to this page."))

    async def refresh(self):
        # Refresh removes the triggering row or pager. Keep a live NiceGUI slot
        # for session access and error notifications throughout the callback.
        with self.results:
            await self._load()

    async def _load(self):
        self.clear()
        revision = self.revision
        upload = self.tabs.value == "upload"
        try:
            links, total, page = await list_links(
                await self.user_manager.current_user(),
                upload=upload,
                search=(self.query.value or "").strip(),
                status=self.status.value,
                page=self.page,
            )
        except PermissionError:
            self.denied()
            return
        except SQLAlchemyError:
            notify.error(_("Could not load links. Refresh to try again."))
            return
        if revision != self.revision or self.results.is_deleted:
            return
        self.page = page
        pages = (total + SHARES_PER_PAGE - 1) // SHARES_PER_PAGE
        with self.results:
            with ui.row().classes("w-full items-center justify-between"):
                ui.label(
                    (
                        _("Upload links ({count})")
                        if upload
                        else _("Share links ({count})")
                    ).format(count=total)
                ).classes("font-semibold")
                if pages > 1:
                    ui.pagination(
                        1, pages, value=page, on_change=self.change_page
                    ).props("max-pages=5")
            if not links:
                ui.label(
                    _("No upload links found.")
                    if upload
                    else _("No share links found.")
                ).classes("sd-count")
            for link in links:
                self.render_link(link)

    def render_link(self, link: ManagedLink):
        timezone = get_user_timezone()
        with ui.card().props("flat bordered").classes("sd-share-record w-full gap-2"):
            with ui.row().classes("w-full items-center justify-between gap-2"):
                ui.label(link.path).classes("font-semibold break-all")
                ui.badge(
                    self.statuses[link.status],
                    color="positive" if link.status == "enabled" else "grey",
                )
            ui.label(link.email).classes("break-all text-sm")
            with ui.row().classes("w-full items-center gap-3 text-xs"):
                ui.label(
                    _("Opens: {count} / {limit}").format(
                        count=link.open_count,
                        limit=(
                            link.max_opens
                            if link.max_opens is not None
                            else _("Unlimited")
                        ),
                    )
                )
                ui.label(
                    _("Created")
                    + " "
                    + datetime_to_human_readable(ensure_utc(link.created_at), timezone)
                )
                ui.label(
                    _("Never expires")
                    if link.expires_at is None
                    else _("Expires at {time}").format(
                        time=datetime_to_human_readable(
                            ensure_utc(link.expires_at), timezone
                        )
                    )
                )
            with ui.row().classes("sd-share-actions w-full justify-end gap-2"):
                ui.button(
                    _("Disable") if link.enabled else _("Enable"),
                    icon="pause" if link.enabled else "play_arrow",
                    on_click=lambda: self.change(link, remove=False),
                ).props("flat dense no-caps")
                ui.button(
                    _("Delete"),
                    icon="delete",
                    color="negative",
                    on_click=lambda: self.change(link, remove=True),
                ).props("flat dense no-caps")

    async def change(self, link: ManagedLink, *, remove: bool):
        # A concurrent refresh can remove the original button while a write awaits.
        with self.results:
            await self._change(link, remove=remove)

    async def _change(self, link: ManagedLink, *, remove: bool):
        try:
            if remove:
                actor = await self.user_manager.current_user()
                if not actor or not actor.is_superuser:
                    self.denied()
                    return
                if not await _confirm_delete(link):
                    return
            action = delete_link if remove else toggle_link
            changed = await action(await self.user_manager.current_user(), link)
        except PermissionError:
            self.denied()
            return
        except SQLAlchemyError:
            notify.error(
                _("Could not update the link. Check its status and try again.")
            )
        else:
            if not changed:
                notify.warning(_("This link has changed or was deleted."))
            elif remove:
                notify.success(
                    _("Upload link deleted") if link.upload else _("Share link deleted")
                )
            else:
                notify.success(
                    _("Link disabled.") if link.enabled else _("Link enabled.")
                )
        await self.refresh()


async def _confirm_delete(link: ManagedLink):
    # Keep owner-supplied paths as plain text, including Markdown punctuation.
    dialog = Dialog()
    with dialog.dialog, ui.card().classes("w-full max-w-md"):
        ui.label(_("Confirm Delete")).classes(dialog.title_class)
        ui.label(_("Upload link") if link.upload else _("Share link")).classes(
            "font-semibold"
        )
        ui.label(link.email).classes("break-all")
        ui.label(link.path).classes("break-all")
        ui.label(
            _("Created")
            + " "
            + datetime_to_human_readable(
                ensure_utc(link.created_at), get_user_timezone()
            )
        ).classes("text-sm")
        ui.label(
            _("Delete this upload link? Files already received will be kept.")
            if link.upload
            else _(
                "This also revokes associated downloads. The original files will be kept."
            )
        )
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(_("Cancel"), on_click=lambda: dialog.dialog.submit(False)).props(
                "flat autofocus"
            )
            ui.button(
                _("Confirm"),
                color="negative",
                on_click=lambda: dialog.dialog.submit(True),
            )
    return await dialog.open()
