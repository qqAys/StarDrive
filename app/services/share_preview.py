"""Short-lived preview targets issued only by an admitted share page."""

import secrets
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from weakref import WeakValueDictionary

from app.models.file_download_model import FileDownloadInfo
from app.schemas.file_schema import FileType
from app.services.file_service import StorageManager, get_download_info
from app.services.storage_config_service import StorageProfileView, storage_config
from app.storage.common.io import finish_io

MAX_OFFICE_BYTES = 32 * 1024 * 1024
_targets: WeakValueDictionary[str, "SharePreview"] = WeakValueDictionary()


async def admitted_share(
    share: FileDownloadInfo, profile: StorageProfileView | None
) -> FileDownloadInfo | None:
    """The page already consumed an open, including the last allowed one."""
    latest = await get_download_info(share.id)
    if (
        latest
        and latest.active_share
        and latest.user_id == share.user_id
        and latest.path == share.path
        and latest.type == share.type
        and latest.access_code == share.access_code
        and profile is storage_config.current_profile
    ):
        return latest
    return None


@dataclass(repr=False)
class SharePreview:
    share: FileDownloadInfo
    session_id: str
    profile: StorageProfileView | None
    manager: StorageManager
    path: str
    key: str = field(default_factory=secrets.token_urlsafe, init=False, repr=False)
    workspace: tempfile.TemporaryDirectory | None = field(default=None, init=False)

    readers: int = field(default=0, init=False)
    revoked: bool = field(default=False, init=False)

    async def authorized(self) -> bool:
        latest = await admitted_share(self.share, self.profile)
        return bool(
            latest
            and not self.revoked
            and latest.user_id == self.manager.user_id
            and not Path(self.path).is_absolute()
            and "\\" not in Path(self.path).as_posix()
            and latest.allows_download(self.path, FileType.FILE)
        )

    def _file_size(self) -> int:
        if self.manager.local_path:
            # A symlink can escape the share without escaping the owner's root.
            candidate = self.manager.local_path(".") / self.path
            if candidate.resolve() != candidate or not candidate.is_file():
                raise PermissionError
        metadata = self.manager.get_file_metadata(self.path)
        if metadata.is_dir or metadata.size is None:
            raise FileNotFoundError
        return metadata.size

    async def check_file(self) -> int:
        if not await self.authorized():
            raise PermissionError
        size = await finish_io(self._file_size)
        if self.revoked or self.profile is not storage_config.current_profile:
            raise PermissionError
        return size

    def register(self) -> str:
        if self.revoked:
            raise PermissionError
        _targets[self.key] = self
        return self.key

    def revoke(self):
        self.revoked = True
        _targets.pop(self.key, None)
        if not self.readers and self.workspace:
            self.workspace.cleanup()
            self.workspace = None

    @contextmanager
    def reading(self):
        # FileResponse opens the converted file after the handler returns.
        # Pin it until all in-flight responses have finished or disconnected.
        self.readers += 1
        try:
            yield
        finally:
            self.readers -= 1
            if self.revoked:
                self.revoke()

    @property
    def pdf(self) -> Path | None:
        return Path(self.workspace.name) / "document.pdf" if self.workspace else None

    def convert_office(self, converter: str):
        # Never hand LibreOffice a path into the owner's tree. Keep only the
        # result for this dialog, independent of the signed-in preview cache.
        self.workspace = tempfile.TemporaryDirectory(prefix="stardrive-share-")
        with tempfile.TemporaryDirectory(dir=self.workspace.name) as work:
            source = Path(work) / ("document" + Path(self.path).suffix.lower())
            with source.open("wb") as output:
                for chunk in self.manager.download_file_with_stream(
                    self.path, 0, MAX_OFFICE_BYTES + 1
                ):
                    if output.tell() + len(chunk) > MAX_OFFICE_BYTES:
                        raise ValueError
                    output.write(chunk)
            subprocess.run(
                [
                    converter,
                    f"-env:UserInstallation={(Path(work) / 'profile').as_uri()}",
                    "--headless",
                    "--nologo",
                    "--nofirststartwizard",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    self.workspace.name,
                    str(source),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=60,
            )
            if not self.pdf.is_file() or not self.pdf.stat().st_size:
                raise ValueError


def lookup_preview(key: str, session_id: str | None) -> SharePreview | None:
    target = _targets.get(key)
    if target and session_id and session_id == target.session_id:
        return target
    return None
