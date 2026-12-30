import gc
import os

import psutil
from fastapi.requests import Request
from nicegui import APIRouter, Client, app, ui
from starlette.responses import RedirectResponse

from app import globals
from app.config import settings
from app.core.i18n import _
from app.core.paths import STORAGE_DIR
from app.security.guards import require_user
from app.services.storage_config_service import (
    storage_config,
)
from app.storage.builtin import default_provider
from app.ui.components.base import BaseLayout
from app.ui.components.dialog import ConfirmDialog
from app.ui.components.json_edit import style
from app.ui.components.notify import notify
from app.ui.pages.admin.appearance import _render_appearance_section
from app.ui.pages.admin.links import LinkManagement
from app.ui.pages.admin.storage import _render_storage_section
from app.ui.pages.admin.users import _render_user_section
from app.ui.theme import theme

this_page_routes = "/console"


@app.get(this_page_routes)
def browser_index():
    """Redirect the console base route to its index page."""
    return RedirectResponse(f"{this_page_routes}/")


router = APIRouter(prefix=this_page_routes)


def get_process_memory() -> int:
    """Return the current memory usage (in bytes) of the application process."""
    process = psutil.Process(os.getpid())
    return process.memory_info().rss


def get_system_metrics():
    """Collect key system and application performance metrics."""
    memory_info = psutil.virtual_memory()
    disk_usage = psutil.disk_usage("/")
    return {
        "cpu": psutil.cpu_percent(interval=None),
        "memory_percent": memory_info.percent,
        "memory_total": round(memory_info.total / (1024**3), 2),
        "memory_used": round(memory_info.used / (1024**3), 2),
        "process_memory": round(get_process_memory() / (1024**2), 2),
        "disk_percent": disk_usage.percent,
        "system_load": psutil.getloadavg(),
    }


@router.page("/")
@require_user(superuser=True)
async def console_page(request: Request, client: Client):
    """Render the admin settings console."""
    async with BaseLayout().render(
        header=True,
        footer=True,
        args={"title": _("Console")},
    ):
        user_manager = globals.get_user_manager()

        with ui.element().classes("sd-console"):
            with ui.element("nav").classes("sd-console-nav"):
                ui.label(_("Console")).classes("text-xl font-bold mb-2")
                nav_buttons = {}
                for key, label, icon in [
                    ("overview", _("Overview"), "dashboard"),
                    ("appearance", _("Appearance"), "palette"),
                    ("storage", _("Storage backend"), "storage"),
                    ("users", _("User management"), "group"),
                    ("links", _("Link management"), "link"),
                    ("system", _("System status"), "monitor_heart"),
                    ("developer", _("Developer tools"), "terminal"),
                ]:
                    nav_buttons[key] = (
                        ui.button(label, icon=icon)
                        .props("flat no-caps align=left")
                        .classes("w-full justify-start")
                    )

            with ui.card().props("flat").classes("sd-console-panel"):
                sections = {
                    "overview": ui.column().classes("w-full gap-4"),
                    "appearance": ui.column().classes("w-full gap-4"),
                    "storage": ui.column().classes("w-full gap-4"),
                    "users": ui.column().classes("w-full gap-4"),
                    "links": ui.column().classes("w-full gap-4"),
                    "system": ui.column().classes("w-full gap-4"),
                    "developer": ui.column().classes("w-full gap-4"),
                }

                def show_section(active_key: str):
                    if active_key != "links":
                        links.clear()
                    for key, section in sections.items():
                        section.visible = key == active_key
                        section.update()
                        nav_buttons[key].props["aria-pressed"] = (
                            "true" if key == active_key else "false"
                        )

                for key, button in nav_buttons.items():
                    button.on("click", lambda _e, key=key: show_section(key))

                with sections["overview"]:
                    await _render_overview_section()

                with sections["appearance"]:
                    await _render_appearance_section()

                with sections["storage"]:
                    await _render_storage_section()

                with sections["users"]:
                    await _render_user_section(user_manager)

                with sections["links"]:
                    links = LinkManagement(user_manager)
                    nav_buttons["links"].on("click", links.refresh)

                system_timer = None
                with sections["system"]:
                    system_timer = _render_system_section()

                with sections["developer"]:
                    _render_developer_section()

                show_section("overview")

        if system_timer:

            @ui.context.client.on_delete
            def disconnect():
                system_timer.deactivate()
                system_timer.cancel()
                system_timer.delete()


