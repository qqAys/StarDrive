from nicegui import ui

from app.config import settings
from app.ui.components import max_w
from app.ui.components.link import link
from app.ui.theme import theme


class Footer:

    def __init__(self):
        self.footer = ui.footer

        self.content_container = None

    @staticmethod
    def app_info():
        with ui.row().classes(
            "stardrive-footer-info w-full h-full flex justify-end items-center gap-4 text-xs"
        ):
            ui.label(f"{settings.APP_NAME} v{settings.APP_VERSION}").classes(
                f"text-[{theme().text_muted}] font-medium"
            )
            link(settings.APP_GITHUB_URL, text="GitHub", _blank=True)

    def render(self, from_login_page: bool = False, *args, **kwargs):
        with self.footer().classes(
            "sd-footer" + (" bg-transparent" if from_login_page else "")
        ):
            with ui.row(wrap=False).classes("items-center w-full" + max_w):
                self.content_container = ui.element().classes(
                    "stardrive-footer-shortcuts"
                )
                self.app_info()

    def inject(self):
        return self.content_container
