"""Aliyun OSS storage backend implemented with OSS Python SDK V2."""

import os
import tempfile
from datetime import timedelta
from typing import AsyncIterator, Iterator

try:
    import alibabacloud_oss_v2 as oss
except ImportError:  # LocalStorage remains usable before dependencies are synced.
    oss = None

from .config import DRIVER_ID, OSSConfig
from app.storage.common.io import finish_io
from app.storage.common.object_storage import ObjectStorage
from app.storage.transfer import UploadedPart
from app.core.i18n import _
from app.storage.base import (
    validate_user_id,
    StorageConfigurationError,
    StorageConnectionError,
    StorageError,
    StorageFileNotFoundError,
    StorageIsADirectoryError,
    StoragePermissionError,
)


def create_client(config: OSSConfig):
    sdk_config = oss.config.load_default()
    sdk_config.credentials_provider = oss.credentials.StaticCredentialsProvider(
        config.access_key_id, config.access_key_secret
    )
    # V2 uses V4 signatures, therefore a region is mandatory even if endpoint is set.
    sdk_config.region = config.region
    sdk_config.endpoint = config.endpoint
    return oss.Client(sdk_config)


class AliyunOSSStorage(ObjectStorage):
    """A V2-API-only OSS backend with a user-scoped virtual root."""

    name = DRIVER_ID
    MULTIPART_THRESHOLD = 16 * 1024 * 1024
    MULTIPART_PART_SIZE = 10 * 1024 * 1024

    def __init__(self, config: OSSConfig, user_id: str):
        if oss is None:
            raise StorageConfigurationError(
                "Aliyun OSS support requires the 'alibabacloud-oss-v2' package"
            )
        if not all(
            (
                config.region,
                config.endpoint,
                config.bucket,
                config.access_key_id,
                config.access_key_secret,
            )
        ):
            raise StorageConfigurationError(
                "OSS region, endpoint, bucket and credentials are required"
            )
        self.config = config
        validate_user_id(user_id)
        self.user_id = user_id
        self.root_prefix = self._join(config.prefix, "users", user_id)
        self.client = create_client(config)

    @staticmethod
    def _raise(error: Exception) -> None:
        while isinstance(error, oss.exceptions.OperationError):
            unwrapped = error.unwrap()
            if unwrapped is None or unwrapped is error:
                break
            error = unwrapped
        status = getattr(error, "status_code", None)
        code = getattr(error, "code", "")
        if status == 404 or code in {"NoSuchKey", "NoSuchBucket", "NoSuchObject"}:
            raise StorageFileNotFoundError("OSS object not found") from error
        if status in {401, 403} or code in {
            "AccessDenied",
            "InvalidAccessKeyId",
            "SignatureDoesNotMatch",
        }:
            raise StoragePermissionError("OSS permission denied") from error
        raise StorageConnectionError("OSS request failed") from error

    def _head(self, key: str):
        return self._request(
            self.client.head_object,
            oss.HeadObjectRequest(bucket=self.config.bucket, key=key),
        )

    def _request(self, operation, request):
        try:
            return operation(request)
        except (oss.exceptions.ServiceError, oss.exceptions.OperationError) as error:
            self._raise(error)

    def _list_pages(self, prefix: str, delimiter: str | None = None):
        token = None
        seen = set()
        while True:
            result = self._request(
                self.client.list_objects_v2,
                oss.ListObjectsV2Request(
                    bucket=self.config.bucket,
                    prefix=prefix,
                    delimiter=delimiter,
                    continuation_token=token,
                    max_keys=1000,
                ),
            )
            yield result
            if not result.is_truncated:
                return
            token = result.next_continuation_token
            if not token or token in seen:
                raise StorageConnectionError("OSS pagination did not advance")
            seen.add(token)

    def _is_dir(self, remote_path: str) -> bool:
        if self._is_root(remote_path):
            return True
        prefix = self._path(remote_path, directory=True)
        result = self._request(
            self.client.list_objects_v2,
            oss.ListObjectsV2Request(
                bucket=self.config.bucket, prefix=prefix, delimiter="/", max_keys=1
            ),
        )
        return bool(result.contents or result.common_prefixes)

    @property
    def capabilities(self):
        return self._transfer_capabilities(self._begin_upload, self._sign_download)

    def _begin_upload(self, path):
        return _OSSMultipart(self.client, self.config.bucket, self._path(path))

    def _sign_download(self, path, disposition, ttl):
        request = oss.GetObjectRequest(
            bucket=self.config.bucket,
            key=self._path(path),
            response_content_disposition=disposition,
            response_cache_control="no-store",
            response_content_type="application/octet-stream",
        )
        return self.client.presign(request, expires=timedelta(seconds=ttl)).url

    async def upload_file(
        self, file_object: AsyncIterator[bytes], remote_path: str
    ) -> None:
        key = self._path(remote_path)
        if key == self.root_prefix:
            raise StorageIsADirectoryError("Cannot upload to the storage root")
        with tempfile.NamedTemporaryFile(
            prefix="stardrive-oss-upload-", delete=False
        ) as source:
            source_path = source.name
            try:
                async for chunk in file_object:
                    if chunk:
                        source.write(chunk)
                size = source.tell()
                source.flush()
                if size >= self.MULTIPART_THRESHOLD:
                    await finish_io(self._multipart_upload, key, source_path, size)
                else:
                    source.seek(0)
                    await finish_io(
                        self.client.put_object,
                        oss.PutObjectRequest(
                            bucket=self.config.bucket, key=key, body=source
                        ),
                    )
            except (
                oss.exceptions.ServiceError,
                oss.exceptions.OperationError,
            ) as error:
                self._raise(error)
            finally:
                os.unlink(source_path)

    def _multipart_upload(self, key: str, source_path: str, size: int) -> None:
        """Use V2 multipart request models; no resume state is written locally."""
        initiated = self.client.initiate_multipart_upload(
            oss.InitiateMultipartUploadRequest(bucket=self.config.bucket, key=key)
        )
        parts = []
        try:
            with open(source_path, "rb") as source:
                part_number = 1
                for start in range(0, size, self.MULTIPART_PART_SIZE):
                    length = min(self.MULTIPART_PART_SIZE, size - start)
                    reader = oss.io_utils.SectionReader(
                        oss.io_utils.ReadAtReader(source), start, length
                    )
                    result = self.client.upload_part(
                        oss.UploadPartRequest(
                            bucket=self.config.bucket,
                            key=key,
                            upload_id=initiated.upload_id,
                            part_number=part_number,
                            body=reader,
                        )
                    )
                    parts.append(
                        oss.UploadPart(part_number=part_number, etag=result.etag)
                    )
                    part_number += 1
            self.client.complete_multipart_upload(
                oss.CompleteMultipartUploadRequest(
                    bucket=self.config.bucket,
                    key=key,
                    upload_id=initiated.upload_id,
                    complete_multipart_upload=oss.CompleteMultipartUpload(parts=parts),
                )
            )
        except Exception:
            self.client.abort_multipart_upload(
                oss.AbortMultipartUploadRequest(
                    bucket=self.config.bucket, key=key, upload_id=initiated.upload_id
                )
            )
            raise

    def download_file_with_stream(
        self, remote_path: str, offset: int = 0, length: int | None = None
    ) -> Iterator[bytes]:
        if offset < 0 or (length is not None and length < 0):
            raise ValueError("Invalid byte range")
        if length == 0:
            return
        range_header = None
        if offset or length is not None:
            end = "" if length is None else str(offset + max(length - 1, 0))
            range_header = f"bytes={offset}-{end}"
        try:
            result = self.client.get_object(
                oss.GetObjectRequest(
                    bucket=self.config.bucket,
                    key=self._path(remote_path),
                    range_header=range_header,
                )
            )
            with result.body as body:
                yield from body.iter_bytes(block_size=self.CHUNK_SIZE)
        except (oss.exceptions.ServiceError, oss.exceptions.OperationError) as error:
            self._raise(error)

    def delete_file(self, remote_path: str) -> None:
        if self._is_dir(remote_path):
            raise StorageIsADirectoryError(remote_path)
        self._head(self._path(remote_path))
        self._request(
            self.client.delete_object,
            oss.DeleteObjectRequest(
                bucket=self.config.bucket, key=self._path(remote_path)
            ),
        )

    def create_directory(self, remote_path: str) -> None:
        key = self._path(remote_path, directory=True)
        self._request(
            self.client.put_object,
            oss.PutObjectRequest(bucket=self.config.bucket, key=key, body=b""),
        )

    def _delete_keys(self, keys: list[str]) -> None:
        for index in range(0, len(keys), 1000):
            batch = keys[index : index + 1000]
            delete = oss.Delete(
                objects=[oss.ObjectIdentifier(key=key) for key in batch],
                quiet=False,
            )
            result = self._request(
                self.client.delete_multiple_objects,
                oss.DeleteMultipleObjectsRequest(
                    bucket=self.config.bucket, delete=delete
                ),
            )
            # SDK 1.3.1 exposes successful Deleted entries, without per-key errors.
            # Verbose mode lets us require confirmation of every requested key.
            confirmed = {item.key for item in result.deleted_objects or []}
            if not set(batch).issubset(confirmed):
                raise StorageError(
                    _(
                        "OSS deletion could not be fully confirmed. Check the remaining files before retrying."
                    )
                )

    def _copy_key(self, source, destination):
        self._request(
            self.client.copy_object,
            oss.CopyObjectRequest(
                bucket=self.config.bucket,
                key=destination,
                source_bucket=self.config.bucket,
                source_key=source,
            ),
        )

    def _move_single(self, src_path, source, destination):
        self._copy_key(source, destination)
        self.delete_file(src_path)


