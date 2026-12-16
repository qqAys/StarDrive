from nicegui import ui

from app.core.i18n import _
from app.services.theme_service import (
    CUSTOM_THEME_ID,
    THEME_PRESETS,
    ThemeConfig,
    theme_config,
)
from app.ui.components.notify import notify

from .rows import _readable_text_color


async def _render_appearance_section():
    ui.label(_("Appearance")).classes("text-2xl font-bold")
    ui.label(_("Choose the appearance theme for this StarDrive instance.")).classes(
        "text-sm text-gray-500"
    )

    current_config = theme_config.current_config
    current_palette = theme_config.palette_for(current_config)
    preset_options = {preset.id: _(preset.label) for preset in THEME_PRESETS.values()}
    preset_options[CUSTOM_THEME_ID] = _("Custom")

    preset_select = (
        ui.select(
            preset_options,
            value=current_config.preset_id,
            label=_("Theme"),
        )
        .props("dense")
        .classes("w-full max-w-sm")
    )

    custom_palette = {
        "primary": current_config.custom_palette.get(
            "primary", current_palette["primary"]
        ),
        "secondary": current_config.custom_palette.get(
            "secondary", current_palette["secondary"]
        ),
        "accent": current_config.custom_palette.get(
            "accent", current_palette["accent"]
        ),
    }

    def color_picker_button(label: str, field: str):
        with ui.column().classes("gap-1"):
            ui.label(label).classes("text-sm text-gray-500")
            button = (
                ui.button(icon="palette", color=custom_palette[field])
                .props(
                    f"unelevated text-color={_readable_text_color(custom_palette[field])}"
                )
                .classes("h-10 w-24")
            )
            with button:
                picker = ui.color_picker()
                picker.set_color(custom_palette[field])

            def update_color(e):
                custom_palette[field] = str(e.color).upper()
                button.set_background_color(custom_palette[field])
                button.props(
                    f"text-color={_readable_text_color(custom_palette[field])}"
                )

            picker.on_pick(update_color)

    with ui.grid().classes(
        "w-full max-w-3xl grid-cols-2 sm:grid-cols-3 gap-3"
    ) as custom_fields:
        color_picker_button(_("Primary color"), "primary")
        color_picker_button(_("Secondary color"), "secondary")
        color_picker_button(_("Accent color"), "accent")

    ui.label(_("Current palette")).classes("text-lg font-bold mt-2")
    with ui.row().classes("w-full gap-3"):
        for label, color in [
            (_("Primary"), current_palette["primary"]),
            (_("Secondary"), current_palette["secondary"]),
            (_("Accent"), current_palette["accent"]),
            (_("Success"), current_palette["positive"]),
            (_("Warning"), current_palette["warning"]),
            (_("Error"), current_palette["negative"]),
            (_("Info"), current_palette["info"]),
        ]:
            with ui.column().classes("gap-1 items-center"):
                ui.element("div").classes(
                    "h-8 w-16 rounded border border-gray-200"
                ).style(f"background-color: {color}")
                ui.label(label).classes("text-xs text-gray-500")

    def update_custom_fields():
        custom_fields.visible = preset_select.value == CUSTOM_THEME_ID
        custom_fields.update()

    preset_select.on("update:model-value", lambda _e: update_custom_fields())

    async def save_theme():
        try:
            saved = await theme_config.save(
                ThemeConfig(
                    preset_id=str(preset_select.value or current_config.preset_id),
                    custom_palette=custom_palette,
                )
            )
        except ValueError as exc:
            notify.error(str(exc))
            return
        preset_select.value = saved.preset_id
        notify.success(_("Theme saved. Refresh the page to update all UI elements."))

    with ui.row().classes("gap-2"):
        ui.button(_("Save theme"), icon="save", on_click=save_theme)

    update_custom_fields()
