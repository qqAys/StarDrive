"""Optional data paths. The ordinary StorageBackend stream contract stays intact."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit


@dataclass(frozen=True)
class UploadedPart:
    number: int
    size: int
    etag: str


class MultipartUpload(Protocol):
    """Only part PUTs leave the server. The SDK owns the upload ID and commit."""

    def sign_part(self, number: int, size: int, ttl: int) -> str: ...

    def list_parts(self) -> Iterator[UploadedPart]: ...

    def complete(self, parts: list[UploadedPart]) -> None: ...

    def abort(self) -> None: ...


@dataclass(frozen=True)
class StorageCapabilities:
    direct_upload: Callable[[str], MultipartUpload] | None = None
    direct_download: Callable[[str, str, int], str] | None = None


LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def browser_url(url: str, site_host: str | None = None) -> str:
    """Validate the configured endpoint, then each signed URL against the site host."""
    parsed = urlsplit(url)
    local = parsed.hostname in LOOPBACK
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or "\\" in url
        or (local and site_host is not None and site_host not in LOOPBACK)
        or not (parsed.scheme == "https" or (local and parsed.scheme == "http"))
    ):
        raise ValueError("Unsupported transfer URL")
    return url
