import asyncio
import anyio
import io
import json
import queue
import threading
import sys
import tarfile
import time
from datetime import datetime, timedelta
from numbers import Number
from pathlib import Path
from typing import (
    Dict,
    Optional,
    Generator,
    AsyncIterator,
    List,
    AsyncGenerator,
    Any,
    Iterator,
)

from PIL import Image
from PIL.ExifTags import TAGS, GPSTAGS
from nicegui import app
from sqlalchemy import delete, func, select, update

from app.api import download_form_browser_url_prefix
from app.config import settings
from app.core.i18n import _
from app.core.logging import logger
from app.crud.file_download_crud import FileDownloadCRUD
from app.models.file_download_model import FileDownloadInfo
from app.models.user_model import User
from app.schemas.file_schema import FileMetadata, DirMetadata, FileType, FileSource
from app.security.tokens import create_permanent_share_token, create_token
from app.services.local_db_service import get_db_context
from app.storage.base import StorageBackend, StorageError, StorageFileNotFoundError
from app.storage.transfer import StorageCapabilities
from app.storage.builtin import default_provider
from app.services.storage_config_service import storage_config
from app.ui.components.notify import notify
from app.utils.time import utc_now
from app.utils.size import bytes_to_human_readable


# storage_key = "temp_public_download_key"


def get_file_icon(type_: str, extension: str):
    if type_ == "dir":
        return "folder"  # Folder
    if not extension:
        return "insert_drive_file"
    if not extension.strip():
        return "insert_drive_file"
    else:
        extension = extension.replace(".", "").lower()

        # --- Documents / Text Files ---
        if extension in ["txt", "md", "log", "cfg", "ini", "conf"]:
            return "description"
        elif extension in ["doc", "docx", "odt", "rtf"]:
            return "article"
        elif extension == "pdf":
            return "picture_as_pdf"

        # --- Code / Scripts ---
        elif extension in [
            "py",
            "js",
            "ts",
            "html",
            "css",
            "scss",
            "json",
            "xml",
            "yaml",
            "yml",
            "toml",
            "java",
            "c",
            "cpp",
            "h",
            "hpp",
            "go",
            "rb",
            "php",
            "sh",
            "bat",
        ]:
            return "code"

        # --- Archives / Compressed Files ---
        elif extension in ["zip", "rar", "7z", "tar", "gz", "bz2", "xz", "iso"]:
            return "folder_zip"

        # --- Images ---
        elif extension in [
            "jpg",
            "jpeg",
            "png",
            "gif",
            "svg",
            "ico",
            "bmp",
            "webp",
            "tiff",
        ]:
            return "image"

        # --- Media Files ---
        elif extension in ["mp4", "avi", "mov", "wmv", "flv", "mkv"]:
            return "movie"
        elif extension in ["mp3", "wav", "flac", "ogg", "aac", "m4a"]:
            return "audiotrack"

        # --- Office / Data Files ---
        elif extension in ["xls", "xlsx", "csv", "ods"]:
            return "table_chart"
        elif extension in ["ppt", "pptx", "odp"]:
            return "slideshow"
        elif extension in ["db", "sqlite", "mdb", "accdb"]:
            return "storage"

        # --- Executables / System Files ---
        elif extension in ["exe", "dll", "msi", "app", "apk", "dmg"]:
            return "settings"

        # --- Font Files ---
        elif extension in ["ttf", "otf", "woff", "woff2"]:
            return "font_download"

        # --- Generic / Unknown Files ---
        else:
            return "insert_drive_file"


