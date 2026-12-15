from contextlib import asynccontextmanager

from nicegui import ui

from app.config import settings
from app.core.i18n import _
from app.services.user_service import UserManager
from app.ui.components import max_w
from app.ui.components.dialog import ConfirmDialog
from app.ui.components.footer import Footer
from app.ui.components.header import Header
from app.ui.components.notify import notify
from app.ui.theme import apply_page_theme, theme


class BaseLayout:
    """
    Base layout class for the application UI.

    This class sets up global UI configurations such as theme colors and favicon,
    and provides a reusable rendering context that optionally includes a header and footer.
    """

    def __init__(self):
        apply_page_theme()

        if settings.USE_MISANS:
            ui.add_head_html(
                f"""
    <link rel="preconnect" href="https://cdn.jsdelivr.net" crossorigin>
    <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/misans@4.0.0/lib/Normal/MiSans-Regular.min.css">
    <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/misans@4.0.0/lib/Normal/MiSans-Medium.min.css">
    <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/misans@4.0.0/lib/Normal/MiSans-Bold.min.css">
    <style>
    :root {{
        --main-font: 'MiSans', -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
    }}

    html, body, .q-app {{
        font-family: var(--main-font);
        -webkit-font-smoothing: antialiased;
        -moz-osx-font-smoothing: grayscale;
        text-rendering: optimizeLegibility;
        line-height: 1.6;
        letter-spacing: 0.01em;
    }}

    [lang="zh"] {{
        word-break: break-all;
    }}
    </style>
            """
            )

        self.header_component = Header()
        self.footer_component = Footer()

    @asynccontextmanager
    async def render(
        self, header: bool = False, footer: bool = False, args: dict = None
    ):
        """
        Asynchronous context manager to render the base layout with optional header and footer.

        Args:
            header (bool): Whether to render the header component.
            footer (bool): Whether to render the footer component.
            args (dict): Optional arguments passed to the header and footer render methods.

        Yields:
            tuple: A tuple containing the rendered header and footer components (or None if not rendered).
        """
        if args is None:
            args = {}

        header_el, footer_el = None, None

        if header:
            await self.header_component.render(**args)
            header_el = self.header_component

        if footer:
            self.footer_component.render(**args)
            footer_el = self.footer_component

        layout = "sd-workspace" if header else "sd-auth"
        with ui.element("div").classes(f"w-full {layout}" + max_w):
            yield header_el, footer_el


def auth_card():
    return ui.card(align_items="center").props("flat").classes("stardrive-auth-card")


def auth_logo():
    ui.image(theme().logo_url()).props('alt=""').classes(
        "stardrive-auth-logo w-15 h-15"
    )


async def logout(user: UserManager):
    confirmed = await ConfirmDialog(
        title=_("Logout"),
        message=_("Are you sure you want to logout?"),
        warning=True,
    ).open()

    if not confirmed:
        return

    if await user.logout():
        notify.success(_("Logged out"))
        ui.timer(
            settings.NICEGUI_TIMER_INTERVAL,
            lambda: ui.navigate.to("/login"),
            once=True,
        )
    else:
        notify.error(_("Logout failed"))
