import asyncio
from urllib.parse import quote

from app.models.file_download_model import FileDownloadInfo
from app.schemas.file_schema import FileSource, FileType
from app.security.tokens import decode_token
from app.services.file_service import get_download_info
from app.services.storage_config_service import storage_config
from app.storage.transfer import browser_url
from app.utils.time import utc_now


async def verify_download_token(jwt_token: str) -> FileDownloadInfo | None:
    """
    Verify a JWT-based download token and return the associated file download record.

    This function:
    - Decodes the provided JWT token.
    - Extracts the `download_id` from the payload.
    - Fetches the corresponding `FileDownloadInfo` from the database.
    - Checks that the download link has not expired.

    Args:
        jwt_token: The JWT string representing a time-limited download authorization.

    Returns:
        A valid `FileDownloadInfo` instance if the token is valid and not expired;
        `None` otherwise.
    """
    payload = decode_token(jwt_token)
    if not payload:
        return None

    download_id = payload.get("download_id")
    if not download_id:
        return None

    download_info = await get_download_info(download_id)
    if not download_info:
        return None

    if download_info.expired or not download_info.enabled:
        return None
    if download_info.share_id:
        parent = await get_download_info(download_info.share_id)
        if (
            not parent
            or parent.user_id != download_info.user_id
            or not parent.allows_download(download_info.path, download_info.type)
        ):
            return None

    return download_info


async def download_plan(manager, info: FileDownloadInfo, site_host: str):
    """Offer a short-lived GET only for private, ordinary single-file downloads."""
    relay = {"mode": "relay"}
    if (
        info.share_id
        or info.source != FileSource.DOWNLOAD
        or info.type != FileType.FILE
    ):
        return relay
    signer = manager.capabilities.direct_download
    if not signer:
        return relay
    profile = storage_config.current_profile

    def sign():
        metadata = manager.get_file_metadata(info.path)
        ttl = min(30, int((info.expires_at_utc - utc_now()).total_seconds()))
        if metadata.is_dir or not metadata.size or ttl < 1:
            return relay
        disposition = f"attachment; filename*=UTF-8''{quote(info.name, safe='')}"
        url = browser_url(signer(info.path, disposition, ttl), site_host)
        return {"mode": "direct", "url": url}

    try:
        plan = await asyncio.to_thread(sign)
    except Exception:
        # The ordinary GET retains its existing permission and error handling.
        return relay
    return plan if profile is storage_config.current_profile else relay
