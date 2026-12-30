from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import AsyncIterator, Iterator

from app.storage.transfer import StorageCapabilities
from app.schemas.file_schema import FileMetadata, DirMetadata


# Base exception for storage-related errors
class StorageError(Exception):
    """Base exception class for all storage backend errors."""


# Configuration and connectivity exceptions
class StorageConfigurationError(StorageError):
    """Raised when the storage backend is misconfigured."""


class StorageConnectionError(StorageError):
    """Raised when the storage backend cannot establish a connection."""


class StorageAuthenticationError(StorageError):
    """Raised when authentication to the storage backend fails."""


# File system-level exceptions
class StorageFileError(StorageError):
    """Base exception for file or directory operation errors."""


class StorageFileNotFoundError(StorageFileError):
    """Raised when a requested file or directory does not exist."""


class StorageFileExistsError(StorageFileError):
    """Raised when attempting to create a file or directory that already exists."""


class StorageIsADirectoryError(StorageFileError):
    """Raised when a file operation is applied to a directory."""


class StorageNotADirectoryError(StorageFileError):
    """Raised when a directory operation is applied to a file."""


class StoragePermissionError(StorageFileError):
    """Raised when the operation is denied due to insufficient permissions."""


def validate_user_id(user_id: str) -> None:
    if not user_id or user_id in {".", ".."} or any(c in user_id for c in "/\\\0"):
        raise StoragePermissionError("Invalid storage user")


class StorageBackend(ABC):
    """
    One instance per user root. Paths are relative, with "." denoting root.
    Reject escapes with StoragePermissionError. Translate SDK failures to StorageError.
    Only upload_file, search and get_directory_size are async. Move blocking SDK work
    off the event loop. Streams own their handles and release them on close or error.
    Expose local_path as a callable only for safe, directly readable local files.
    """

    name: str
    capabilities = StorageCapabilities()

    local_path = None

    def close(self) -> None:
        """Release owned resources after the last stream or transfer, idempotently."""

    @abstractmethod
    def exists(self, remote_path: str) -> bool:
        """
        Check whether a file or directory exists at the given path.
        """

    @abstractmethod
    def get_full_path(self, remote_path: str) -> Path | str:
        """
        Return the absolute or normalized full path for the given remote path.
        """

    @abstractmethod
    async def upload_file(
        self, file_object: AsyncIterator[bytes], remote_path: str
    ) -> None:
        """
        Upload a file from an async byte stream to the specified remote path.
        """

    @abstractmethod
    def download_file(self, remote_path: str) -> bytes | Path:
        """
        Legacy convenience method returning bytes or a local Path. Prefer streams.
        """

    @abstractmethod
    def download_file_with_stream(
        self, remote_path: str, offset: int = 0, length: int | None = None
    ) -> Iterator[bytes]:
        """
        Yield a file byte stream. ``offset`` and ``length`` support HTTP Range
        responses without requiring a backend to materialize a local file.
        Range is [offset, offset + length), None reads to EOF, zero reads no bytes.
        Negative values raise ValueError. Callers close streams on early exit.
        """

    @abstractmethod
    def delete_file(self, remote_path: str) -> None:
        """
        Delete the file at the specified path.
        Raises StorageFileNotFoundError if the file does not exist.
        """

    @abstractmethod
    def list_files(self, remote_path: str) -> list[FileMetadata | DirMetadata]:
        """
        List all items (files and directories) in the specified directory.
        Returns a list of metadata objects.
        """

    @abstractmethod
    def create_directory(self, remote_path: str) -> None:
        """
        Create a new directory at the specified path.
        Existing directory markers may be idempotent. Check conflicts before writing.
        """

    @abstractmethod
    def delete_directory(self, remote_path: str) -> None:
        """
        Delete a directory and its contents. Partial failure may leave some entries.
        Raises StorageFileNotFoundError if the directory does not exist.
        """

    @abstractmethod
    def move_file(self, src_path: str, dest_path: str) -> None:
        """
        Move or rename a file or directory from src_path to dest_path.
        """

    @abstractmethod
    def copy_file(self, src_path: str, dest_path: str) -> None:
        """
        Copy a file from src_path to dest_path.
        """

    @abstractmethod
    def get_file_metadata(self, remote_path: str) -> FileMetadata | DirMetadata:
        """
        Retrieve metadata (e.g., size, type, modification time) for the item at the given path.
        """

    @abstractmethod
    async def get_directory_size(self, remote_path: str) -> int:
        """
        Calculate and return the total size (in bytes) of all files within a directory recursively.
        """

    def iter_search_entries(
        self, remote_path: str, cancelled: Callable[[], bool]
    ) -> Iterator[FileMetadata | DirMetadata]:
        """Yield descendants once, including folders regardless of the search filters."""
        root = PurePosixPath(remote_path.lstrip("/"))
        if ".." in root.parts:
            raise StoragePermissionError("Invalid search root")
        pending = deque([root])
        listing = getattr(self, "iter_directory", self.list_files)
        while pending and not cancelled():
            parent = pending.popleft()
            entries = iter(listing(str(parent)))
            try:
                for item in entries:
                    child = PurePosixPath(item.path)
                    if (
                        child.parent != parent
                        or not child.name
                        or child.name != item.name
                        or child.name == ".."
                    ):
                        raise StoragePermissionError("Unexpected search entry")
                    if item.is_dir:
                        pending.append(child)
                    yield item
                    if cancelled():
                        return
            finally:
                if hasattr(entries, "close"):
                    entries.close()

    @abstractmethod
    async def search(
        self, query: str, remote_path: str, offset: int, limit: int
    ) -> list[FileMetadata | DirMetadata]:
        """
        Search for files and directories matching the query within the given path.
        Supports pagination via offset and limit.
        """
