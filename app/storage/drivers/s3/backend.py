"""S3 backend shared by explicit construction and persisted administrator profiles."""

import asyncio
from types import SimpleNamespace
from typing import AsyncIterator
from weakref import finalize

from .config import DRIVER_ID, S3Config, validate_s3
from app.storage.common.object_storage import ObjectStorage
from app.storage.transfer import UploadedPart
from app.storage.base import (
    StorageConfigurationError,
    StorageConnectionError,
    StorageError,
    StorageFileNotFoundError,
    StorageIsADirectoryError,
    StoragePermissionError,
)

try:
    import boto3
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError
except ImportError:
    boto3 = None


class S3Storage(ObjectStorage):
    """Explicit credentials, bounded multipart writes and path-style requests."""

    @property
    def capabilities(self):
        return self._transfer_capabilities(self._begin_upload, self._sign_download)

    name = DRIVER_ID
    MULTIPART_PART_SIZE = 8 * 1024 * 1024

    def __init__(self, config: S3Config, user_id: str):
        if boto3 is None:
            raise StorageConfigurationError("S3 support requires boto3")
        if not all(
            (
                config.endpoint,
                config.region,
                config.bucket,
                config.access_key_id,
                config.access_key_secret,
            )
        ):
            raise StorageConfigurationError(
                "S3 endpoint, region, bucket and credentials required"
            )
        try:
            validate_s3(config)
        except ValueError as exc:
            raise StorageConfigurationError(str(exc)) from exc
        if not user_id or user_id in {".", ".."} or any(c in user_id for c in "/\\"):
            raise StorageConfigurationError("Invalid S3 user")
        self.config = config
        self.root_prefix = self._join(config.prefix, "users", user_id)
        self.client = boto3.client(
            "s3",
            endpoint_url=config.endpoint,
            region_name=config.region,
            aws_access_key_id=config.access_key_id,
            aws_secret_access_key=config.access_key_secret,
            config=Config(
                signature_version="s3v4",
                connect_timeout=5,
                read_timeout=30,
                retries={"mode": "standard", "total_max_attempts": 3},
                s3={"addressing_style": "path"},
            ),
        )

        # A multipart handle holds this backend until completion or abort.
        self._release = (
            finalize(self, self.client.close) if hasattr(self.client, "close") else None
        )

    def close(self):
        if self._release:
            self._release()

    def _call(self, operation, **kwargs):
        try:
            return getattr(self.client, operation)(Bucket=self.config.bucket, **kwargs)
        except ClientError as error:
            code = str(error.response.get("Error", {}).get("Code", ""))
            if code in {"404", "NoSuchKey", "NotFound"}:
                raise StorageFileNotFoundError("S3 object not found") from error
            if code in {
                "403",
                "AccessDenied",
                "InvalidAccessKeyId",
                "SignatureDoesNotMatch",
            }:
                raise StoragePermissionError("S3 permission denied") from error
            raise StorageConnectionError("S3 request failed") from error
        except BotoCoreError as error:
            raise StorageConnectionError("S3 connection failed") from error

    def _head(self, key):
        result = self._call("head_object", Key=key)
        return SimpleNamespace(
            content_length=result["ContentLength"],
            last_modified=result.get("LastModified"),
        )

    def _list_pages(self, prefix, delimiter=None):
        token = None
        seen = set()
        while True:
            args = {"Prefix": prefix, "MaxKeys": 1000}
            if delimiter:
                args["Delimiter"] = delimiter
            if token:
                args["ContinuationToken"] = token
            result = self._call("list_objects_v2", **args)
            yield SimpleNamespace(
                contents=[
                    SimpleNamespace(
                        key=o["Key"],
                        size=o["Size"],
                        last_modified=o.get("LastModified"),
                    )
                    for o in result.get("Contents", [])
                ],
                common_prefixes=[o["Prefix"] for o in result.get("CommonPrefixes", [])],
            )
            if not result.get("IsTruncated"):
                return
            token = result.get("NextContinuationToken")
            if not token or token in seen:
                raise StorageConnectionError("S3 pagination did not advance")
            seen.add(token)

    def _is_dir(self, remote_path):
        prefix = self._path(remote_path, True)
        if prefix == self.root_prefix + "/":
            return True
        result = self._call("list_objects_v2", Prefix=prefix, MaxKeys=1)
        return bool(result.get("Contents") or result.get("CommonPrefixes"))

    async def _async_call(self, operation, **kwargs):
        # A cancelled await must not race an in-flight part against ABORT.
        task = asyncio.create_task(asyncio.to_thread(self._call, operation, **kwargs))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            try:
                result = await task
            except Exception:
                raise asyncio.CancelledError from None
            if operation == "create_multipart_upload":
                try:
                    await asyncio.to_thread(
                        self._call,
                        "abort_multipart_upload",
                        Key=kwargs["Key"],
                        UploadId=result["UploadId"],
                    )
                except Exception as cleanup:
                    raise StorageError("S3 multipart cleanup unconfirmed") from cleanup
            raise

    def _begin_upload(self, path):
        return _S3Multipart(self, self._path(path))

    def _sign_download(self, path, disposition, ttl):
        return self.client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self.config.bucket,
                "Key": self._path(path),
                "ResponseContentDisposition": disposition,
                "ResponseContentType": "application/octet-stream",
                "ResponseCacheControl": "no-store",
            },
            ExpiresIn=ttl,
        )

    async def upload_file(self, file_object: AsyncIterator[bytes], remote_path: str):
        key = self._path(remote_path)
        if self._is_root(remote_path):
            raise StorageIsADirectoryError("Cannot upload to root")
        # Bounded memory: one part plus the incoming producer chunk. Multipart is
        # initiated only after enough data arrives; zero-byte objects use PUT.
        pending = bytearray()
        upload_id = None
        parts = []
        try:
            async for chunk in file_object:
                pending.extend(chunk)
                while len(pending) >= self.MULTIPART_PART_SIZE:
                    if upload_id is None:
                        upload_id = (
                            await self._async_call("create_multipart_upload", Key=key)
                        )["UploadId"]
                    body = bytes(pending[: self.MULTIPART_PART_SIZE])
                    del pending[: self.MULTIPART_PART_SIZE]
                    result = await self._async_call(
                        "upload_part",
                        Key=key,
                        UploadId=upload_id,
                        PartNumber=len(parts) + 1,
                        Body=body,
                    )
                    parts.append({"PartNumber": len(parts) + 1, "ETag": result["ETag"]})
                    if len(parts) >= 10000:
                        raise StorageError("S3 multipart part limit reached")
            if upload_id is None:
                await self._async_call("put_object", Key=key, Body=bytes(pending))
            else:
                if pending:
                    result = await self._async_call(
                        "upload_part",
                        Key=key,
                        UploadId=upload_id,
                        PartNumber=len(parts) + 1,
                        Body=bytes(pending),
                    )
                    parts.append({"PartNumber": len(parts) + 1, "ETag": result["ETag"]})
                await self._async_call(
                    "complete_multipart_upload",
                    Key=key,
                    UploadId=upload_id,
                    MultipartUpload={"Parts": parts},
                )
        except BaseException:
            if upload_id is not None:
                try:
                    await asyncio.shield(
                        asyncio.to_thread(
                            self._call,
                            "abort_multipart_upload",
                            Key=key,
                            UploadId=upload_id,
                        )
                    )
                except Exception as cleanup:
                    raise StorageError(
                        "S3 upload failed; multipart cleanup unconfirmed"
                    ) from cleanup
            raise

    def download_file_with_stream(self, remote_path, offset=0, length=None):
        if offset < 0 or (length is not None and length < 0):
            raise ValueError("Invalid byte range")
        if length == 0:
            return
        args = {"Key": self._path(remote_path)}
        if offset or length is not None:
            args["Range"] = f"bytes={offset}-" + (
                str(offset + length - 1) if length is not None else ""
            )
        body = self._call("get_object", **args)["Body"]
        try:
            while chunk := body.read(self.CHUNK_SIZE):
                yield chunk
        except (BotoCoreError, OSError) as error:
            raise StorageConnectionError(
                "S3 stream interrupted; restart download"
            ) from error
        finally:
            body.close()

    def create_directory(self, remote_path):
        if not self._is_root(remote_path):
            self._call("put_object", Key=self._path(remote_path, True), Body=b"")

    def delete_file(self, remote_path):
        if self._is_dir(remote_path):
            raise StorageIsADirectoryError(remote_path)
        key = self._path(remote_path)
        self._head(key)
        self._call("delete_object", Key=key)

    def _delete_keys(self, keys):
        for index in range(0, len(keys), 1000):
            batch = keys[index : index + 1000]
            result = self._call(
                "delete_objects",
                Delete={"Objects": [{"Key": k} for k in batch], "Quiet": False},
            )
            confirmed = {o["Key"] for o in result.get("Deleted", [])}
            if result.get("Errors") or not set(batch).issubset(confirmed):
                raise StorageError(
                    "S3 deletion incomplete; source objects may remain; retain destination copies and inspect before retrying"
                )

    def _copy_key(self, source, destination):
        # CopyObject is limited to 5 GiB. Refuse larger objects before deletion.
        if self._head(source).content_length > 5 * 1024**3:
            raise StorageError("S3 copy above 5 GiB is not supported")
        self._call(
            "copy_object",
            Key=destination,
            CopySource={"Bucket": self.config.bucket, "Key": source},
        )