class AsyncStreamWriter:
    """Bounded thread-to-async channel with explicit completion and cancellation."""

    def __init__(self):
        self.queue = queue.Queue(maxsize=8)
        self.stopped = threading.Event()
        self.done = threading.Event()
        self.error = None

    def write(self, data: bytes):
        for offset in range(0, len(data), 65536):
            while not self.stopped.is_set():
                try:
                    self.queue.put(data[offset : offset + 65536], timeout=0.05)
                    break
                except queue.Full:
                    continue
            else:
                raise InterruptedError("Archive consumer disconnected")
        return len(data)

    def flush(self):
        pass

    def close(self):
        self.done.set()

    async def __aiter__(self):
        while True:
            if self.error is not None:
                raise self.error
            try:
                chunk = self.queue.get_nowait()
            except queue.Empty:
                if self.done.is_set():
                    return
                await asyncio.sleep(0.01)
            else:
                yield chunk


class _StreamReader(io.RawIOBase):
    """Adapt a byte iterator to the file interface expected by tarfile."""

    def __init__(self, chunks: Iterator[bytes], stopped: threading.Event):
        self._stopped = stopped
        self._chunks = iter(chunks)
        self._buffer = b""

    def readable(self) -> bool:
        return True

    def close(self):
        try:
            close = getattr(self._chunks, "close", None)
            if close:
                close()
        finally:
            super().close()

    def readinto(self, buffer) -> int:
        wanted = len(buffer)
        while len(self._buffer) < wanted:
            if self._stopped.is_set():
                raise InterruptedError("Archive consumer disconnected")
            try:
                self._buffer += next(self._chunks)
            except StopIteration:
                break
        data, self._buffer = self._buffer[:wanted], self._buffer[wanted:]
        buffer[: len(data)] = data
        return len(data)


class BackendNotFoundError(Exception):
    """Exception raised when a storage backend is not found."""


