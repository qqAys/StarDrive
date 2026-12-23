"""Browser uploads stay bound to the page's user, directory and storage profile."""

import asyncio
import re
import secrets
import unicodedata
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from weakref import WeakValueDictionary, ref

from app.config import settings
from app.core.logging import logger
from app.models.user_model import User
from app.services.file_service import (
    StorageManager,
    can_user_store_bytes,
    validate_filename,
)
from app.services.storage_config_service import storage_config, StorageProfileView
from app.services.upload_link_service import UploadAdmission
from app.storage.base import StorageFileNotFoundError
from app.storage.transfer import MultipartUpload, UploadedPart, browser_url


class UploadRejected(Exception):
    """Stable client-facing reason, without backend messages or local paths."""


@dataclass
class UploadDestination:
    manager: StorageManager
    directory: Path
    profile: StorageProfileView | None
    pending: dict[str, "DirectUpload"] = field(default_factory=dict, repr=False)
    controls: int = 0

    on_merge: Callable[[str], None] | None = field(default=None, repr=False)

    admission: UploadAdmission | None = None

    async def check_admission(self, target: str | None = None) -> User:
        admission = self.admission
        if not admission or self.profile is not storage_config.current_profile:
            raise UploadRejected("stale")
        if admission.visitor_id:
            from app import globals

            visitor = await globals.get_user_manager().current_user()
            if (
                not visitor
                or not visitor.is_active
                or visitor.id != admission.visitor_id
            ):
                raise UploadRejected("session")
        owner = await admission.authorize(self.manager, self.directory, target)
        if not owner or self.profile is not storage_config.current_profile:
            raise UploadRejected("stale")
        return owner

    def register(self) -> str:
        key = secrets.token_urlsafe()
        _destinations[key] = self
        return key


# Only the NiceGUI page retains its destination. A key alone grants no access.
_destinations: WeakValueDictionary[str, UploadDestination] = WeakValueDictionary()


class _Writes:
    def __init__(self):
        self.condition = asyncio.Condition()
        self.paths: set[Path] = set()
        self.exclusive = False

    def available(self, path, limited):
        if (
            self.exclusive
            or (limited and self.paths)
            or len(self.paths) >= settings.UPLOAD_CONCURRENCY
        ):
            return False
        return not any(
            path.is_relative_to(other) or other.is_relative_to(path)
            for other in self.paths
        )


_writes: WeakValueDictionary[str, _Writes] = WeakValueDictionary()


@asynccontextmanager
async def _publish(user, path):
    # Quota snapshots must cover publication across tabs and both transports.
    # On unlimited accounts only overlapping paths need to wait for each other.
    writes = _writes.setdefault(user.id, _Writes())
    key = Path(unicodedata.normalize("NFC", path.casefold()))
    limited = (user.quota_bytes or 0) > 0
    async with writes.condition:
        await writes.condition.wait_for(lambda: writes.available(key, limited))
        writes.paths.add(key)
        writes.exclusive = limited
    try:
        yield
    finally:
        async with writes.condition:
            writes.paths.remove(key)
            writes.exclusive = False
            writes.condition.notify_all()


def linked_destination(key: str) -> UploadDestination | None:
    destination = _destinations.get(key)
    return destination if destination and destination.admission else None


def destination_for(key: str, user: User) -> UploadDestination:
    destination = _destinations.get(key)
    if (
        not destination
        or destination.admission
        or destination.manager.user_id != user.id
        or destination.profile is not storage_config.current_profile
    ):
        raise UploadRejected("stale")
    return destination


