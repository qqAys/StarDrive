"""Render only the selected provider. Never hydrate saved credentials into controls."""

from nicegui import ui

from app.core.i18n import _
from app.storage.builtin import registry
from app.storage.provider import ConfigField, StorageProfileDraft


def driver_options() -> dict[str, str]:
    return {
        p.id: p.schema().label for p in registry.providers() if registry.available(p.id)
    }


def _control(spec: ConfigField, value, editing: bool):
    if spec.kind == "boolean":
        control = ui.checkbox(spec.label, value=value)
    elif spec.kind == "enum":
        control = ui.select(list(spec.choices), label=spec.label, value=value or None)
    elif spec.kind == "integer":
        control = ui.number(spec.label, value=value if value != "" else None, step=1)
    else:
        masked = spec.sensitive or spec.masked
        control = ui.input(
            spec.label, value=value, password=masked, password_toggle_button=masked
        )
        if spec.kind == "url":
            control.props("type=url")
        if spec.sensitive:
            control.props("autocomplete=new-password")
    if spec.readonly:
        control.disable()
    if spec.required and not (spec.sensitive and editing):
        control.props("aria-required=true")
    hint = spec.hint
    if spec.sensitive and editing:
        hint = " ".join(filter(None, (hint, _("Leave empty to keep the saved secret"))))
    if hint:
        control.props["hint"] = hint
    return control.props("dense").classes("w-full min-w-0")


class StorageForm:
    def __init__(self, driver_id: str, public: dict, editing: bool):
        self.driver_id = driver_id
        self.schema = registry.require(driver_id).schema()
        self.controls = {}
        ui.label(self.schema.description).classes("text-sm text-gray-500")
        with ui.grid().classes("w-full grid-cols-1 sm:grid-cols-2 gap-3"):
            for spec in self.schema.fields:
                value = (
                    spec.default
                    if spec.sensitive or spec.readonly
                    else public.get(spec.name, spec.default)
                )
                control = _control(spec, value, editing)
                self.controls[spec.name] = control
                if spec.visible_if:
                    key, expected = spec.visible_if
                    control.bind_visibility_from(
                        self.controls[key], "value", value=expected
                    )

    def draft(self, name: str, profile_id: str | None) -> StorageProfileDraft:
        public, secrets = {}, {}
        for spec in self.schema.fields:
            if not spec.visible(public) or spec.readonly:
                if not spec.sensitive:
                    public[spec.name] = spec.default
                continue
            value = self.controls[spec.name].value
            if spec.sensitive:
                if value:
                    secrets[spec.name] = value
            else:
                public[spec.name] = value
        return StorageProfileDraft(
            name.strip(), self.driver_id, public, secrets, profile_id
        )
