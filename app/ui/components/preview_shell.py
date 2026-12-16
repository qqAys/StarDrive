"""Controls shared by renderer-specific previews. No file or URL authority here."""

from nicegui import ui
from app.core.i18n import _


class PreviewKeys(ui.keyboard, component="preview_keys.js"):
    """Forward only preview keys with a removable document listener."""


def preview_bar(dialog, name, index, count, *, image, retry=False):
    with ui.row().classes("sd-preview-bar w-full items-center"):
        ui.label(name).classes("sd-preview-name").props("dir=auto").tooltip(name)

        def control(icon, title, action):
            button = ui.button(icon=icon, on_click=lambda: dialog.submit(action)).props(
                "flat round"
            )
            button.props["aria-label"] = title
            button.tooltip(title)
            return button

        if count > 1:
            control("chevron_left", _("Previous file"), "previous").set_enabled(
                index > 0
            )
            ui.label(f"{index+1} / {count}").classes("sd-muted")
            control("chevron_right", _("Next file"), "next").set_enabled(
                index < count - 1
            )
        ui.space()
        if retry:
            control("refresh", _("Retry"), "retry")
        control("download", _("Download"), "download")
        control("share", _("Share"), "share")
        if not image:
            full = ui.button(icon="fullscreen").props("flat round")
            full.props["aria-label"] = _("Toggle fullscreen")
            full.on(
                "click",
                lambda: ui.notify(
                    _("Fullscreen is unavailable or was denied"), type="warning"
                ),
                js_handler="""async e=>{
                    try {
                        if(document.fullscreenElement)await document.exitFullscreen();
                        else await e.currentTarget.closest('.sd-preview').requestFullscreen();
                    } catch {emit();}
                }""",
            )
        control("close", _("Close"), None)
