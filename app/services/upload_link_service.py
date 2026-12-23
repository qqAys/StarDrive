"""Owner controls and page admission for write-only folder links."""

import asyncio
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import delete, func, select, update

from app.crud.user_crud import UserCRUD
from app.models.upload_link import UploadLink
from app.models.user_model import User
from app.services.file_service import SHARES_PER_PAGE, StorageManager
from app.services.local_db_service import get_db_context
from app.services.storage_config_service import storage_config
from app.storage.base import StorageError
from app.utils.time import utc_now


def current_target(link: UploadLink) -> bool:
    profile = storage_config.current_profile
    return bool(profile and link.profile_id == profile.id)


def valid_folder(manager: StorageManager, path: str, target: str) -> bool:
    folder = Path(path)
    if (
        folder.is_absolute()
        or ".." in folder.parts
        or ".." in Path(target).parts
        or not Path(target).is_relative_to(folder)
    ):
        return False
    try:
        # A symlink may point outside the invitation but still inside the user root.
        if manager.local_path:
            full = manager.local_path(".") / target
            if full.resolve() != full:
                return False
        return manager.get_file_metadata(path).is_dir
    except (OSError, StorageError, RuntimeError):
        return False


async def create_upload_link(
    user: User,
    manager: StorageManager,
    path: str,
    service_url: str,
    *,
    expires_at: datetime | None,
    max_opens: int | None,
    anonymous: bool,
    access_code: str | None = None,
) -> str | None:
    profile = storage_config.current_profile
    if (
        not service_url
        or not profile
        or not user.is_active
        or manager.user_id != user.id
        or (
            max_opens is not None
            and (type(max_opens) is not int or not 1 <= max_opens <= 2**53 - 1)
        )
        or (expires_at is not None and expires_at <= utc_now())
        or not await asyncio.to_thread(valid_folder, manager, path, path)
        or profile is not storage_config.current_profile
    ):
        return None
    link = UploadLink(
        user_id=user.id,
        profile_id=profile.id,
        path=path,
        url="",
        expires_at=expires_at,
        max_opens=max_opens,
        anonymous=anonymous,
        access_code=access_code,
    )
    link.url = f"{service_url.rstrip('/')}/collect/{link.id}"
    async with get_db_context() as session:
        session.add(link)
        await session.commit()
        return link.url


async def get_user_upload_links(
    user: User, path: str | None = None, *, search: str = "", page: int = 1
) -> tuple[list[UploadLink], int]:
    query = select(UploadLink).where(UploadLink.user_id == user.id)
    if path is not None:
        profile = storage_config.current_profile
        if not profile:
            return [], 0
        query = query.where(
            UploadLink.path == path, UploadLink.profile_id == profile.id
        )
    if search:
        query = query.where(UploadLink.path.contains(search, autoescape=True))
    async with get_db_context() as session:
        total = await session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await session.scalars(
            query.order_by(UploadLink.created_at.desc(), UploadLink.id.desc())
            .offset((page - 1) * SHARES_PER_PAGE)
            .limit(SHARES_PER_PAGE)
        )
        return list(rows), total


async def set_upload_enabled(user: User, link_id: str, enabled: bool) -> bool:
    async with get_db_context() as session:
        result = await session.execute(
            update(UploadLink)
            .where(UploadLink.user_id == user.id, UploadLink.id == link_id)
            .values(enabled=enabled)
        )
        await session.commit()
        return result.rowcount == 1


async def delete_upload_link(user: User, link_id: str) -> bool:
    async with get_db_context() as session:
        result = await session.execute(
            delete(UploadLink).where(
                UploadLink.user_id == user.id, UploadLink.id == link_id
            )
        )
        await session.commit()
        return result.rowcount == 1


async def active_upload_link(link_id: str) -> tuple[UploadLink, User] | None:
    async with get_db_context() as session:
        link = await session.get(UploadLink, link_id)
        if not link or not link.enabled or link.expired or not current_target(link):
            return None
        owner = await UserCRUD.get_by_id(session, link.user_id)
        if not owner or not owner.is_active or owner.must_change_password:
            return None
        return link, owner


async def record_upload_open(link: UploadLink) -> bool:
    """Only new pages consume opens. Allow the last admitted page to finish."""
    if not current_target(link):
        return False
    async with get_db_context() as session:
        result = await session.execute(
            update(UploadLink)
            .where(
                UploadLink.id == link.id,
                UploadLink.enabled.is_(True),
                UploadLink.expires_at.is_(None) | (UploadLink.expires_at > utc_now()),
                UploadLink.max_opens.is_(None)
                | (UploadLink.open_count < UploadLink.max_opens),
            )
            .values(open_count=UploadLink.open_count + 1)
        )
        await session.commit()
        return result.rowcount == 1


@dataclass(frozen=True)
class UploadAdmission:
    link_id: str
    session_id: str
    visitor_id: str | None

    async def authorize(
        self, manager: StorageManager, directory: Path, target: str | None
    ) -> User | None:
        active = await active_upload_link(self.link_id)
        if not active:
            return None
        link, owner = active
        if (
            owner.id != manager.user_id
            or Path(link.path) != directory
            or (not link.anonymous and not self.visitor_id)
            or (
                target is not None
                and not await asyncio.to_thread(
                    valid_folder, manager, link.path, target
                )
            )
        ):
            return None
        return owner