class _S3Multipart:
    def __init__(self, backend, key):
        self.backend = backend
        result = backend._call("create_multipart_upload", Key=key)
        if not result.get("UploadId"):
            raise StorageError("Missing multipart upload ID")
        self.target = dict(Key=key, UploadId=result["UploadId"])

    def sign_part(self, number, size, ttl):
        return self.backend.client.generate_presigned_url(
            "upload_part",
            Params=dict(
                **self.target,
                Bucket=self.backend.config.bucket,
                PartNumber=number,
                ContentLength=size,
            ),
            ExpiresIn=ttl,
        )

    def list_parts(self):
        marker = 0
        while True:
            page = self.backend._call(
                "list_parts", **self.target, PartNumberMarker=marker
            )
            for part in page.get("Parts", []):
                yield UploadedPart(part["PartNumber"], part["Size"], part["ETag"])
            if not page.get("IsTruncated"):
                return
            if not marker < page["NextPartNumberMarker"] <= 10000:
                raise StorageError("Invalid part marker")
            marker = page["NextPartNumberMarker"]

    def complete(self, parts):
        self.backend._call(
            "complete_multipart_upload",
            **self.target,
            MultipartUpload={
                "Parts": [{"PartNumber": p.number, "ETag": p.etag} for p in parts]
            },
        )

    def abort(self):
        self.backend._call("abort_multipart_upload", **self.target)
