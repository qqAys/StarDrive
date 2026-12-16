from nicegui import ui

from app.core.i18n import _
from app.services.file_service import get_user_storage_usage
from app.ui.components.dialog import ConfirmDialog
from app.ui.components.notify import notify
from app.ui.theme import theme

from .rows import _build_user_table_row, _modifiable_user_rows


async def _render_user_section(user_manager):
    ui.label(_("User management")).classes("text-2xl font-bold")

    ui.label(
        _(
            "Before removing an administrator, enable and grant admin access to another non-deleted account."
        )
    ).classes("text-sm text-gray-500")

    allow_registration = ui.switch(
        _("Allow registration"),
        value=await user_manager.is_registration_allowed(),
    )

    async def on_registration_change():
        await user_manager.set_registration_allowed(bool(allow_registration.value))
        notify.success(_("Registration setting saved."))

    allow_registration.on("update:model-value", on_registration_change)

    with ui.row().classes("w-full items-end gap-3"):
        user_query = (
            ui.input(_("Search users"))
            .props("dense clearable")
            .classes("flex-1 min-w-64")
        )
        include_deleted = ui.checkbox(_("Show deleted users"), value=False).classes(
            "pb-2"
        )
    total_label = ui.label().classes("text-sm text-gray-500 pb-2")
    page_state = {"offset": 0, "limit": 20, "total": 0}
    mode_state = {"batch": False}

    with ui.row().classes("w-full items-center gap-2") as normal_toolbar:
        ui.button(
            _("Create user"),
            icon="person_add",
            on_click=lambda: open_create_user_dialog(),
        )
        ui.button(
            _("Search"), icon="search", on_click=lambda: refresh_users(True)
        ).props("outline")
        ui.button(
            _("Previous"), icon="chevron_left", on_click=lambda: previous_page()
        ).props("flat")
        ui.button(_("Next"), icon="chevron_right", on_click=lambda: next_page()).props(
            "flat"
        )
        ui.button(
            _("Batch select"),
            icon="check_box",
            on_click=lambda: set_batch_mode(True),
        ).props("flat")

    with ui.row().classes("w-full items-center gap-2") as batch_toolbar:
        ui.button(
            _("Enable selected"),
            icon="check_circle",
            on_click=lambda: batch_set_active(True),
        )
        ui.button(
            _("Disable selected"),
            icon="block",
            on_click=lambda: batch_set_active(False),
        )
        ui.button(
            _("Revoke sessions"),
            icon="logout",
            on_click=lambda: batch_revoke_sessions(),
        )
        ui.button(
            _("Delete"),
            icon="delete",
            color=theme().negative,
            on_click=lambda: batch_soft_delete(),
        )
        ui.button(
            _("Done"),
            icon="check_box_outline_blank",
            on_click=lambda: set_batch_mode(False),
        )
    batch_toolbar.visible = False

    user_table = ui.table(
        columns=[
            {"name": "email", "label": _("Email"), "field": "email", "align": "left"},
            {"name": "active", "label": _("Active"), "field": "active"},
            {"name": "admin", "label": _("Admin"), "field": "admin"},
            {"name": "quota", "label": _("Quota"), "field": "quota"},
            {"name": "usage", "label": _("Used"), "field": "usage"},
            {"name": "deleted", "label": _("Deleted"), "field": "deleted"},
            {"name": "created_at", "label": _("Created At"), "field": "created_at"},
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
        row_key="email",
        selection="single",
        pagination={"rowsPerPage": 20},
    ).classes("w-full")

    user_table.props["rows-per-page-label"] = _("Rows per page")
    user_table.add_slot(
        "body-cell-action",
        f"""
        <q-td :props="props">
            <q-btn icon="info" aria-label="{_("Show user information")}" @click.stop="$parent.$emit('info', props.row)" class="text-primary" flat dense>
                <q-tooltip>{_("Show user information")}</q-tooltip>
            </q-btn>
        </q-td>
    """,
    )

    async def load_users(reset_offset: bool = False):
        if reset_offset:
            page_state["offset"] = 0
        users, total = await user_manager.list_users(
            offset=page_state["offset"],
            limit=page_state["limit"],
            query=user_query.value or None,
            include_deleted=bool(include_deleted.value),
        )
        page_state["total"] = total
        rows = []
        for user in users:
            usage = 0 if user.deleted_at else await get_user_storage_usage(user.id)
            rows.append(_build_user_table_row(user, usage))
        user_table.rows = rows
        user_table.selected = []
        user_table.update()
        total_label.text = _("Users {start}-{end} of {total}").format(
            start=page_state["offset"] + 1 if total else 0,
            end=min(page_state["offset"] + page_state["limit"], total),
            total=total,
        )
        total_label.update()

    async def refresh_users(reset_offset: bool = False):
        try:
            await load_users(reset_offset)
        except Exception:
            # A completed write may have changed these accounts. Never retain
            # actionable stale rows when the authoritative refresh fails.
            user_table.rows = []
            user_table.selected = []
            user_table.update()
            total_label.text = ""
            total_label.update()
            notify.error(
                _(
                    "Could not refresh users. Click Done if needed, then Search to reload current account states."
                )
            )
            raise

    async def open_create_user_dialog():
        with ui.dialog() as create_dialog, ui.card().classes("w-full max-w-2xl"):
            ui.label(_("Create user")).classes("text-lg font-bold")
            with ui.grid().classes("w-full grid-cols-1 sm:grid-cols-2 gap-3"):
                create_email = ui.input(_("Email")).props("dense").classes("w-full")
                create_password = (
                    ui.input(_("Password"), password=True, password_toggle_button=True)
                    .props("dense")
                    .classes("w-full")
                )
                create_quota_gib = (
                    ui.number(_("Quota GiB"), value=10, min=0, format="%.0f")
                    .props("dense")
                    .classes("w-full")
                )
                with ui.row().classes("items-center gap-4"):
                    create_active = ui.checkbox(_("Active"), value=True)
                    create_admin = ui.checkbox(_("Admin"), value=False)
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(_("Cancel"), on_click=lambda: create_dialog.submit(None))
                ui.button(
                    _("Create user"),
                    icon="person_add",
                    on_click=lambda: create_dialog.submit(
                        {
                            "email": create_email.value,
                            "password": create_password.value,
                            "quota_gib": create_quota_gib.value,
                            "active": create_active.value,
                            "admin": create_admin.value,
                        }
                    ),
                )

        values = await create_dialog
        if not values:
            return
        try:
            quota_bytes = int(float(values["quota_gib"] or 0) * 1024**3)
            await user_manager.create_user(
                email=values["email"],
                password=values["password"],
                is_superuser=bool(values["admin"]),
                is_active=bool(values["active"]),
                quota_bytes=quota_bytes,
            )
        except Exception as exc:
            notify.error(str(exc))
            return
        notify.success(_("User created successfully."))
        await refresh_users(reset_offset=True)

    async def show_password_dialog(email: str, password: str):
        with ui.dialog() as password_dialog, ui.card().classes("w-full max-w-md"):
            ui.label(_("New password")).classes("text-lg font-bold")
            ui.label(email).classes("text-sm text-gray-500")
            ui.input(value=password).props("readonly").classes("w-full")
            ui.button(_("Close"), on_click=lambda: password_dialog.submit(None))
        await password_dialog

    async def open_user_dialog(row: dict):
        with ui.dialog() as user_dialog, ui.card().classes("w-full max-w-2xl"):
            with ui.row().classes("w-full justify-between items-center"):
                ui.label(_("User information")).classes("text-lg font-bold")
                ui.button(
                    icon="close", on_click=lambda: user_dialog.submit(None)
                ).props("flat dense")

            with ui.card().props("bordered flat").classes("w-full"):
                with ui.list().props("dense separator").classes("w-full"):
                    info = {
                        _("Email"): row["email"],
                        _("Active"): row["active"],
                        _("Admin"): row["admin"],
                        _("Quota"): row["quota"],
                        _("Used"): row["usage"],
                        _("Created At"): row["created_at"],
                        _("Deleted"): row["deleted"],
                    }
                    for key, value in info.items():
                        with ui.item():
                            with ui.row(wrap=False).classes("w-full items-center"):
                                ui.label(key).classes("font-bold w-2/7")
                                ui.label(value).classes("w-5/7 text-pretty break-words")

            async def toggle_active():
                try:
                    await user_manager.set_active(
                        email=row["email"],
                        is_active=not row["is_active"],
                    )
                except Exception as exc:
                    notify.error(str(exc))
                    user_dialog.submit(None)
                    await refresh_users()
                    return
                notify.success(_("User status updated."))
                user_dialog.submit(None)
                await refresh_users()

            async def toggle_admin():
                try:
                    await user_manager.set_superuser(
                        email=row["email"],
                        is_superuser=not row["is_superuser"],
                    )
                except Exception as exc:
                    notify.error(str(exc))
                    user_dialog.submit(None)
                    await refresh_users()
                    return
                notify.success(_("User role updated."))
                user_dialog.submit(None)
                await refresh_users()

            async def reset_random_password():
                confirm = await ConfirmDialog(
                    _("Reset password"),
                    _("Generate a new random password for {email}?").format(
                        email=row["email"]
                    ),
                    warning=True,
                ).open()
                if not confirm:
                    return
                try:
                    new_password = await user_manager.admin_reset_password(
                        email=row["email"]
                    )
                except Exception as exc:
                    notify.error(str(exc))
                    return
                await show_password_dialog(row["email"], new_password)

            async def set_quota():
                with ui.dialog() as quota_dialog, ui.card().classes("w-full max-w-md"):
                    ui.label(_("Set quota")).classes("text-lg font-bold")
                    ui.label(row["email"]).classes("text-sm text-gray-500")
                    quota_gib = (
                        ui.number(
                            _("Quota GiB"),
                            value=round((row["quota_bytes"] or 0) / 1024**3),
                            min=0,
                            format="%.0f",
                        )
                        .props("dense")
                        .classes("w-full")
                    )
                    with ui.row().classes("w-full justify-end gap-2"):
                        ui.button(
                            _("Cancel"), on_click=lambda: quota_dialog.submit(None)
                        )
                        ui.button(
                            _("Save"),
                            icon="save",
                            on_click=lambda: quota_dialog.submit(quota_gib.value),
                        )
                value = await quota_dialog
                if value is None:
                    return
                try:
                    quota_bytes = int(float(value or 0) * 1024**3)
                    await user_manager.set_quota(
                        email=row["email"], quota_bytes=quota_bytes
                    )
                except Exception as exc:
                    notify.error(str(exc))
                    return
                notify.success(_("Quota updated."))
                user_dialog.submit(None)
                await refresh_users()

            async def revoke_sessions():
                try:
                    await user_manager.revoke_sessions(email=row["email"])
                except Exception as exc:
                    notify.error(str(exc))
                    return
                notify.success(_("User sessions revoked."))
                user_dialog.submit(None)
                await refresh_users()

            async def soft_delete_user():
                confirm = await ConfirmDialog(
                    _("Delete user"),
                    _("Soft delete {email}? Files are preserved.").format(
                        email=row["email"]
                    ),
                    warning=True,
                ).open()
                if not confirm:
                    return
                try:
                    await user_manager.soft_delete_user(email=row["email"])
                except Exception as exc:
                    notify.error(str(exc))
                    user_dialog.submit(None)
                    await refresh_users()
                    return
                notify.success(_("User deleted."))
                user_dialog.submit(None)
                await refresh_users()

            if not row["is_deleted"]:
                with ui.grid(columns=None).classes(
                    "w-full grid-cols-1 sm:grid-cols-3 gap-2"
                ):
                    ui.button(
                        _("Enable/Disable"),
                        icon="block",
                        on_click=toggle_active,
                    )
                    ui.button(
                        _("Toggle admin"),
                        icon="admin_panel_settings",
                        on_click=toggle_admin,
                    )
                    ui.button(
                        _("Reset password"),
                        icon="password",
                        on_click=reset_random_password,
                    )
                    ui.button(_("Set quota"), icon="data_usage", on_click=set_quota)
                    ui.button(
                        _("Revoke sessions"),
                        icon="logout",
                        on_click=revoke_sessions,
                    )
                    ui.button(
                        _("Delete"),
                        icon="delete",
                        color=theme().negative,
                        on_click=soft_delete_user,
                    )

        await user_dialog

    async def handle_row_click(e):
        if mode_state["batch"]:
            return
        _click_event_params, row, _click_index = e.args
        user_table.selected = [row]
        await open_user_dialog(row)

    async def handle_info_click(e):
        await open_user_dialog(e.args)

    async def previous_page():
        page_state["offset"] = max(0, page_state["offset"] - page_state["limit"])
        await refresh_users()

    async def next_page():
        if page_state["offset"] + page_state["limit"] < page_state["total"]:
            page_state["offset"] += page_state["limit"]
        await refresh_users()

    async def batch_set_active(is_active: bool):
        rows = _modifiable_user_rows(user_table.selected)
        if not rows:
            notify.warning(_("Please select at least one active user."))
            return
        confirm = await ConfirmDialog(
            _("Update user status"),
            [
                _("Update {count} selected users?").format(count=len(rows)),
                *[row["email"] for row in rows],
            ],
            warning=True,
        ).open()
        if not confirm:
            return
        success = 0
        for row in rows:
            try:
                await user_manager.set_active(email=row["email"], is_active=is_active)
            except Exception as exc:
                notify.error(str(exc))
            else:
                success += 1
        await refresh_users()
        if success == len(rows):
            notify.success(_("Updated {count} users.").format(count=success))
        else:
            notify.warning(
                _(
                    "Succeeded: {success}; failed: {failed}. The list shows current account states."
                ).format(success=success, failed=len(rows) - success)
            )

    async def batch_revoke_sessions():
        rows = _modifiable_user_rows(user_table.selected)
        if not rows:
            notify.warning(_("Please select at least one active user."))
            return
        confirm = await ConfirmDialog(
            _("Revoke sessions"),
            [
                _("Revoke sessions for {count} selected users?").format(
                    count=len(rows)
                ),
                *[row["email"] for row in rows],
            ],
            warning=True,
        ).open()
        if not confirm:
            return
        success = 0
        for row in rows:
            try:
                await user_manager.revoke_sessions(email=row["email"])
            except Exception as exc:
                notify.error(str(exc))
            else:
                success += 1
        notify.success(_("Revoked sessions for {count} users.").format(count=success))
        await refresh_users()

    async def batch_soft_delete():
        rows = _modifiable_user_rows(user_table.selected)
        if not rows:
            notify.warning(_("Please select at least one active user."))
            return
        confirm = await ConfirmDialog(
            _("Delete users"),
            [
                _("Soft delete {count} selected users? Files are preserved.").format(
                    count=len(rows)
                ),
                *[row["email"] for row in rows],
            ],
            warning=True,
        ).open()
        if not confirm:
            return
        success = 0
        for row in rows:
            try:
                await user_manager.soft_delete_user(email=row["email"])
            except Exception as exc:
                notify.error(str(exc))
            else:
                success += 1
        await refresh_users()
        if success == len(rows):
            notify.success(_("Deleted {count} users.").format(count=success))
        else:
            notify.warning(
                _(
                    "Succeeded: {success}; failed: {failed}. The list shows current account states."
                ).format(success=success, failed=len(rows) - success)
            )

    def set_batch_mode(enabled: bool):
        mode_state["batch"] = enabled
        user_table.set_selection("multiple" if enabled else "single")
        user_table.selected = []
        normal_toolbar.visible = not enabled
        batch_toolbar.visible = enabled
        normal_toolbar.update()
        batch_toolbar.update()
        user_table.update()
        if enabled:
            notify.info(_("Multiple selection enabled"))

    user_query.on("keydown.enter", lambda _e: refresh_users(True))
    include_deleted.on("update:model-value", lambda _e: refresh_users(True))
    user_table.on("row-click", handle_row_click)
    user_table.on("info", handle_info_click)
    await refresh_users()
