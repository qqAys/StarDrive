"""Shared object key, listing and metadata semantics. Drivers map SDK errors."""

import asyncio
from abc import abstractmethod
from datetime import datetime, timezone
from pathlib import PurePosixPath

from app.schemas.file_schema import DirMetadata, FileMetadata
from app.storage.base import (
    StorageBackend,
    StorageError,
    StorageFileNotFoundError,
    StorageNotADirectoryError,
    StoragePermissionError,
)
from app.storage.transfer import StorageCapabilities, browser_url


class ObjectStorage(StorageBackend):
    CHUNK_SIZE = 1024 * 1024
    SEARCH_MAX_RESULTS = 2000

    @abstractmethod
    def _head(self, key):
        """Return content_length and last_modified or raise StorageFileNotFoundError."""

    @abstractmethod
    def _list_pages(self, prefix, delimiter=None):
        """Yield pages of contents (key, size, last_modified) and common_prefixes."""

    @abstractmethod
    def _is_dir(self, remote_path):
        """Include the virtual root and empty directory markers."""

    @abstractmethod
    def _delete_keys(self, keys):
        """Confirm all requested deletions, raising on partial success."""

    @abstractmethod
    def _copy_key(self, source, destination):
        """Copy one fully qualified key within the same user root."""

    @staticmethod
    def _join(*parts: str) -> str:
        return "/".join(str(part).strip("/") for part in parts if str(part).strip("/"))

    def _path(self, remote_path: str, directory: bool = False) -> str:
        raw = str(remote_path or "").replace("\\", "/").lstrip("/")
        parts = [part for part in PurePosixPath(raw).parts if part not in {"", "."}]
        if any(part == ".." for part in parts):
            raise StoragePermissionError(
                "Access denied: path is outside the storage root"
            )
        key = self._join(self.root_prefix, *parts)
        return f"{key}/" if directory and key else key

    def _relative(self, key):
        if key.rstrip("/") == self.root_prefix:
            return ""
        if not key.startswith(self.root_prefix + "/"):
            raise StoragePermissionError("Object response outside user root")
        return key[len(self.root_prefix) + 1 :].rstrip("/")

    @staticmethod
    def _timestamp(value) -> float | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.replace(tzinfo=value.tzinfo or timezone.utc).timestamp()
        try:
            return (
                datetime.strptime(str(value), "%a, %d %b %Y %H:%M:%S GMT")
                .replace(tzinfo=timezone.utc)
                .timestamp()
            )
        except ValueError:
            return None

    def exists(self, remote_path: str) -> bool:
        try:
            self._head(self._path(remote_path))
            return True
        except StorageFileNotFoundError:
            return self._is_dir(remote_path)

    def get_full_path(self, remote_path: str) -> str:
        raise StorageError(
            "Object storage does not expose local file paths; use a stream"
        )

    def _transfer_capabilities(self, begin, sign):
        endpoint = self.config.endpoint
        try:
            browser_url(endpoint if "://" in endpoint else "https://" + endpoint)
        except ValueError:
            return StorageCapabilities()
        return StorageCapabilities(begin, sign)

    def download_file(self, remote_path: str) -> bytes:
        return b"".join(self.download_file_with_stream(remote_path))

    def _metadata_for_object(self, item) -> FileMetadata:
        path = self._relative(item.key)
        name = PurePosixPath(path).name
        return FileMetadata(
            name=name,
            path=path,
            extension=PurePosixPath(name).suffix or None,
            size=item.size,
            modified_at=self._timestamp(item.last_modified),
            custom_updated_at=self._timestamp(item.last_modified),
        )

    def _directory_metadata(self, prefix: str) -> DirMetadata:
        path = self._relative(prefix)
        return DirMetadata(name=PurePosixPath(path).name, path=path, size=0)

    def list_files(self, remote_path: str) -> list[FileMetadata | DirMetadata]:
        return list(self.iter_directory(remote_path))

    def iter_directory(self, remote_path):
        prefix = self._path(remote_path, directory=True)
        if remote_path and not self._is_dir(remote_path):
            raise StorageNotADirectoryError(remote_path)
        for result in self._list_pages(prefix, delimiter="/"):
            for child_prefix in result.common_prefixes or []:
                child_prefix = getattr(child_prefix, "prefix", child_prefix)
                self._validate_child(prefix, child_prefix.rstrip("/"))
                path = self._relative(child_prefix)
                if path:
                    yield self._directory_metadata(child_prefix)
            for item in result.contents or []:
                if item.key == prefix or item.key.endswith("/"):
                    continue
                self._validate_child(prefix, item.key)
                yield self._metadata_for_object(item)

    @staticmethod
    def _validate_child(prefix, key):
        name = key[len(prefix) :]
        if (
            not key.startswith(prefix)
            or name in {"", ".", ".."}
            or "/" in name
            or "\\" in name
        ):
            raise StoragePermissionError("Unexpected child in directory response")

    def _keys_under(self, prefix: str) -> list[str]:
        keys = []
        for result in self._list_pages(prefix):
            for item in result.contents or []:
                if not item.key.startswith(prefix):
                    raise StoragePermissionError("Object outside the requested prefix")
                keys.append(item.key)
        return keys

    def delete_directory(self, remote_path: str) -> None:
        if not self._is_dir(remote_path):
            raise StorageFileNotFoundError(remote_path)
        self._delete_keys(self._keys_under(self._path(remote_path, directory=True)))

    def _is_root(self, path):
        return self._path(path) == self.root_prefix

    def copy_file(self, src_path, dest_path):
        self._copy_key(self._path(src_path), self._path(dest_path))

    def move_file(self, src_path, dest_path):
        source, destination = self._path(src_path), self._path(dest_path)
        # Overlapping trees can map a destination onto a source key that the
        # delete phase would remove. Reject both directions before any copy.
        if (
            self._is_root(src_path)
            or source == destination
            or destination.startswith(source + "/")
            or source.startswith(destination + "/")
        ):
            raise StoragePermissionError("Invalid object move destination")
        if self._is_dir(src_path):
            keys = self._keys_under(source + "/")
            for key in keys:
                self._copy_key(key, destination + key[len(source) :])
            self._delete_keys(keys)
        else:
            self._move_single(src_path, source, destination)

    def _move_single(self, src_path, source, destination):
        self._copy_key(source, destination)
        self._delete_keys([source])

    def get_file_metadata(self, remote_path: str) -> FileMetadata | DirMetadata:
        try:
            meta = self._head(self._path(remote_path))
            name = PurePosixPath(remote_path).name
            return FileMetadata(
                name=name,
                path=str(remote_path).strip("/"),
                extension=PurePosixPath(name).suffix or None,
                size=int(meta.content_length),
                modified_at=self._timestamp(meta.last_modified),
                custom_updated_at=self._timestamp(meta.last_modified),
            )
        except StorageFileNotFoundError:
            if self._is_dir(remote_path):
                return self._directory_metadata(self._path(remote_path, True))
            raise

    async def get_directory_size(self, remote_path):
        def measure():
            if not self._is_dir(remote_path):
                raise StorageNotADirectoryError(remote_path)
            return sum(
                item.size
                for page in self._list_pages(self._path(remote_path, True))
                for item in page.contents or []
                if not item.key.endswith("/")
            )

        return await asyncio.to_thread(measure)

    def iter_search_entries(self, remote_path: str, cancelled):
        """Use one flat listing, deriving only folders below the requested prefix."""
        prefix = self._path(remote_path, directory=True)
        if cancelled():
            return
        seen_dirs: set[str] = set()
        for result in self._list_pages(prefix):
            for item in result.contents or []:
                if cancelled():
                    return
                if item.key == prefix:
                    continue
                suffix = item.key.removeprefix(prefix).removesuffix("/")
                if (
                    not item.key.startswith(prefix)
                    or "\\" in suffix
                    or any(part in {"", ".", ".."} for part in suffix.split("/"))
                ):
                    raise StoragePermissionError("Unexpected search entry")
                path = PurePosixPath(suffix)
                parents = path.parents
                if item.key.endswith("/"):
                    parents = (path, *parents)
                else:
                    yield self._metadata_for_object(item)
                for parent in parents:
                    if cancelled():
                        return
                    if not parent.parts or str(parent) in seen_dirs:
                        break
                    seen_dirs.add(str(parent))
                    yield self._directory_metadata(prefix + str(parent))
            if cancelled():
                return

    async def search(
        self, query: str, remote_path: str, offset: int, limit: int
    ) -> list[FileMetadata | DirMetadata]:
        def collect():
            matches = []
            term = query.lower()
            for item in self.iter_search_entries(remote_path, lambda: False):
                if term in item.name.lower():
                    matches.append(item)
                    if len(matches) >= min(self.SEARCH_MAX_RESULTS, offset + limit):
                        break
            return matches[offset : offset + limit]

        return await asyncio.to_thread(collect)