class StorageManager:
    """
    Storage Manager: responsible for registering, switching, and delegating all storage operations
    to the currently active backend.
    """

    def __init__(
        self,
        root_path: str | Path | None = None,
        *,
        backend: StorageBackend | None = None,
    ):
        self._backends: Dict[str, StorageBackend] = {}
        self._current_backend_name: Optional[str] = None
        if backend is None:
            backend = default_provider.build_root(root_path)
        self.register_backend(backend.name, backend)

    @property
    def local_path(self):
        return self._get_current_backend().local_path

    def close(self):
        for backend in self._backends.values():
            backend.close()

    def register_backend(self, name: str, backend_instance: StorageBackend):
        """
        Register a new storage backend.

        :param name: Unique identifier for the storage backend.
        :param backend_instance: Instance implementing the StorageBackend interface.
        """
        if not isinstance(backend_instance, StorageBackend):
            raise TypeError(
                _(
                    "The object '{class_name}' does not implement the StorageBackend interface."
                ).format(class_name=backend_instance.__class__.__name__)
            )
        if name in self._backends:
            raise ValueError(
                _("Storage backend '{name}' already exists.").format(name=name)
            )
        self._backends[name] = backend_instance
        logger.debug(
            _("Storage backend '{name}' has been registered.").format(name=name)
        )

    def list_backends(self) -> list[str]:
        """Return a list of names of all registered storage backends."""
        return list(self._backends.keys())

    def set_current_backend(self, name: str):
        """
        Switch to the specified storage backend as the current one.
        Raises BackendNotFoundError if the backend is not registered.
        """
        if name in self._backends:
            self._current_backend_name = name
            logger.debug(
                _("Current storage backend has been switched to '{name}'.").format(
                    name=name
                )
            )
        else:
            raise BackendNotFoundError(
                _("Storage backend '{name}' is not registered.").format(name=name)
            )

    def _get_current_backend(self) -> StorageBackend:
        """
        Retrieve the currently active storage backend instance.
        Raises BackendNotFoundError if no valid backend is set.
        """
        if (
            not self._current_backend_name
            or self._current_backend_name not in self._backends
        ):
            raise BackendNotFoundError(
                _(
                    "The current storage backend is not set or cannot be found. "
                    "Please call set_current_backend() first."
                )
            )
        return self._backends[self._current_backend_name]

    @property
    def capabilities(self) -> StorageCapabilities:
        if not settings.DIRECT_TRANSFER:
            return StorageCapabilities()
        return self._get_current_backend().capabilities

    @property
    def backend_name(self) -> str:
        self._get_current_backend()
        return self._current_backend_name

    # Proxy methods

    def exists(self, remote_path: str) -> bool:
        """Check whether the given remote path (file or directory) exists."""
        backend = self._get_current_backend()
        return backend.exists(remote_path)

    def get_full_path(self, remote_path: str) -> Path:
        """Get the full local path corresponding to the given remote path."""
        backend = self._get_current_backend()
        return backend.get_full_path(remote_path)

    async def upload_file(
        self, file_object: AsyncIterator[bytes], remote_path: str
    ) -> bool:
        """Upload a file using a streaming approach."""
        backend = self._get_current_backend()
        await backend.upload_file(file_object, remote_path)
        return True

    def download_file(self, remote_path: str):
        """Download a file."""
        backend = self._get_current_backend()
        return backend.download_file(remote_path)

    def download_file_with_stream(
        self, remote_path: str, offset: int = 0, length: int | None = None
    ) -> Generator[bytes, None, None]:
        """Stream-download a file in chunks."""
        backend = self._get_current_backend()
        if offset == 0 and length is None:
            stream = backend.download_file_with_stream(remote_path)
        else:
            stream = backend.download_file_with_stream(remote_path, offset, length)
        try:
            yield from stream
        finally:
            close = getattr(stream, "close", None)
            if close:
                close()

    def validate_archive_paths(self, relative_paths: list[str], base_dir_path: str):
        if not relative_paths or not isinstance(base_dir_path, str):
            raise ValueError("Invalid archive selection")
        for path in relative_paths:
            if not isinstance(path, str) or not path or ".." in Path(path).parts:
                raise ValueError("Invalid archive path")
            Path(path).relative_to(base_dir_path)
            self.get_file_metadata(path)

    async def download_file_with_compressed_stream(
        self,
        relative_paths: List[str],
        base_dir_path: str,
        *,
        include_hidden: bool = True,
    ) -> AsyncGenerator[bytes, None]:
        """
        Stream-compress and download multiple files as a tar.gz archive.
        """
        self.validate_archive_paths(relative_paths, base_dir_path)
        writer = AsyncStreamWriter()
        loop = asyncio.get_running_loop()
        archived_paths: set[Path] = set()

        def add_entry(tar: tarfile.TarFile, path: str, arcname: str):
            if writer.stopped.is_set():
                raise InterruptedError("Archive consumer disconnected")
            normalized_path = Path(path)
            if normalized_path in archived_paths:
                return
            metadata = self.get_file_metadata(path)
            archived_paths.add(normalized_path)
            if isinstance(metadata, DirMetadata):
                info = tarfile.TarInfo(arcname.rstrip("/") + "/")
                info.type = tarfile.DIRTYPE
                info.mtime = int(metadata.modified_at or time.time())
                tar.addfile(info)
                for child in self.list_files(path):
                    if not include_hidden and child.name.startswith("."):
                        continue
                    add_entry(tar, child.path, f"{arcname.rstrip('/')}/{child.name}")
                return
            info = tarfile.TarInfo(arcname)
            info.size = metadata.size
            info.mtime = int(metadata.modified_at or time.time())
            with io.BufferedReader(
                _StreamReader(self.download_file_with_stream(path), writer.stopped)
            ) as stream:
                tar.addfile(info, stream)

        def tar_worker():
            try:
                with tarfile.open(
                    mode="w|gz",
                    fileobj=writer,
                    format=tarfile.PAX_FORMAT,
                    bufsize=settings.STREAM_CHUNK_SIZE,
                ) as tar:
                    for rel in relative_paths:
                        if not self.exists(rel):
                            raise FileNotFoundError(rel)
                        arcname = str(Path(rel).relative_to(base_dir_path))
                        add_entry(tar, rel, arcname)
            except BaseException as exc:
                writer.error = exc
            finally:
                writer.close()

        task = loop.run_in_executor(None, tar_worker)
        try:
            async for chunk in writer:
                yield chunk
            await task
            if writer.error is not None:
                raise writer.error
        finally:
            writer.stopped.set()
            with anyio.CancelScope(shield=True):
                await asyncio.shield(task)

    def delete_file(self, remote_path: str) -> bool:
        """Delete a remote file."""
        backend = self._get_current_backend()
        backend.delete_file(remote_path)
        return True

    def iter_directory(self, remote_path):
        """An owned, single-pass iterator. Older drivers retain snapshot semantics."""
        backend = self._get_current_backend()
        stream = getattr(backend, "iter_directory", None)
        return stream(remote_path) if stream else iter(self.list_files(remote_path))

    def list_files(self, remote_path: str) -> list[FileMetadata | DirMetadata]:
        """List metadata of files and directories under the given remote path."""
        backend = self._get_current_backend()
        return backend.list_files(remote_path)

    def create_directory(self, remote_path: str) -> bool:
        """Create a remote directory."""
        backend = self._get_current_backend()
        backend.create_directory(remote_path)
        return True

    def delete_directory(self, remote_path: str) -> bool:
        """Delete a remote directory."""
        backend = self._get_current_backend()
        backend.delete_directory(remote_path)
        return True

    def move_file(self, src_path: str, dest_path: str) -> bool:
        """Move a file or directory."""
        backend = self._get_current_backend()
        backend.move_file(src_path, dest_path)
        return True

    def copy_file(self, src_path: str, dest_path: str) -> bool:
        """Copy a file."""
        backend = self._get_current_backend()
        backend.copy_file(src_path, dest_path)
        return True

    def get_file_metadata(self, remote_path: str) -> FileMetadata | DirMetadata:
        """Retrieve metadata for a single file or directory."""
        backend = self._get_current_backend()
        return backend.get_file_metadata(remote_path)

    async def get_directory_size(self, remote_path: str) -> int:
        backend = self._get_current_backend()
        return await backend.get_directory_size(remote_path)

    def iter_search_entries(self, remote_path: str, cancelled):
        return self._get_current_backend().iter_search_entries(remote_path, cancelled)

    async def search(
        self, query: str, remote_path: str, offset: int, limit: int
    ) -> list[FileMetadata | DirMetadata]:
        backend = self._get_current_backend()
        return await backend.search(query, remote_path, offset, limit)


