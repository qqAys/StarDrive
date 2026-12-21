import json
from pathlib import Path
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Enum, false, true
from sqlmodel import SQLModel, Field

from app.schemas.file_schema import FileType, FileSource
from app.security.ids import generate_ulid
from app.utils.time import utc_now


class FileDownloadInfo(SQLModel, table=True):
    """
    Represents a file download record in the database.

    This model tracks downloadable files, including user-owned files and shared links.
    It supports expiration, access control via access codes, and multiple file sources.
    """

    __tablename__ = "file_downloads"

    id: str = Field(
        default_factory=lambda: str(generate_ulid()),
        primary_key=True,
        max_length=26,
        description="Unique ULID-based identifier for the download record.",
    )

    name: str = Field(
        max_length=256, description="Original or display name of the file."
    )

    type: FileType = Field(
        sa_column=Column(Enum(FileType, native_enum=False), nullable=False),
        description="Category or MIME-like type of the file (e.g., document, image).",
    )

    path: str = Field(max_length=512, description="Full path to the file on storage.")
    base_path: str = Field(
        max_length=512, description="Root directory or base path for the file."
    )

    user_id: str | None = Field(
        default=None,
        foreign_key="users.id",
        index=True,
        max_length=26,
        description="ID of the user who owns the file. Null if created via share.",
    )

    share_id: str | None = Field(
        default=None,
        foreign_key="file_downloads.id",  # Self-referential for shared copies
        index=True,
        max_length=26,
        description=(
            "ID of the original file download record this entry is shared from. "
            "Used to trace shared links back to their source."
        ),
    )

    access_code: str | None = Field(
        default=None,
        max_length=16,
        description="Optional short code required to access shared files.",
    )

    source: FileSource = Field(
        sa_column=Column(Enum(FileSource, native_enum=False), nullable=False),
        description="Origin of the file (e.g., upload, external URL, system-generated).",
    )

    url: str | None = Field(
        default=None,
        max_length=256,
        description="Public or temporary URL for direct access (if applicable).",
    )

    enabled: bool = Field(default=True, sa_column_kwargs={"server_default": true()})
    anonymous: bool = Field(default=False, sa_column_kwargs={"server_default": false()})
    open_count: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    max_opens: int | None = Field(default=None)

    expires_at: datetime | None = Field(
        sa_column=Column(DateTime(timezone=True), index=True),
        description="UTC timestamp after which the download link is no longer valid.",
    )

    created_at: datetime = Field(
        default_factory=lambda: utc_now(),
        sa_column=Column(DateTime(timezone=True), index=True),
        description="UTC timestamp when this download record was created.",
    )

    @property
    def expired(self) -> bool:
        if self.expires_at is None:
            return self.source != FileSource.SHARE
        return self.expires_at_utc <= utc_now()

    @property
    def active_share(self) -> bool:
        return bool(
            self.source == FileSource.SHARE
            and self.user_id
            and self.enabled
            and not self.expired
        )

    @property
    def exhausted(self) -> bool:
        return self.max_opens is not None and self.open_count >= self.max_opens

    def allows_download(self, path: str, kind: FileType) -> bool:
        if not self.active_share or ".." in Path(path).parts:
            return False
        if path == self.path:
            return kind == self.type
        return (
            self.type == FileType.DIR
            and kind == FileType.FILE
            and Path(path).is_relative_to(self.path)
            and not any(
                part.startswith(".") for part in Path(path).relative_to(self.path).parts
            )
        )

    @property
    def archive_paths(self) -> list[str]:
        """Decode only explicitly tagged batch records. Legacy paths stay literal."""
        if self.type != FileType.MIXED:
            return [self.path]
        payload = json.loads(self.path)
        if not isinstance(payload, dict) or payload.get("version") != 1:
            raise ValueError("Unsupported archive record")
        paths = payload.get("paths")
        if (
            not isinstance(paths, list)
            or not paths
            or any(not isinstance(path, str) or not path for path in paths)
        ):
            raise ValueError("Invalid archive record")
        return paths

    @property
    def expires_at_utc(self) -> datetime | None:
        """
        Returns the expiration time as a timezone-aware datetime in UTC.

        Ensures compatibility by attaching UTC timezone if missing.
        """
        dt = self.expires_at
        if dt is None:
            return None
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt

    @property
    def created_at_utc(self) -> datetime:
        """
        Returns the creation time as a timezone-aware datetime in UTC.

        Ensures compatibility by attaching UTC timezone if missing.
        """
        dt = self.created_at
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt
