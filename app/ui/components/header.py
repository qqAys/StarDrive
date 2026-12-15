from typing import Optional

from nicegui import ui

from app import globals
from app.config import settings
from app.core.i18n import _
from app.models.user_model import User
from app.ui.components import max_w
from app.ui.components.fake_button import nav_button
from app.ui.theme import theme


class Header:
    def __init__(self):
        self.user_manager = globals.get_user_manager()
        self.header = ui.header
        self.user: Optional[User] = None

    async def render(self, title: Optional[str] = None, *args, **kwargs):
        page_title = f"{title} | {settings.APP_NAME}" if title else settings.APP_NAME
        ui.page_title(page_title)
        current_path = ui.context.client.page.path

        self.user = await self.user_manager.current_user()

        active_theme = theme()
        logo = (
            f"{active_theme.brand_assets}/header-logo.svg"
            if active_theme.brand_assets
            else active_theme.logo_url()
        )
        with self.header().classes("sd-header"):
            with ui.row(wrap=False).classes("sd-nav w-full items-center" + max_w):
                with ui.link(target="/home/").classes("sd-brand"):
                    ui.image(logo).props('alt=""').classes(
                        "w-8 h-8 shrink-0 rounded-lg"
                    )
                    ui.label(settings.APP_NAME).classes("truncate")
                ui.space()
                if self.user:
                    nav_button(
                        _("My files"),
                        icon="folder_open",
                        link="/home",
                        current_path=current_path,
                    )
                    if self.user.is_superuser:
                        nav_button(
                            _("Console"),
                            icon="dashboard",
                            link="/console",
                            current_path=current_path,
                        )
                    nav_button(
                        _("Account"),
                        icon="account_circle",
                        link="/account",
                        current_path=current_path,
                    )
                else:
                    nav_button(
                        _("Login"),
                        icon="login",
                        link="/login",
                        current_path=current_path,
                    )

    def get_user(self) -> Optional[User]:
        return self.user