def create_user_storage_manager(user_id: str) -> StorageManager:
    backend = storage_config.build_backend(user_id)
    manager = StorageManager(backend=backend)
    manager.user_id = user_id
    manager.set_current_backend(backend.name)
    return manager


async def get_user_storage_usage(user_id: str) -> int:
    manager = create_user_storage_manager(user_id)
    try:
        return await manager.get_directory_size(".")
    finally:
        manager.close()


async def can_user_store_bytes(user: User, incoming_bytes: int) -> tuple[bool, int]:
    quota = user.quota_bytes or 0
    if quota <= 0:
        return True, 0
    used = await get_user_storage_usage(user.id)
    remaining = max(0, quota - used)
    return incoming_bytes <= remaining, remaining


async def generate_download_url(
    target_path: str | list[str],
    name: str | list[str],
    type_: FileType,
    source: FileSource,
    current_user: User = None,
    expire_datetime_utc: Optional[datetime] = None,
    expire_days: Optional[int] = None,
    share_id: str = None,
    access_code: str = None,
    base_path: str = None,
    never_expires: bool = False,
    anonymous: bool = False,
    max_opens: int | None = None,
) -> str | None:
    """
    Generate a secure, time-limited download URL for a file or folder.
    """
    if isinstance(target_path, list):
        if (
            not target_path
            or any(not isinstance(path, str) or not path for path in target_path)
            or not isinstance(name, list)
            or len(name) != len(target_path)
            or any(not isinstance(part, str) or not part for part in name)
            or source != FileSource.DOWNLOAD
        ):
            raise ValueError("Invalid batch download selection")
        type_ = FileType.MIXED
        target_path = json.dumps({"version": 1, "paths": target_path})
        name = "bulk_download"
    elif (
        not isinstance(target_path, str)
        or not isinstance(name, str)
        or type_ == FileType.MIXED
    ):
        raise ValueError("Invalid download selection")

    if max_opens is not None and (
        source != FileSource.SHARE
        or type(max_opens) is not int
        or not 1 <= max_opens <= 2**53 - 1
    ):
        raise ValueError("Invalid share open limit")

    if source == FileSource.SHARE and not app.storage.general.get("service_url"):
        notify.error(
            _(
                "Service URL is not configured. Please set it in the console before sharing files."
            )
        )
        return None

    current_time_utc = datetime.now(settings.SYSTEM_DEFAULT_TIMEZONE)
    this_url_ttl: Optional[datetime] = None

    if never_expires:
        if (
            source != FileSource.SHARE
            or expire_datetime_utc is not None
            or expire_days is not None
        ):
            raise ValueError("Only shares without a deadline can be permanent")
    elif isinstance(expire_days, int) and expire_days > 0:
        this_url_ttl = current_time_utc + timedelta(days=expire_days)
    elif isinstance(expire_datetime_utc, datetime):
        this_url_ttl = expire_datetime_utc
    elif expire_datetime_utc is None and expire_days is None:
        # Use default TTL from config for regular downloads
        this_url_ttl = current_time_utc + settings.DEFAULT_DOWNLOAD_LINK_TTL
    else:
        raise ValueError("Invalid expiration")

    async with get_db_context() as session:
        owner_user_id = current_user.id if current_user else None
        if share_id:
            source_download = await FileDownloadCRUD.get(
                session=session, file_download_id=share_id
            )
            if (
                source != FileSource.DOWNLOAD
                or not source_download
                or not source_download.allows_download(target_path, type_)
            ):
                return None
            owner_user_id = source_download.user_id
            base_path = source_download.path

        download_info = await FileDownloadCRUD.create(
            session=session,
            name=name,
            type=type_,
            path=target_path,
            base_path=base_path or app.storage.user.get("last_path", "."),
            user=owner_user_id,
            share_id=share_id,
            access_code=access_code,
            anonymous=anonymous and source == FileSource.SHARE,
            max_opens=max_opens,
            source=source,
            expires_at=this_url_ttl,
        )

        payload = {"download_id": download_info.id}
        expires_delta = None
        if this_url_ttl:
            expires_delta = this_url_ttl - current_time_utc

        if source == FileSource.DOWNLOAD:
            token = create_token(
                payload,
                expires_delta=expires_delta or settings.DEFAULT_DOWNLOAD_LINK_TTL,
            )
            url = f"/api/{download_form_browser_url_prefix}/{token}"
        elif source == FileSource.SHARE:
            token = (
                create_permanent_share_token(download_info.id)
                if never_expires
                else create_token(payload, expires_delta=expires_delta)
            )
            server_url_prefix = app.storage.general["service_url"].rstrip("/")
            url = f"{server_url_prefix}/share/{token}"
        else:
            raise ValueError("Invalid source")

        await FileDownloadCRUD.update_url(
            session=session, file_download_id=download_info.id, url=url
        )

        return url


