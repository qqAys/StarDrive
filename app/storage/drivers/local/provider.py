from dataclasses import dataclass
from pathlib import Path

from app.core.i18n import _
from app.core.paths import STORAGE_DIR
from app.storage.base import StoragePermissionError, validate_user_id
from app.storage.provider import ConfigField, DriverSchema, StorageProvider
from .backend import LocalStorage

USER_STORAGE_DIR = STORAGE_DIR / "users"


def get_user_storage_root(user_id: str) -> Path:
    validate_user_id(user_id)
    root = USER_STORAGE_DIR.resolve() / user_id
    if root.resolve() != root:
        raise StoragePermissionError("Invalid user storage root")
    root.mkdir(parents=True, exist_ok=True)
    return root


@dataclass(frozen=True)
class LocalConfig:
    root_path: str = STORAGE_DIR.as_posix()


class LocalProvider(StorageProvider[LocalConfig]):
    id = LocalStorage.name
    model = LocalConfig

    def schema(self):
        return DriverSchema(
            _("Local storage"),
            _("Local storage is server-managed and read-only here."),
            (
                ConfigField(
                    "root_path",
                    _("Local root path"),
                    default=LocalConfig.root_path,
                    readonly=True,
                ),
            ),
        )

    def build(self, config, user_id):
        return LocalStorage(get_user_storage_root(user_id))

    def build_root(self, root_path=None):
        """Explicit server-only manager used by startup and isolated tools."""
        return LocalStorage(root_path or STORAGE_DIR)

    def connection_test(self, config):
        return True, "Local storage is available"
