"""Complete test-only example. Tiny in-memory samples, no production driver imports."""

from dataclasses import dataclass, field
from pathlib import PurePosixPath

from app.schemas.file_schema import DirMetadata, FileMetadata
from app.storage.base import (
    StorageBackend,
    StorageError,
    StorageFileNotFoundError,
    StoragePermissionError,
    StorageNotADirectoryError,
    StorageIsADirectoryError,
    validate_user_id,
)
from app.storage.provider import ConfigField, DriverSchema, StorageProvider


@dataclass(frozen=True)
class SampleConfig:
    space: str
    url: str
    enabled: bool
    mode: str
    limit: int
    version: str
    token: str = field(repr=False)


def positive(value):
    if value <= 0:
        raise ValueError("Expected a positive limit")


class SampleProvider(StorageProvider[SampleConfig]):
    id = "Sample"
    model = SampleConfig

    def __init__(self):
        self.roots = {}

    def schema(self):
        return DriverSchema(
            "Sample drive",
            "In-memory test files only",
            (
                ConfigField("space", "Space", hint="Choose a namespace"),
                ConfigField("url", "URL", "url", default="https://test.invalid"),
                ConfigField("enabled", "Advanced", "boolean", default=False),
                ConfigField("mode", "Mode", "enum", default="a", choices=("a", "b")),
                ConfigField(
                    "limit",
                    "Limit",
                    "integer",
                    default=5,
                    required=False,
                    visible_if=("enabled", True),
                    validator=positive,
                ),
                ConfigField("version", "Version", default="1", readonly=True),
                ConfigField("token", "Token", "password", sensitive=True),
            ),
        )

    def build(self, config, user_id):
        validate_user_id(user_id)
        return SampleStorage(
            self.roots.setdefault((config.space, user_id), {".": None})
        )

    def connection_test(self, config):
        if config.token != "test-token":
            raise StorageError("Probe failed")
        return True, "Verified"


class SampleStorage(StorageBackend):
    name = SampleProvider.id

    def __init__(self, entries):
        self.entries = entries
        self.closed = False

    def close(self):
        self.closed = True

    def get_full_path(self, remote_path):
        raise StorageError("Stream only")

    def _path(self, path):
        if self.closed:
            raise StorageError("Closed")
        key = PurePosixPath(str(path).replace("\\", "/").lstrip("/"))
        if ".." in key.parts:
            raise StoragePermissionError("Outside root")
        return str(key)

    def exists(self, remote_path):
        return self._path(remote_path) in self.entries

    def get_file_metadata(self, remote_path):
        key = self._path(remote_path)
        if key not in self.entries:
            raise StorageFileNotFoundError(key)
        data = self.entries[key]
        name = PurePosixPath(key).name
        if data is None:
            return DirMetadata(name=name, path=key)
        return FileMetadata(name=name, path=key, size=len(data))

    def create_directory(self, remote_path):
        key = self._path(remote_path)
        for parent in reversed(PurePosixPath(key).parents):
            self.entries.setdefault(str(parent), None)
        if self.entries.get(key) is not None:
            raise StorageNotADirectoryError(key)
        self.entries[key] = None

    async def upload_file(self, file_object, remote_path):
        key = self._path(remote_path)
        if self.entries.get(key, b"") is None:
            raise StorageIsADirectoryError(key)
        data = b"".join([chunk async for chunk in file_object])
        self.create_directory(PurePosixPath(key).parent)
        self.entries[key] = data

    def download_file(self, remote_path):
        item = self.get_file_metadata(remote_path)
        if item.is_dir:
            raise StorageIsADirectoryError(remote_path)
        return self.entries[item.path]

    def download_file_with_stream(self, remote_path, offset=0, length=None):
        if offset < 0 or (length is not None and length < 0):
            raise ValueError("Invalid range")
        data = self.download_file(remote_path)
        yield data[offset : None if length is None else offset + length]

    def _children(self, path):
        parent = PurePosixPath(self._path(path))
        return [k for k in self.entries if parent in PurePosixPath(k).parents]

    def list_files(self, remote_path):
        key = self._path(remote_path)
        return [
            self.get_file_metadata(k)
            for k in self._children(key)
            if str(PurePosixPath(k).parent) == key
        ]

    def delete_file(self, remote_path):
        self.download_file(remote_path)
        del self.entries[self._path(remote_path)]

    def delete_directory(self, remote_path):
        item = self.get_file_metadata(remote_path)
        if not item.is_dir:
            raise StorageNotADirectoryError(remote_path)
        for key in [*self._children(item.path), item.path]:
            del self.entries[key]

    def copy_file(self, src_path, dest_path):
        self.entries[self._path(dest_path)] = self.download_file(src_path)

    def move_file(self, src_path, dest_path):
        source = self.get_file_metadata(src_path)
        target = self._path(dest_path)
        if source.path == target or target.startswith(source.path + "/"):
            raise StoragePermissionError("Overlapping target")
        for key in [source.path, *self._children(source.path)]:
            self.entries[target + key[len(source.path) :]] = self.entries.pop(key)

    async def get_directory_size(self, remote_path):
        return sum(len(self.entries[k] or b"") for k in self._children(remote_path))

    async def search(self, query, remote_path, offset, limit):
        return [
            self.get_file_metadata(k)
            for k in self._children(remote_path)
            if query.lower() in PurePosixPath(k).name.lower()
        ][offset : offset + limit]
