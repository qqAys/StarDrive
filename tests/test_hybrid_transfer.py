"""Hybrid transfer control plane with synthetic sessions and SDK signers."""

import asyncio
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import download, upload
from app.config import settings
from app.models.file_download_model import FileDownloadInfo
from app.schemas.file_schema import FileSource, FileType
from app.services import file_service, upload_service
from app.services.storage_config_service import storage_config
from app.services.upload_service import UploadDestination, DirectUpload, MIB
from app.storage.drivers.aliyun_oss.backend import AliyunOSSStorage
from app.storage.drivers.aliyun_oss.config import OSSConfig
from app.storage.drivers.s3.backend import S3Config, S3Storage
from app.storage.transfer import StorageCapabilities, UploadedPart
from app.utils.time import utc_now


@pytest.fixture
def transfer(tmp_path, monkeypatch):
    monkeypatch.setattr("app.storage.drivers.local.provider.USER_STORAGE_DIR", tmp_path)
    user = SimpleNamespace(id="owner", is_active=True, quota_bytes=8)
    session = AsyncMock(return_value=user)
    monkeypatch.setattr(
        upload.globals,
        "get_user_manager",
        lambda: SimpleNamespace(current_user=session),
    )
    manager = file_service.create_user_storage_manager(user.id)
    backend = manager._get_current_backend()
    assert manager.capabilities == StorageCapabilities()
    parts = [UploadedPart(1, 5, "verified")]
    handle = Mock()
    handle.sign_part.return_value = "https://synthetic.invalid/part"
    handle.list_parts.return_value = parts
    begin = Mock(return_value=handle)
    signer = Mock(return_value="https://synthetic.invalid/download")
    backend.capabilities = StorageCapabilities(begin, signer)
    destination = UploadDestination(manager, Path("."), storage_config.current_profile)
    key = destination.register()
    app = FastAPI()
    app.include_router(upload.router)
    app.include_router(download.router)
    info = FileDownloadInfo(
        name="文件.bin",
        path="file",
        type=FileType.FILE,
        source=FileSource.DOWNLOAD,
        base_path=".",
        user_id=user.id,
        expires_at=utc_now() + timedelta(seconds=25),
    )
    app.dependency_overrides[download.verify_download_token] = lambda: info
    monkeypatch.setattr(download, "create_user_storage_manager", lambda owner: manager)
    with TestClient(app) as client:

        def call(action="start", token="", **headers):
            return client.post(
                "/api/upload/direct/" + action,
                headers={
                    "X-Upload-Destination": key,
                    "X-Upload-Path": "file",
                    "X-Upload-Size": "5",
                    "X-Upload-Token": token,
                    **headers,
                },
            )

        yield SimpleNamespace(
            call=call,
            handle=handle,
            begin=begin,
            parts=parts,
            destination=destination,
            session=session,
            user=user,
            root=tmp_path / user.id,
            signer=signer,
            backend=backend,
            info=info,
            download=lambda: client.post("/api/download-form-browser/test"),
        )


def test_optional_capabilities_and_disabled_mode(transfer, monkeypatch):
    t = transfer
    t.backend.capabilities = StorageCapabilities(direct_download=t.signer)
    assert t.call().json() == {"mode": "relay"}
    t.backend.capabilities = StorageCapabilities(direct_upload=t.begin)
    assert t.download().json() == {"mode": "relay"}
    monkeypatch.setattr(settings, "DIRECT_TRANSFER", False)
    assert t.call().json() == {"mode": "relay"}
    t.begin.assert_not_called()
    t.signer.assert_not_called()


def test_control_rechecks_destination_and_ignores_client_commit_fields(
    transfer, monkeypatch
):
    t = transfer
    assert t.call(**{"X-Upload-Path": "../escape"}).status_code == 400
    assert t.call(**{"X-Upload-Size": "9"}).status_code == 413
    assert t.call(**{"X-Upload-Size": "0"}).json() == {"mode": "relay"}
    t.begin.assert_not_called()
    response = t.call()
    assert response.headers["cache-control"] == "no-store"
    plan = response.json()
    assert plan["mode"] == "direct" and len(plan["urls"]) == 1
    token = plan["token"]
    t.begin.assert_called_once_with("file")
    assert t.call("complete", "wrong").status_code == 403
    for identity in (None, SimpleNamespace(id="other", is_active=True)):
        t.session.return_value = identity
        assert t.call("complete", token).status_code in {401, 403}
    t.session.return_value = t.user
    with monkeypatch.context() as patch:
        patch.setattr(storage_config, "current_profile", object())
        assert t.call("complete", token).status_code == 403
    t.handle.complete.assert_not_called()
    assert t.call(
        "complete", token, **{"X-Upload-Path": "another", "X-Upload-Size": "1"}
    ).json() == {"saved": True}
    t.handle.complete.assert_called_once_with(t.parts)
    assert t.call("complete", token).status_code == 403
    t.handle.abort.assert_not_called()