async def get_download_info(download_id: str) -> Optional[FileDownloadInfo]:
    """Retrieve information about a download link by its ID."""
    async with get_db_context() as session:
        return await FileDownloadCRUD.get(session=session, file_download_id=download_id)


def owned_shares(user: User):
    return (
        FileDownloadInfo.user_id == user.id,
        FileDownloadInfo.source == FileSource.SHARE,
    )


async def record_share_open(share_id: str) -> bool:
    """Admit a page once. Descendant operations reuse this admission."""
    info = FileDownloadInfo
    async with get_db_context() as session:
        result = await session.execute(
            update(info)
            .where(
                info.id == share_id,
                info.source == FileSource.SHARE,
                info.user_id.is_not(None),
                info.enabled.is_(True),
                info.expires_at.is_(None) | (info.expires_at > utc_now()),
                info.max_opens.is_(None) | (info.open_count < info.max_opens),
            )
            .values(open_count=info.open_count + 1)
        )
        await session.commit()
        return result.rowcount == 1


async def set_share_enabled(user: User, share_id: str, enabled: bool) -> bool:
    async with get_db_context() as session:
        result = await session.execute(
            update(FileDownloadInfo)
            .where(*owned_shares(user), FileDownloadInfo.id == share_id)
            .values(enabled=enabled)
        )
        await session.commit()
        return result.rowcount == 1


