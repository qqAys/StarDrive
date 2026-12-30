"""Site-wide link metadata and revocation, without access to owners' storage."""

from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import case, delete, func, or_, select, text, update

from app.crud.user_crud import UserCRUD
from app.models.file_download_model import FileDownloadInfo
from app.models.upload_link import UploadLink
from app.models.user_model import User
from app.schemas.file_schema import FileSource
from app.services.file_service import SHARES_PER_PAGE, revoke_share_records
from app.services.local_db_service import get_db_context
from app.services.storage_config_service import storage_config
from app.utils.time import utc_now


@dataclass(frozen=True)
class ManagedLink:
    # An upload ID grants access. Keep it in a server-side callback, never a UI row.
    id: str = field(repr=False)
    user_id: str
    email: str
    path: str
    created_at: datetime
    expires_at: datetime | None
    enabled: bool
    open_count: int
    max_opens: int | None
    status: str
    upload: bool


@asynccontextmanager
async def _admin_session(actor: User | None, *, write: bool = False):
    if not actor or not actor.is_superuser:
        raise PermissionError
    async with get_db_context() as session:
        # Use one SQLite snapshot for authorization, count and results. Serialize
        # writes with account changes before checking the role and session version.
        await session.execute(text("BEGIN IMMEDIATE" if write else "BEGIN"))
        current = await UserCRUD.get_by_id(session, actor.id)
        if (
            not current
            or not current.is_active
            or not current.is_superuser
            or current.must_change_password
            or current.token_version != actor.token_version
        ):
            raise PermissionError
        yield session
        if write:
            await session.commit()


def _status(model):
    conditions = [
        (model.enabled.is_(False), "disabled"),
        (model.expires_at <= utc_now(), "expired"),
        (model.open_count >= model.max_opens, "exhausted"),
    ]
    if model is UploadLink:
        profile = storage_config.current_profile
        conditions.extend(
            [
                (UploadLink.profile_id != (profile.id if profile else None), "other"),
                (
                    or_(
                        User.deleted_at.is_not(None),
                        ~User.is_active,
                        User.must_change_password,
                    ),
                    "unavailable",
                ),
            ]
        )
    else:
        conditions.append((or_(model.url.is_(None), model.url == ""), "unavailable"))
    return case(*conditions, else_="enabled")


async def list_links(
    actor: User | None,
    *,
    upload: bool,
    search: str = "",
    status: str = "all",
    page: int = 1,
) -> tuple[list[ManagedLink], int, int]:
    async with _admin_session(actor) as session:
        model = UploadLink if upload else FileDownloadInfo
        state = _status(model)
        query = select(
            model.id,
            model.user_id,
            User.email,
            model.path,
            model.created_at,
            model.expires_at,
            model.enabled,
            model.open_count,
            model.max_opens,
            state.label("status"),
        ).join(User, User.id == model.user_id)
        if not upload:
            query = query.where(FileDownloadInfo.source == FileSource.SHARE)
        if search:
            query = query.where(
                or_(
                    User.email.contains(search, autoescape=True),
                    model.path.contains(search, autoescape=True),
                )
            )
        if status != "all":
            query = query.where(state == status)
        total = await session.scalar(select(func.count()).select_from(query.subquery()))
        pages = max(1, (total + SHARES_PER_PAGE - 1) // SHARES_PER_PAGE)
        page = min(max(1, page), pages)
        rows = await session.execute(
            query.order_by(model.created_at.desc(), model.id.desc())
            .offset((page - 1) * SHARES_PER_PAGE)
            .limit(SHARES_PER_PAGE)
        )
        return (
            [ManagedLink(**row, upload=upload) for row in rows.mappings()],
            total,
            page,
        )


def _target(link: ManagedLink):
    model = UploadLink if link.upload else FileDownloadInfo
    match = [
        model.id == link.id,
        model.user_id == link.user_id,
        model.path == link.path,
        model.enabled == link.enabled,
    ]
    if not link.upload:
        match.append(FileDownloadInfo.source == FileSource.SHARE)
    return model, match


async def toggle_link(actor: User | None, link: ManagedLink) -> bool:
    async with _admin_session(actor, write=True) as session:
        model, match = _target(link)
        result = await session.execute(
            update(model).where(*match).values(enabled=not link.enabled)
        )
        return result.rowcount == 1


async def delete_link(actor: User | None, link: ManagedLink) -> bool:
    async with _admin_session(actor, write=True) as session:
        if not link.upload:
            removed = await revoke_share_records(
                session,
                link.user_id,
                [link.id],
                FileDownloadInfo.path == link.path,
                FileDownloadInfo.enabled == link.enabled,
            )
            return removed == 1
        model, match = _target(link)
        result = await session.execute(delete(model).where(*match))
        return result.rowcount == 1