@pytest.mark.parametrize(
    "cause", ["short", "missing", "number", "extra", "exists", "quota", "uncertain"]
)
def test_refuse_invalid_commit_and_preserve_concurrent_changes(transfer, cause):
    t = transfer
    token = t.call().json()["token"]
    if cause == "short":
        t.parts[0] = UploadedPart(1, 4, "tag")
    elif cause == "missing":
        t.parts.clear()
    elif cause == "number":
        t.parts[0] = UploadedPart(2, 5, "tag")
    elif cause == "extra":
        t.parts.append(UploadedPart(2, 1, "tag"))
    elif cause in {"exists", "quota"}:
        (t.root / ("file" if cause == "exists" else "other")).write_bytes(b"concurrent")
    else:
        t.handle.complete.side_effect = TimeoutError("private")
    response = t.call("complete", token, **{"X-Upload-Overwrite": "1"})
    assert response.json()["error"] == {
        "exists": "exists",
        "quota": "quota",
        "uncertain": "interrupted",
    }.get(cause, "length")
    assert "private" not in response.text
    if cause != "uncertain":
        t.handle.complete.assert_not_called()
    t.handle.abort.assert_called_once()
    assert t.call("complete", token).status_code == 403


def test_bounded_signing_and_abort(transfer):
    t = transfer
    t.user.quota_bytes = 0
    plan = t.call(**{"X-Upload-Size": str(24 * MIB + 1)}).json()
    assert len(plan["urls"]) == 3
    assert len(t.call("parts", plan["token"]).json()["urls"]) == 1
    assert t.handle.sign_part.call_args.args == (4, 1, upload_service.PART_TTL)
    assert t.call("parts", plan["token"]).status_code == 400
    assert t.call("abort", plan["token"]).json() == {"aborted": True}
    t.handle.abort.assert_called_once()
    t.handle.complete.assert_not_called()
    large = DirectUpload(t.handle, "file", 5 * 1024**4, False)
    assert large.length(10001) <= 0
    assert large.part_size >= 8 * MIB


@pytest.mark.parametrize("failure", ["begin", "sign", "list", "url"])
def test_relay_before_publication_only(transfer, failure):
    t = transfer
    if failure == "begin":
        t.begin.side_effect = RuntimeError("private")
    elif failure == "sign":
        t.handle.sign_part.side_effect = RuntimeError("private")
    elif failure == "url":
        t.handle.sign_part.return_value = "http://untrusted.invalid/key"
    else:
        t.handle.list_parts.side_effect = RuntimeError("private")
    response = t.call()
    if failure == "list":
        response = t.call("complete", response.json()["token"])
    assert response.json() == {"mode": "relay"}
    t.handle.complete.assert_not_called()
    assert t.handle.abort.call_count == (failure != "begin")


def test_download_signing_is_private_scoped_and_short_lived(transfer):
    t = transfer
    (t.root / "file").write_bytes(b"abc")
    t.session.return_value = SimpleNamespace(id="other", is_active=True)
    assert t.download().status_code == 403
    t.session.return_value = t.user
    t.info.share_id = "share"
    assert t.download().json() == {"mode": "relay"}
    t.info.share_id = None
    t.info.type = FileType.DIR
    assert t.download().json() == {"mode": "relay"}
    t.info.type = FileType.FILE
    t.signer.assert_not_called()
    response = t.download()
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"mode": "direct", "url": t.signer.return_value}
    path, disposition, ttl = t.signer.call_args.args
    assert (
        path == "file"
        and "attachment" in disposition
        and "文件.bin" in unquote(disposition)
    )
    assert 0 < ttl <= 25
    t.signer.side_effect = RuntimeError("private")
    assert t.download().json() == {"mode": "relay"}