async def invalid_share_ids(
    user: User, manager: StorageManager
) -> tuple[list[str], bool]:
    """Check each distinct target once, without holding a DB connection during I/O."""
    if manager.user_id != user.id:
        raise ValueError("Share owner mismatch")
    async with get_db_context() as session:
        links = (
            await session.scalars(select(FileDownloadInfo).where(*owned_shares(user)))
        ).all()

    def check():
        invalid = []
        types = {}
        unknown = object()
        incomplete = False
        for link in links:
            if link.expired or link.exhausted or not link.url:
                invalid.append(link.id)
                continue
            if link.path not in types:
                try:
                    types[link.path] = manager.get_file_metadata(link.path).type
                except StorageFileNotFoundError:
                    types[link.path] = None
                except (OSError, StorageError):
                    incomplete = True
                    types[link.path] = unknown
            if types[link.path] not in (unknown, link.type):
                invalid.append(link.id)
        return invalid, incomplete

    return await asyncio.to_thread(check)


async def revoke_share_records(
    session, owner_id: str, share_ids: list[str], *conditions
) -> int:
    """Delete matching shares and their downloads in the caller's transaction."""
    match = (
        FileDownloadInfo.source == FileSource.SHARE,
        FileDownloadInfo.user_id == owner_id,
        FileDownloadInfo.id.in_(share_ids),
        *conditions,
    )
    shares = select(FileDownloadInfo.id).where(*match)
    await session.execute(
        delete(FileDownloadInfo).where(FileDownloadInfo.share_id.in_(shares))
    )
    result = await session.execute(delete(FileDownloadInfo).where(*match))
    return result.rowcount


async def delete_share_links(user: User, share_ids: list[str]) -> int:
    """Revoke downloads and owned shares in one transaction, even across pages."""
    count = 0
    async with get_db_context() as session:
        for start in range(0, len(share_ids), 500):
            count += await revoke_share_records(
                session, user.id, share_ids[start : start + 500]
            )
        await session.commit()
    return count


async def delete_share_link(user: User, share_id: str) -> bool:
    return await delete_share_links(user, [share_id]) == 1


SHARES_PER_PAGE = 10


async def get_user_share_links(
    user: User, path: str | None = None, *, search: str = "", page: int = 1
) -> tuple[list[FileDownloadInfo], int]:
    async with get_db_context() as session:
        query = select(FileDownloadInfo).where(*owned_shares(user))
        if path is not None:
            query = query.where(FileDownloadInfo.path == path)
        if search:
            query = query.where(FileDownloadInfo.path.contains(search, autoescape=True))
        total = await session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await session.scalars(
            query.order_by(
                FileDownloadInfo.created_at.desc(), FileDownloadInfo.id.desc()
            )
            .offset((page - 1) * SHARES_PER_PAGE)
            .limit(SHARES_PER_PAGE)
        )
        return list(rows), total


def set_user_last_path(path):
    """Record the last accessed path for the current user."""
    app.storage.user["last_path"] = str(path)


