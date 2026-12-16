from app.core.i18n import _
from app.storage.builtin import default_provider
from app.utils.size import bytes_to_human_readable


def _format_time(value) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else "-"


def _readable_text_color(background_color: str) -> str:
    color = background_color.lstrip("#")
    if len(color) != 6:
        return "white"
    red, green, blue = (
        int(color[0:2], 16),
        int(color[2:4], 16),
        int(color[4:6], 16),
    )
    brightness = (red * 299 + green * 587 + blue * 114) / 1000
    return "black" if brightness > 160 else "white"


def _build_storage_profile_table_row(profile) -> dict:
    return {
        "id": profile.id,
        "name": profile.name,
        "backend": profile.backend_type,
        "backend_type": profile.backend_type,
        "active": _("Yes") if profile.is_active else _("No"),
        "is_active": profile.is_active,
        "has_secrets": profile.has_secrets,
        "secrets": _("Yes") if profile.has_secrets else _("No"),
        "tested": _format_time(profile.last_tested_at),
        "result": (
            "-"
            if profile.last_test_success is None
            else (_("Passed") if profile.last_test_success else _("Failed"))
        ),
        "last_test_success": profile.last_test_success,
        "last_test_message": profile.last_test_message or "-",
        "public_config": profile.public_config,
    }


def _replacement_storage_profile_row(rows: list[dict], deleted_profile_id: str):
    candidates = [row for row in rows if row["id"] != deleted_profile_id]
    local = next(
        (row for row in candidates if row["backend_type"] == default_provider.id),
        None,
    )
    return local or (candidates[0] if candidates else None)


def _build_user_table_row(user, usage: int) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "active": _("Yes") if user.is_active else _("No"),
        "is_active": user.is_active,
        "admin": _("Yes") if user.is_superuser else _("No"),
        "is_superuser": user.is_superuser,
        "quota_bytes": user.quota_bytes,
        "quota": (
            _("Unlimited")
            if not user.quota_bytes
            else bytes_to_human_readable(user.quota_bytes)
        ),
        "usage": bytes_to_human_readable(usage),
        "deleted": _format_time(user.deleted_at),
        "is_deleted": user.deleted_at is not None,
        "created_at": _format_time(user.created_at),
    }


def _modifiable_user_rows(rows: list[dict]) -> list[dict]:
    return [row for row in rows if not row.get("is_deleted")]
