from nicegui import ui

from app.core.i18n import _
from app.security.guards import require_user
from app.services.storage_config_service import (
    StorageProfileDraft,
    storage_config,
)
from app.storage.builtin import registry
from app.ui.components.dialog import ConfirmDialog
from app.ui.components.notify import notify
from app.ui.components.storage_form import StorageForm, driver_options
from app.ui.theme import theme

from .rows import _build_storage_profile_table_row, _replacement_storage_profile_row


async def _render_storage_section():
    @require_user(superuser=True)
    async def action_allowed():
        return True

    ui.label(_("Storage backend")).classes("text-2xl font-bold")
    ui.label(
        _(
            "Manage backend profiles. Activating a profile switches the whole file browser view to that backend."
        )
    ).classes("text-sm text-gray-500")

    with ui.row().classes("w-full items-center gap-2"):
        ui.button(_("New profile"), icon="add", on_click=lambda: open_profile_editor())
        ui.button(
            _("Refresh"), icon="refresh", on_click=lambda: refresh_profiles()
        ).props("flat")

    profile_table = ui.table(
        columns=[
            {"name": "name", "label": _("Name"), "field": "name", "align": "left"},
            {"name": "backend", "label": _("Backend"), "field": "backend"},
            {"name": "active", "label": _("Active"), "field": "active"},
            {"name": "secrets", "label": _("Secret"), "field": "secrets"},
            {"name": "tested", "label": _("Last Tested"), "field": "tested"},
            {"name": "result", "label": _("Test Result"), "field": "result"},
            {
                "name": "action",
                "label": _("Action"),
                "field": "action",
                "align": "center",
                "sortable": False,
                "style": "width: 0px",
            },
        ],
        rows=[],
        row_key="id",
        selection="single",
        pagination={"rowsPerPage": 8},
    ).classes("w-full")

    profile_table.props["rows-per-page-label"] = _("Rows per page")
    profile_table.add_slot(
        "body-cell-action",
        f"""
        <q-td :props="props">
            <q-btn icon="info" aria-label="{_("Show storage profile information")}" @click.stop="$parent.$emit('info', props.row)" class="text-primary" flat dense>
                <q-tooltip>{_("Show storage profile information")}</q-tooltip>
            </q-btn>
        </q-td>
    """,
    )

    async def refresh_profiles():
        profiles = await storage_config.list_profiles()
        profile_table.rows = [
            _build_storage_profile_table_row(profile) for profile in profiles
        ]
        profile_table.selected = []
        profile_table.update()

    @require_user(superuser=True)
    async def open_profile_editor(row: dict | None = None):
        options = driver_options()
        if not options or (row and row["backend_type"] not in options):
            notify.error(
                _("Storage driver unavailable. Check the installed dependencies.")
            )
            return
        is_edit = row is not None
        public_config = dict(row["public_config"] or {}) if row else {}
        with ui.dialog() as editor_dialog, ui.card().classes("w-full max-w-3xl"):
            ui.label(
                _("Edit storage profile") if is_edit else _("New storage profile")
            ).classes("text-lg font-bold")

            profile_name = (
                ui.input(_("Profile name"), value=row["name"] if row else "")
                .props("dense")
                .classes("w-full")
            )
            backend_type = (
                ui.select(
                    options,
                    value=row["backend_type"] if row else next(iter(options)),
                    label=_("Backend type"),
                )
                .props("dense")
                .classes("w-full")
            )
            if is_edit:
                backend_type.disable()

            container = ui.column().classes("w-full gap-3")
            form: StorageForm

            def update_backend_form():
                nonlocal form
                container.clear()
                with container:
                    form = StorageForm(backend_type.value, public_config, is_edit)

            def build_draft() -> StorageProfileDraft:
                return form.draft(profile_name.value or "", row["id"] if row else None)

            @require_user(superuser=True)
            async def test_draft():
                try:
                    result = await storage_config.test_profile(
                        draft_config=build_draft()
                    )
                except Exception as exc:
                    notify.error(str(exc))
                    return
                if result.success:
                    notify.success(result.message)
                else:
                    notify.error(result.message)

            @require_user(superuser=True)
            async def save_profile():
                try:
                    await storage_config.create_or_update_profile(build_draft())
                except Exception as exc:
                    notify.error(str(exc))
                    return
                notify.success(_("Storage profile saved."))
                editor_dialog.submit(True)

            backend_type.on_value_change(update_backend_form)
            update_backend_form()

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(_("Cancel"), on_click=lambda: editor_dialog.submit(None))
                ui.button(_("Test draft"), icon="wifi_tethering", on_click=test_draft)
                ui.button(_("Save profile"), icon="save", on_click=save_profile)

        try:
            saved = await editor_dialog
        finally:
            container.clear()
        if saved:
            await refresh_profiles()

    @require_user(superuser=True)
    async def test_profile(row: dict):
        result = await storage_config.test_profile(profile_id=row["id"])
        if result.success:
            notify.success(result.message)
        else:
            notify.error(result.message)
        await refresh_profiles()

    @require_user(superuser=True)
    async def activate_profile(row: dict):
        if row["is_active"]:
            notify.info(_("This profile is already active."))
            return
        confirm = await ConfirmDialog(
            _("Activate storage profile"),
            _(
                "Switching storage changes the whole file browser view. Existing files are not migrated or merged. Continue?"
            ),
            warning=True,
        ).open()
        if not confirm or not await action_allowed():
            return
        try:
            await storage_config.activate_profile(row["id"])
        except Exception as exc:
            notify.error(str(exc))
            return
        notify.success(_("Storage profile activated."))
        await refresh_profiles()

    @require_user(superuser=True)
    async def delete_profile(row: dict):
        replacement = _replacement_storage_profile_row(profile_table.rows, row["id"])
        if row["is_active"]:
            message = [
                _(
                    "Delete active storage profile **`{name}`**? Files are preserved, but the active backend will switch before deletion."
                ).format(name=row["name"]),
            ]
            if replacement:
                message.append(
                    _("Replacement profile: {name}").format(name=replacement["name"])
                )
        else:
            message = _(
                "Delete storage profile **`{name}`**? Files are preserved."
            ).format(name=row["name"])
        confirm = await ConfirmDialog(
            _("Delete storage profile"),
            message,
            warning=True,
        ).open()
        if not confirm or not await action_allowed():
            return
        try:
            await storage_config.delete_profile(row["id"])
        except Exception as exc:
            notify.error(str(exc))
            return
        notify.success(_("Storage profile deleted."))
        await refresh_profiles()

    @require_user(superuser=True)
    async def open_profile_dialog(row: dict):
        with ui.dialog() as profile_dialog, ui.card().classes("w-full max-w-3xl"):
            with ui.row().classes("w-full justify-between items-center"):
                ui.label(_("Storage profile information")).classes("text-lg font-bold")
                ui.button(
                    icon="close", on_click=lambda: profile_dialog.submit(None)
                ).props("flat dense")

            with ui.card().props("bordered flat").classes("w-full"):
                with ui.list().props("dense separator").classes("w-full"):
                    info = {
                        _("Name"): row["name"],
                        _("Backend"): row["backend"],
                        _("Active"): row["active"],
                        _("Secret"): row["secrets"],
                        _("Last Tested"): row["tested"],
                        _("Test Result"): row["result"],
                        _("Test Message"): row["last_test_message"],
                    }
                    for key, value in info.items():
                        with ui.item():
                            with ui.row(wrap=False).classes("w-full items-center"):
                                ui.label(key).classes("font-bold w-2/7")
                                ui.label(value).classes("w-5/7 text-pretty break-words")

            if not registry.available(row["backend_type"]):
                ui.label(
                    _("Storage driver unavailable. Check the installed dependencies.")
                )
            public_config = row["public_config"] or {}
            if public_config:
                with ui.expansion(_("Public configuration"), icon="tune").classes(
                    "w-full"
                ):
                    with ui.list().props("dense separator").classes("w-full"):
                        for key, value in public_config.items():
                            with ui.item():
                                with ui.row(wrap=False).classes("w-full items-center"):
                                    ui.label(str(key)).classes("font-bold w-2/7")
                                    ui.label(str(value)).classes(
                                        "w-5/7 text-pretty break-words"
                                    )

            async def on_edit():
                profile_dialog.submit(None)
                await open_profile_editor(row)

            async def on_test():
                await test_profile(row)
                profile_dialog.submit(None)

            async def on_activate():
                await activate_profile(row)
                profile_dialog.submit(None)

            async def on_delete():
                await delete_profile(row)
                profile_dialog.submit(None)

            with ui.grid().classes("w-full grid-cols-2 sm:grid-cols-4 gap-2"):
                ui.button(_("Edit"), icon="edit", on_click=on_edit)
                ui.button(_("Test"), icon="fact_check", on_click=on_test)
                ui.button(
                    _("Activate"),
                    icon="published_with_changes",
                    on_click=on_activate,
                )
                ui.button(
                    _("Delete"),
                    icon="delete",
                    color=theme().negative,
                    on_click=on_delete,
                )

        await profile_dialog

    async def handle_row_click(e):
        _click_event_params, row, _click_index = e.args
        profile_table.selected = [row]
        await open_profile_dialog(row)

    async def handle_info_click(e):
        await open_profile_dialog(e.args)

    profile_table.on("row-click", handle_row_click)
    profile_table.on("info", handle_info_click)
    await refresh_profiles()