def get_user_last_path() -> str | None:
    """Retrieve the last accessed path for the current user."""
    return app.storage.user.get("last_path", None)


WINDOWS_FORBIDDEN_CHARS = r'<>:"|?*'
# Note: '/' and '\' are excluded here because they serve as path separators when `allow_subdirs=True`.

# For single filenames, all these characters are forbidden.
# However, for path parsing compatibility, ':' and path separators are handled separately by PurePath.
FULL_FORBIDDEN_CHARS = r'<>:"/\\|?*'

WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

MAX_FILENAME_LENGTH = 255


def is_windows_reserved(name_part: str) -> bool:
    """
    Check if a filename component matches a Windows-reserved name (with or without extension).
    """
    name_part = name_part.upper().strip()
    # Check exact reserved names (e.g., "CON")
    if name_part in WINDOWS_RESERVED_NAMES:
        return True
    # Check reserved names with extensions (e.g., "CON.TXT")
    if "." in name_part:
        base_name = name_part.split(".", 1)[0]
        if base_name in WINDOWS_RESERVED_NAMES:
            return True
    return False


def validate_filename(name: str, allow_subdirs: bool = False) -> tuple[bool, str]:
    """
    Cross-platform validation for file or directory names.

    :param name: User-provided name.
    :param allow_subdirs: Whether to allow path separators to create subdirectories.
    :return: A tuple (is_valid: bool, message: str).
    """
    # 1. Basic checks
    if not name or not name.strip():
        return False, _("Name cannot be empty or consist only of spaces.")
    name = name.strip()

    # 2. Length check
    if len(name) > MAX_FILENAME_LENGTH:
        return False, _("Name is too long (maximum {max_length} characters).").format(
            max_length=MAX_FILENAME_LENGTH
        )

    # 3. Path parsing and traversal checks (only if subdirectories are allowed)
    if allow_subdirs:
        if name.startswith("/") or name.startswith("\\"):
            return False, _(
                "Name must be a relative path and cannot start with a path separator."
            )
        try:
            path = Path(name)
        except Exception:
            return False, _("Invalid path format.")

        # Prevent directory traversal
        if ".." in path.parts:
            return False, _(
                "Name cannot contain '..' to navigate outside the base directory."
            )

        # Prevent absolute paths
        if path.is_absolute():
            return False, _(
                "Name must be a relative path and cannot start with a path separator or drive letter."
            )

        parts_to_check = path.parts
        chars_to_check = WINDOWS_FORBIDDEN_CHARS
    else:
        parts_to_check = [name]
        chars_to_check = FULL_FORBIDDEN_CHARS

    # 4. Platform-specific validation
    is_win = sys.platform.startswith("win")

    for part in parts_to_check:
        if not part:
            continue  # Skip empty parts (e.g., from "a//b")

        # Linux/Unix: disallow '/' in single filenames
        if not is_win and not allow_subdirs and "/" in part:
            return False, _("Name cannot contain '/' on Linux/Unix systems.")

        # Windows: forbidden characters
        if is_win:
            if any(char in part for char in chars_to_check):
                return False, _(
                    "Name cannot contain any of the following characters: {forbidden_chars}"
                ).format(forbidden_chars=chars_to_check)

            # Reserved names
            if is_windows_reserved(part):
                return False, _(
                    "The name segment '{segment}' is a reserved system name on Windows."
                ).format(segment=part)

            # Cannot end with space or dot
            if part.endswith(".") or part.endswith(" "):
                return False, _(
                    "Name segments cannot end with a space or a dot on Windows."
                )

    return True, _("Name is valid.")


def rational_to_float(value):
    """EXIF Rational / number → float | None"""
    if value is None:
        return None
    try:
        if hasattr(value, "numerator") and hasattr(value, "denominator"):
            return value.numerator / value.denominator if value.denominator else None
        if isinstance(value, Number):
            return float(value)
    except Exception:
        pass
    return None