@pytest.mark.parametrize("kind", ["oss", "s3"])
def test_real_sdk_presigning_and_paginated_parts(kind, monkeypatch):
    # No HTTP or cloud credentials. Only SDK signing runs against real implementations.
    if kind == "oss":
        backend = AliyunOSSStorage(
            OSSConfig(
                region="cn-hangzhou",
                endpoint="oss-cn-hangzhou.aliyuncs.com",
                bucket="synthetic",
                access_key_id="dummy",
                access_key_secret="fake-secret",
                prefix="tenant",
            ),
            "one",
        )
        monkeypatch.setattr(
            backend.client,
            "initiate_multipart_upload",
            Mock(return_value=SimpleNamespace(upload_id="identifier")),
        )
        monkeypatch.setattr(
            backend.client,
            "list_parts",
            Mock(
                side_effect=[
                    SimpleNamespace(
                        is_truncated=True,
                        next_part_number_marker=1,
                        parts=[
                            SimpleNamespace(part_number=1, size=8 * MIB, etag="one")
                        ],
                    ),
                    SimpleNamespace(
                        is_truncated=False,
                        parts=[SimpleNamespace(part_number=2, size=4, etag="two")],
                    ),
                ]
            ),
        )
    else:
        backend = S3Storage(
            S3Config(
                "https://synthetic.invalid",
                "us-east-1",
                "synthetic",
                "dummy",
                "fake-secret",
                "tenant",
            ),
            "one",
        )
        monkeypatch.setattr(
            backend.client,
            "create_multipart_upload",
            Mock(return_value={"UploadId": "identifier"}),
        )
        monkeypatch.setattr(
            backend.client,
            "list_parts",
            Mock(
                side_effect=[
                    {
                        "IsTruncated": True,
                        "NextPartNumberMarker": 1,
                        "Parts": [{"PartNumber": 1, "Size": 8 * MIB, "ETag": "one"}],
                    },
                    {
                        "IsTruncated": False,
                        "Parts": [{"PartNumber": 2, "Size": 4, "ETag": "two"}],
                    },
                ]
            ),
        )
    path = "目录/file #%.bin"
    handle = backend.capabilities.direct_upload(path)
    put_url = urlsplit(handle.sign_part(2, 4, 900))
    get_url = urlsplit(backend.capabilities.direct_download(path, "attachment", 25))
    for url in [put_url, get_url]:
        assert url.scheme == "https"
        assert unquote(url.path).endswith("/tenant/users/one/" + path)
        assert "fake-secret" not in url.query
    query = parse_qs(put_url.query)
    assert query["partNumber"] == ["2"] and query["uploadId"] == ["identifier"]
    expires = "X-Amz-Expires" if kind == "s3" else "x-oss-expires"
    assert 0 < int(query[expires][0]) <= 900
    if kind == "s3":
        assert "content-length" in query["X-Amz-SignedHeaders"][0]
    params = parse_qs(get_url.query)
    assert params["response-content-disposition"] == ["attachment"]
    assert 0 < int(params[expires][0]) <= 25
    parts = list(handle.list_parts())
    assert parts == [UploadedPart(1, 8 * MIB, "one"), UploadedPart(2, 4, "two")]
    complete = Mock()
    monkeypatch.setattr(backend.client, "complete_multipart_upload", complete)
    handle.complete(parts)
    if kind == "oss":
        request = complete.call_args.args[0]
        assert request.key == "tenant/users/one/" + path
        assert request.upload_id == "identifier"
        assert [part.etag for part in request.complete_multipart_upload.parts] == [
            "one",
            "two",
        ]
    else:
        values = complete.call_args.kwargs
        assert values["Key"] == "tenant/users/one/" + path
        assert values["UploadId"] == "identifier"
        assert [p["ETag"] for p in values["MultipartUpload"]["Parts"]] == ["one", "two"]


def test_abandoned_upload_expires_and_cannot_commit(transfer, monkeypatch):
    import threading

    aborted = threading.Event()
    transfer.handle.abort.side_effect = aborted.set
    monkeypatch.setattr(upload_service, "PART_TTL", 0.02)
    token = transfer.call().json()["token"]
    assert aborted.wait(timeout=3)
    assert transfer.call("complete", token).status_code == 403
    transfer.handle.complete.assert_not_called()


def test_stale_callback_cannot_generate_download_link(transfer, monkeypatch):
    from app.ui.components import download as component

    generate = AsyncMock()
    monkeypatch.setattr(component, "generate_download_url", generate)
    transfer.session.return_value = SimpleNamespace(id="other", is_active=True)
    asyncio.run(component.download_file(transfer.destination.manager, "file", "file"))
    generate.assert_not_awaited()


def test_direct_overwrite_checks_net_growth(transfer):
    t = transfer
    (t.root / "file").write_bytes(b"old")
    (t.root / "other").write_bytes(b"xyz")
    assert t.call().json() == {"error": "exists"}
    token = t.call(**{"X-Upload-Overwrite": "1"}).json()["token"]
    assert t.call("complete", token).json() == {"saved": True}
    t.handle.complete.assert_called_once()