class _OSSMultipart:
    def __init__(self, client, bucket, key):
        self.client = client
        result = client.initiate_multipart_upload(
            oss.InitiateMultipartUploadRequest(bucket=bucket, key=key)
        )
        if not result.upload_id:
            raise StorageError("Missing multipart upload ID")
        self.target = dict(bucket=bucket, key=key, upload_id=result.upload_id)

    def sign_part(self, number, size, ttl):
        request = oss.UploadPartRequest(
            **self.target, part_number=number, content_length=size
        )
        return self.client.presign(request, expires=timedelta(seconds=ttl)).url

    def list_parts(self):
        marker = 0
        while True:
            page = self.client.list_parts(
                oss.ListPartsRequest(**self.target, part_number_marker=marker)
            )
            for part in page.parts or []:
                yield UploadedPart(part.part_number, part.size, part.etag)
            if not page.is_truncated:
                return
            if not marker < page.next_part_number_marker <= 10000:
                raise StorageError("Invalid part marker")
            marker = page.next_part_number_marker

    def complete(self, parts):
        self.client.complete_multipart_upload(
            oss.CompleteMultipartUploadRequest(
                **self.target,
                complete_multipart_upload=oss.CompleteMultipartUpload(
                    parts=[
                        oss.UploadPart(part_number=p.number, etag=p.etag) for p in parts
                    ]
                ),
            )
        )

    def abort(self):
        self.client.abort_multipart_upload(
            oss.AbortMultipartUploadRequest(**self.target)
        )