def format_exposure_time(value):
    t = rational_to_float(value)
    if not t or t <= 0:
        return None
    if t >= 1:
        return f"{t:.1f} s"
    return f"1/{round(1 / t)} s"


# ============================================================
# GPS helpers
# ============================================================


def dms_to_decimal(dms, ref):
    """(deg, min, sec) + N/S/E/W → decimal degrees"""
    if not dms or not ref:
        return None
    try:
        deg, minute, sec = dms
        value = float(deg) + float(minute) / 60 + float(sec) / 3600
        if ref in ("S", "W"):
            value = -value
        return round(value, 6)
    except Exception:
        return None


def extract_gps_coordinates(gps: dict) -> tuple[float | None, float | None]:
    lat = dms_to_decimal(
        gps.get("GPSLatitude"),
        gps.get("GPSLatitudeRef"),
    )
    lon = dms_to_decimal(
        gps.get("GPSLongitude"),
        gps.get("GPSLongitudeRef"),
    )
    return lat, lon


def bearing_to_text(deg):
    if deg is None:
        return None
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return dirs[int((deg + 22.5) // 45) % 8]


def gps_to_ui_fields(gps: dict) -> dict:
    lat, lon = extract_gps_coordinates(gps)

    direction = gps.get("GPSImgDirection")
    direction_text = bearing_to_text(direction)

    ui = {
        "Latitude": lat,
        "Longitude": lon,
        "Altitude": (
            f"{float(gps.get('GPSAltitude')):.1f} m"
            if gps.get("GPSAltitude") is not None
            else None
        ),
        "Speed": (
            f"{float(gps.get('GPSSpeed')):.1f} km/h"
            if gps.get("GPSSpeed") is not None
            else None
        ),
        "Direction": (
            f"{float(direction):.1f}° ({direction_text})"
            if direction is not None
            else None
        ),
        "Position accuracy": (
            f"±{float(gps.get('GPSHPositioningError')):.1f} m"
            if gps.get("GPSHPositioningError") is not None
            else None
        ),
    }

    return {k: v for k, v in ui.items() if v not in (None, "", {}, [])}


def get_image_info(image_path: Path, display_name: str) -> dict:
    image_path = Path(image_path)

    info: Dict[str, Any] = {
        _("File name"): image_path.name,
        _("Path"): display_name,
        _("File size"): bytes_to_human_readable(image_path.stat().st_size),
    }

    if image_path.suffix.lower() == ".svg":
        info[_("Format")] = "SVG"
        info[_("Type")] = "Vector image"
        return info

    try:
        with Image.open(image_path) as img:
            # 基础图像信息
            info.update(
                {
                    _("Format"): img.format,
                    _("Size"): f"{img.width} × {img.height}",
                    _("Color mode"): img.mode,
                }
            )

            if "dpi" in img.info:
                info[_("DPI")] = img.info["dpi"]

            exif_raw = img.getexif()
            if not exif_raw:
                return info

            # EXIF
            exif = {
                TAGS.get(tag_id, tag_id): value for tag_id, value in exif_raw.items()
            }

            # 拍摄信息
            info.update(
                {
                    _("Camera make"): exif.get("Make"),
                    _("Camera model"): exif.get("Model"),
                    _("Lens model"): exif.get("LensModel"),
                    _("Software"): exif.get("Software"),
                    _("Date taken"): exif.get("DateTimeOriginal"),
                    _("Date modified"): exif.get("DateTime"),
                }
            )

            # GPS
            try:
                gps_ifd = exif_raw.get_ifd(0x8825)
                if gps_ifd:
                    gps_raw = {GPSTAGS.get(k, k): v for k, v in gps_ifd.items()}
                    info[_("GPS")] = gps_to_ui_fields(gps_raw)
            except Exception:
                pass

    except Exception as e:
        pass

    return {k: v for k, v in info.items() if v not in (None, "", {}, [])}