def upload_path(base: Path, relative: str, *, include_hidden: bool = False) -> str:
    # Check raw segments before pathlib can discard separators or dot segments.
    if base.is_absolute() or ".." in base.parts or "\\" in relative:
        raise UploadRejected("invalid")
    for part in relative.split("/"):
        if (
            part.strip() in {".", ".."}
            or (part.startswith(".") and not include_hidden)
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


def _check_owner(destination, user):
    if (
        destination.profile is not storage_config.current_profile
        or destination.manager.user_id != user.id
    ):
        raise UploadRejected("stale")


async def _check_target(destination, user, path, size, overwrite, directory=False):
    _check_owner(destination, user)
    existing = await asyncio.to_thread(_inspect, destination.manager, path)
    if existing and existing.is_dir != directory:
        raise UploadRejected("typeConflict")
    if directory:
        if size:
            raise UploadRejected("invalid")
    else:
        if existing and not overwrite:
            raise UploadRejected("exists")
        growth = max(0, size - (existing.size if existing else 0))
        if growth:
            allowed, remaining = await can_user_store_bytes(user, growth)
            if not allowed:
                raise UploadRejected("quota", remaining)
    _check_owner(destination, user)
    return existing


async def save_upload(
    destination: UploadDestination,
    user: User,
    relative: str,
    stream: AsyncIterator[bytes] | None,
    size: int,
    *,
    overwrite: bool = False,
    directory: bool = False,
    include_hidden: bool = False,
):
    if destination.admission and (overwrite or include_hidden):
        raise UploadRejected("denied")
    path = upload_path(destination.directory, relative, include_hidden=include_hidden)
    manager = destination.manager
    # Serialize the check and publish across tabs, without blocking other users.
    async with _publish(user, path):
        if destination.admission:
            user = await destination.check_admission(path)
        existing = await _check_target(
            destination, user, path, size, overwrite, directory
        )
        if directory:
            if stream is not None and not existing:
                await asyncio.to_thread(manager.create_directory, path)
            return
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
            if destination.admission:
                # The relay drivers publish only after the producer finishes.
                latest = await destination.check_admission(path)
                await _check_target(destination, latest, path, size, False)

        await manager.upload_file(checked_stream(), path)


# Sign one browser concurrency window at a time, even for multi-terabyte files.
PART_TTL = 900
MAX_PARTS = 10000
MIB = 1024 * 1024


@dataclass
class DirectUpload:
    upload: MultipartUpload
    path: str
    size: int
    overwrite: bool
    token: str = field(default_factory=secrets.token_urlsafe, repr=False)
    next_part: int = 1
    timer: asyncio.TimerHandle | None = None

    @property
    def part_size(self):
        return (
            max(settings.UPLOAD_PART_MIB, (self.size - 1) // (MAX_PARTS * MIB) + 1)
            * MIB
        )

    def length(self, number):
        return min(self.part_size, self.size - (number - 1) * self.part_size)

    def sign_batch(self, site_host: str):
        urls = []
        for _ in range(settings.UPLOAD_PART_CONCURRENCY):
            length = self.length(self.next_part)
            if length <= 0:
                break
            urls.append(
                browser_url(
                    self.upload.sign_part(self.next_part, length, PART_TTL), site_host
                )
            )
            self.next_part += 1
        return {
            "mode": "direct",
            "token": self.token,
            "partSize": self.part_size,
            "urls": urls,
        }

    def verified_parts(self) -> list[UploadedPart]:
        parts = []
        for part in self.upload.list_parts():
            number = len(parts) + 1
            if (
                number >= self.next_part
                or part.number != number
                or not part.etag
                or part.size != self.length(number)
            ):
                raise UploadRejected("length")
            parts.append(part)
        if self.length(len(parts) + 1) > 0:
            raise UploadRejected("length")
        return parts

    async def abort(self):
        try:
            await asyncio.to_thread(self.upload.abort)
        except Exception:
            # SDK exceptions can include signed URLs. Bucket lifecycle is the backstop.
            logger.warning("Multipart cleanup unconfirmed")


async def _expire(destination_ref, pending, generation):
    if pending.timer is not generation:
        return
    destination = destination_ref()
    if destination is not None:
        destination.pending.pop(pending.token, None)
    await pending.abort()


async def _sign(destination, user, pending, site_host):
    try:
        plan = await asyncio.to_thread(pending.sign_batch, site_host)
    except Exception:
        await pending.abort()
        return {"mode": "relay"}
    if destination.profile is not storage_config.current_profile:
        await pending.abort()
        raise UploadRejected("stale")
    # A timer must not extend the lifetime of the page's destination key.
    page = ref(destination)
    timer = asyncio.get_running_loop().call_later(
        PART_TTL * 2,
        lambda: asyncio.create_task(_expire(page, pending, timer)),
    )
    pending.timer = timer
    destination.pending[pending.token] = pending
    return plan


async def direct_upload(
    destination: UploadDestination,
    user: User,
    action: str,
    token: str,
    *,
    site_host: str,
    relative="",
    size=0,
    overwrite=False,
    include_hidden=False,
):
    if destination.admission:
        raise UploadRejected("denied")
    # Claim a slot or consume a token before yielding to another request.
    _check_owner(destination, user)
    if action == "start":
        if (
            len(destination.pending) + destination.controls
            >= settings.UPLOAD_CONCURRENCY
        ):
            return {"mode": "relay"}
    else:
        pending = destination.pending.get(token)
        if not pending or action not in {"parts", "abort", "complete"}:
            raise UploadRejected("stale")
        if action == "parts" and pending.length(pending.next_part) <= 0:
            raise UploadRejected("invalid")
        del destination.pending[token]
        pending.timer.cancel()
        pending.timer = None

    destination.controls += 1
    try:
        if action == "start":
            path = upload_path(
                destination.directory, relative, include_hidden=include_hidden
            )
            await _check_target(destination, user, path, size, overwrite)
            begin = destination.manager.capabilities.direct_upload
            if not begin or not 0 < size <= 5 * 1024**4:
                return {"mode": "relay"}
            try:
                upload = await asyncio.to_thread(begin, path)
            except Exception:
                return {"mode": "relay"}
            return await _sign(
                destination,
                user,
                DirectUpload(upload, path, size, overwrite),
                site_host,
            )

        if action == "parts":
            return await _sign(destination, user, pending, site_host)
        if action == "abort":
            await pending.abort()
            return {"aborted": True}

        async with _publish(user, pending.path):
            return await _complete(destination, user, pending)
    finally:
        destination.controls -= 1


async def _complete(destination, user, pending):
    committed = False
    try:
        try:
            parts = await asyncio.to_thread(pending.verified_parts)
        except UploadRejected:
            raise
        except Exception:
            # Some compatible stores cannot list multipart uploads.
            return {"mode": "relay"}
        await _check_target(
            destination, user, pending.path, pending.size, pending.overwrite
        )
        if destination.on_merge:
            try:
                destination.on_merge(pending.token)
            except Exception:
                # A page may have disconnected. Notification cannot affect publication.
                logger.warning("Upload progress notification unavailable")
        # Never retry via relay after this call: a timeout may mean success.
        try:
            await asyncio.to_thread(pending.upload.complete, parts)
        except Exception:
            raise UploadRejected("interrupted") from None
        committed = True
        return {"saved": True}
    finally:
        if not committed:
            await pending.abort()
