"""Browser uploads stay bound to the page's user, directory and storage profile."""

import asyncio
import re
import secrets
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from weakref import WeakValueDictionary

from app.models.user_model import User
from app.services.file_service import (
    StorageManager,
    can_user_store_bytes,
    validate_filename,
)
from app.services.storage_config_service import storage_config, StorageProfileView
from app.storage.base import StorageFileNotFoundError


class UploadRejected(Exception):
    """Stable client-facing reason, without backend messages or local paths."""


@dataclass
class UploadDestination:
    manager: StorageManager
    directory: Path
    profile: StorageProfileView | None

    def register(self) -> str:
        key = secrets.token_urlsafe()
        _destinations[key] = self
        return key


# Only the NiceGUI page retains its destination. A key alone grants no access.
_destinations: WeakValueDictionary[str, UploadDestination] = WeakValueDictionary()
_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def destination_for(key: str, user: User) -> UploadDestination:
    destination = _destinations.get(key)
    if (
        not destination
        or destination.manager.user_id != user.id
        or destination.profile is not storage_config.current_profile
    ):
        raise UploadRejected("stale")
    return destination


def upload_path(base: Path, relative: str) -> str:
    # Check raw segments before pathlib can discard separators or dot segments.
    if base.is_absolute() or ".." in base.parts or "\\" in relative:
        raise UploadRejected("invalid")
    for part in relative.split("/"):
        if (
            part.startswith(".")
            or re.match(r"^[a-zA-Z]:", part)
            or any(ord(char) < 32 for char in part)
            or not validate_filename(part)[0]
        ):
            raise UploadRejected("invalid")
    return (base / relative).as_posix()


def _metadata(manager: StorageManager, path: str):
    try:
        return manager.get_file_metadata(path)
    except StorageFileNotFoundError:
        return None


def _inspect(manager: StorageManager, path: str):
    # Object stores allow a file and a directory prefix with the same name.
    # Stop at the first absent parent. Deeper descendants cannot exist there.
    parts = path.split("/")
    for index in range(1, len(parts)):
        parent = _metadata(manager, "/".join(parts[:index]))
        if parent is None:
            return None
        if not parent.is_dir:
            raise UploadRejected("typeConflict")
    return _metadata(manager, path)


async def save_upload(
    destination: UploadDestination,
    user: User,
    relative: str,
    stream: AsyncIterator[bytes] | None,
    size: int,
    *,
    overwrite: bool = False,
    directory: bool = False,
):
    path = upload_path(destination.directory, relative)
    manager = destination.manager
    # Serialize the check and publish across tabs, without blocking other users.
    async with _locks.setdefault(user.id, asyncio.Lock()):
        if (
            destination.profile is not storage_config.current_profile
            or manager.user_id != user.id
        ):
            raise UploadRejected("stale")
        existing = await asyncio.to_thread(_inspect, manager, path)
        if existing and existing.is_dir != directory:
            raise UploadRejected("typeConflict")
        if directory:
            if size:
                raise UploadRejected("invalid")
            if stream is not None and not existing:
                await asyncio.to_thread(manager.create_directory, path)
            return
        if existing and not overwrite:
            raise UploadRejected("exists")
        growth = max(0, size - (existing.size if existing else 0))
        if growth:
            allowed, remaining = await can_user_store_bytes(user, growth)
            if not allowed:
                raise UploadRejected("quota", remaining)

        if stream is None:
            return

        async def checked_stream():
            received = 0
            async for chunk in stream:
                received += len(chunk)
                if received > size:
                    raise UploadRejected("length")
                yield chunk
            if received != size:
                raise UploadRejected("length")

        await manager.upload_file(checked_stream(), path)