def test_remote_browser_does_not_use_vps_loopback(transfer):
    transfer.handle.sign_part.return_value = "http://127.0.0.1:9000/part"
    assert transfer.call().json() == {"mode": "relay"}
    transfer.handle.abort.assert_called_once()
    (transfer.root / "file").write_bytes(b"content")
    transfer.signer.return_value = "https://localhost/object"
    assert transfer.download().json() == {"mode": "relay"}


def test_direct_and_relay_share_the_publish_lock(transfer):
    """Two tabs can send bytes in parallel, but only one can spend the last quota."""
    t = transfer
    path = t.root / "file"
    t.handle.complete.side_effect = lambda parts: path.write_bytes(b"12345")

    async def race():
        destination = t.destination
        relay = UploadDestination(destination.manager, Path("."), destination.profile)
        arguments = {"site_host": "testserver"}
        plan = await upload_service.direct_upload(
            destination, t.user, "start", "", relative="file", size=5, **arguments
        )

        async def stream():
            yield b"67890"

        return await asyncio.gather(
            upload_service.direct_upload(
                destination, t.user, "complete", plan["token"], **arguments
            ),
            upload_service.save_upload(relay, t.user, "other", stream(), 5),
            return_exceptions=True,
        )

    results = asyncio.run(race())
    assert [
        e.args for e in results if isinstance(e, upload_service.UploadRejected)
    ] == [("quota", 3)]
    assert sum(file.stat().st_size for file in t.root.iterdir()) == 5


def test_merge_progress_after_verification_is_best_effort(transfer):
    token = transfer.call().json()["token"]

    phases = []

    def callback(value):
        phases.append(
            (
                value,
                transfer.handle.list_parts.call_count,
                transfer.handle.complete.call_count,
            )
        )
        raise ConnectionError("disconnected")

    transfer.destination.on_merge = Mock(side_effect=callback)
    assert transfer.call("complete", token).json() == {"saved": True}
    assert phases == [(token, 1, 0)]
    transfer.destination.on_merge.assert_called_once_with(token)
    transfer.handle.complete.assert_called_once_with(transfer.parts)


def test_direct_upload_hidden_paths_require_opt_in(transfer):
    headers = {"X-Upload-Path": ".config/.env"}
    assert transfer.call(**headers).status_code == 400
    headers["X-Upload-Include-Hidden"] = "1"
    assert (
        transfer.call(**{**headers, "X-Upload-Path": ".config/../x"}).status_code == 400
    )
    transfer.begin.assert_not_called()
    assert transfer.call(**headers).json()["mode"] == "direct"
    transfer.begin.assert_called_once_with(".config/.env")


def test_parallel_direct_tasks_are_bounded_and_independent(transfer):
    t = transfer
    handles = [Mock() for _ in range(3)]
    for handle in handles:
        handle.sign_part.return_value = "https://synthetic.invalid/part"
        handle.list_parts.return_value = t.parts
    t.begin.side_effect = handles
    tokens = [t.call(**{"X-Upload-Path": name}).json()["token"] for name in "abc"]
    assert len(set(tokens)) == 3
    assert t.call().json() == {"mode": "relay"}
    assert t.call("abort", tokens[1]).json() == {"aborted": True}
    assert t.call("complete", tokens[2]).json() == {"saved": True}
    assert t.call("complete", tokens[0]).json() == {"saved": True}
    handles[1].abort.assert_called_once()
    handles[1].complete.assert_not_called()
    for i in (0, 2):
        handles[i].complete.assert_called_once_with(t.parts)
        handles[i].abort.assert_not_called()
    assert not t.destination.pending


def test_web_upload_settings(monkeypatch, transfer):
    from app.config import Config
    from pydantic import ValidationError

    monkeypatch.setenv("STARDRIVE_UPLOAD_PART_MIB", "12")
    monkeypatch.setenv("STARDRIVE_UPLOAD_PART_CONCURRENCY", "2")
    config = Config()
    monkeypatch.setattr(upload_service, "settings", config)
    transfer.user.quota_bytes = 0
    plan = transfer.call(**{"X-Upload-Size": str(36 * MIB)}).json()
    assert plan["partSize"] == 12 * MIB and len(plan["urls"]) == 2
    monkeypatch.setenv("STARDRIVE_UPLOAD_CONCURRENCY", "0")
    with pytest.raises(ValidationError):
        Config()
