"""Write-only invitations. Their random IDs never identify downloads."""

import secrets
from datetime import datetime

from sqlmodel import Field, SQLModel

from app.utils.time import ensure_utc, utc_now


class UploadLink(SQLModel, table=True):
    __tablename__ = "upload_links"

    id: str = Field(default_factory=lambda: secrets.token_urlsafe(32), primary_key=True)
    user_id: str = Field(foreign_key="users.id", index=True)
    profile_id: str
    path: str
    url: str
    enabled: bool = True
    anonymous: bool = False
    access_code: str | None = None
    open_count: int = 0
    max_opens: int | None = None
    created_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime | None = None

    @property
    def created_at_utc(self):
        return ensure_utc(self.created_at)

    @property
    def expires_at_utc(self):
        return ensure_utc(self.expires_at) if self.expires_at else None

    @property
    def expired(self):
        return self.expires_at is not None and self.expires_at_utc <= utc_now()

    @property
    def exhausted(self):
        return self.max_opens is not None and self.open_count >= self.max_opens