async def _render_overview_section():
    ui.label(_("Overview")).classes("text-2xl font-bold")
    current = storage_config.current_profile
    with ui.grid().classes("w-full sd-stats gap-3"):
        _stat_card(
            _("Active storage"), current.name if current else default_provider.id
        )
        _stat_card(_("Backend type"), storage_config.current_backend)
        _stat_card(_("Local root"), STORAGE_DIR.as_posix())

    ui.label(_("Service settings")).classes("text-lg font-bold mt-2")
    ui.input(_("Service URL")).bind_value(app.storage.general, "service_url").classes(
        "w-full max-w-2xl"
    )
    ui.label(
        _(
            "Storage switching changes which backend is displayed and used. It does not migrate or merge files."
        )
    ).classes("text-sm text-gray-500")


def _render_system_section():
    ui.label(_("System status")).classes("text-2xl font-bold")
    with ui.grid().classes("w-full sd-stats gap-3"):
        cpu_card = _stat_card(_("CPU usage"), "-")
        memory_card = _stat_card(_("Memory usage"), "-")
        disk_card = _stat_card(_("Disk usage"), "-")
        app_memory_card = _stat_card(_("Application memory"), "-")
        load_card = _stat_card(_("Load average"), "-")

    def update_metrics():
        metrics = get_system_metrics()
        cpu_card.text = f"{metrics['cpu']:.0f}%"
        memory_card.text = (
            f"{metrics['memory_percent']:.0f}% "
            f"({metrics['memory_used']:.1f}/{metrics['memory_total']:.1f} GiB)"
        )
        disk_card.text = f"{metrics['disk_percent']:.0f}%"
        app_memory_card.text = f"{metrics['process_memory']:.1f} MB"
        load_card.text = "{a:.2f} {b:.2f} {c:.2f}".format(
            a=metrics["system_load"][0],
            b=metrics["system_load"][1],
            c=metrics["system_load"][2],
        )
        for label in [cpu_card, memory_card, disk_card, app_memory_card, load_card]:
            label.update()

    update_metrics()
    return ui.timer(2.0, update_metrics)


def _render_developer_section():
    ui.label(_("Developer tools")).classes("text-2xl font-bold")
    ui.label(_("These tools are intended for maintenance and debugging.")).classes(
        "text-sm text-gray-500"
    )

    with ui.row().classes("w-full gap-2"):
        ui.button(_("Run garbage collection"), on_click=gc.collect)
        ui.button(
            _("Show object count"),
            on_click=lambda: notify.info(
                _("Object count: {count}").format(count=len(gc.get_objects()))
            ),
        )
        app_reload_button = ui.button(_("Reload app"), color=theme().negative)

    @require_user(superuser=True)
    async def on_app_reload_click():
        confirm = await ConfirmDialog(
            title=_("Reload app"),
            message=_("This will restart the application. Continue?"),
            warning=True,
        ).open()
        if confirm:
            notify.warning(
                _("Restarting {app_name}…").format(app_name=settings.APP_NAME)
            )
            app.shutdown()

    app_reload_button.on("click", on_app_reload_click)

    @require_user(superuser=True)
    def on_app_storage_general_change(e):
        data = e.content["json"]
        app.storage.general.clear()
        app.storage.general.update(data)

    @require_user(superuser=True)
    def on_app_storage_user_change(e):
        data = e.content["json"]
        app.storage.user.clear()
        app.storage.user.update(data)

    @require_user(superuser=True)
    def on_app_storage_client_change(e):
        data = e.content["json"]
        app.storage.client.clear()
        app.storage.client.update(data)

    @require_user(superuser=True)
    def on_app_storage_browser_change(e):
        data = e.content["json"]
        app.storage.browser.clear()
        app.storage.browser.update(data)

    with ui.expansion(_("NiceGUI storage editors"), icon="data_object").classes(
        "w-full"
    ):
        ui.label(_("Global storage")).classes("font-bold")
        ui.json_editor(
            {"content": {"json": app.storage.general}},
            on_change=on_app_storage_general_change,
        ).classes("w-full").style(style)

        ui.label(_("User storage")).classes("font-bold")
        ui.json_editor(
            {"content": {"json": app.storage.user}},
            on_change=on_app_storage_user_change,
        ).classes("w-full").style(style)

        ui.label(_("Client storage")).classes("font-bold")
        ui.json_editor(
            {"content": {"json": app.storage.client}},
            on_change=on_app_storage_client_change,
        ).classes("w-full").style(style)

        ui.label(_("Browser storage")).classes("font-bold")
        ui.json_editor(
            {"content": {"json": app.storage.browser}},
            on_change=on_app_storage_browser_change,
        ).classes("w-full").style(style)


def _stat_card(title: str, value: str):
    with ui.column().classes("sd-stat p-3 gap-1"):
        ui.label(title).classes("text-sm text-gray-500")
        value_label = ui.label(value).classes("text-lg font-bold break-all")
    return value_label
