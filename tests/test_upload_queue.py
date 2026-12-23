"""Browser upload contract, with real local storage and isolated sessions."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.upload import router
from app.services.file_service import create_user_storage_manager
from app.services.upload_service import (
    UploadDestination,
    UploadRejected,
    save_upload,
    storage_config,
)
from app.storage.base import StoragePermissionError


@pytest.fixture
def queue(tmp_path, monkeypatch):
    monkeypatch.setattr("app.storage.drivers.local.provider.USER_STORAGE_DIR", tmp_path)
    user = SimpleNamespace(id="one", is_active=True, quota_bytes=8)
    session = AsyncMock(return_value=user)
    monkeypatch.setattr(
        "app.api.upload.globals.get_user_manager",
        lambda: SimpleNamespace(current_user=session),
    )
    manager = create_user_storage_manager(user.id)
    manager.create_directory("目标")
    root = tmp_path / user.id / "目标"
    destination = UploadDestination(
        manager, Path("目标"), storage_config.current_profile
    )
    key = destination.register()
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)

    def put(path, data=b"", *, check=False, **extra):
        return client.request(
            "POST" if check else "PUT",
            "/api/upload/check" if check else "/api/upload",
            content=None if check else data,
            headers={
                "X-Upload-Destination": key,
                "X-Upload-Path": quote(path),
                "X-Upload-Size": str(len(data)),
                **extra,
            },
        )

    return SimpleNamespace(
        put=put, root=root, session=session, user=user, destination=destination
    )


def test_nested_files_and_empty_directory(queue):
    for path, data in [
        ("照片/甲/同名.txt", b"abc"),
        ("照片/乙/同名.txt", b""),
        ("单独 #%.txt", b"123"),
    ]:
        assert queue.put(path, data).json() == {"saved": True}
        assert (queue.root / path).read_bytes() == data
    assert queue.put("照片/空", **{"X-Upload-Directory": "1"}).is_success
    assert (queue.root / "照片/空").is_dir()
    assert queue.put("照片/甲", b"a").json()["error"] == "typeConflict"
    assert queue.put("照片/甲/同名.txt/x").json()["error"] == "typeConflict"
    assert (
        queue.put("照片/甲/同名.txt", **{"X-Upload-Directory": "1"}).status_code == 409
    )


@pytest.mark.parametrize(
    "path",
    [
        "",
        ".",
        "../x",
        "a/../b",
        "/root",
        "c:/x",
        "a\\b",
        "a//b",
        "a/./b",
        "x/",
        "a/  /b",
        "a/\0b",
        "a/.hidden/x",
        "x" * 256,
    ],
)
def test_rejects_invalid_segments_without_writes(queue, path):
    assert queue.put(path, b"abc").status_code == 400
    assert not list(queue.root.iterdir())


def test_session_owner_profile_and_missing_destination(queue, monkeypatch):
    assert queue.put("x", **{"X-Upload-Destination": ""}).status_code == 403
    for identity in [None, SimpleNamespace(is_active=False)]:
        queue.session.return_value = identity
        assert queue.put("x").status_code == 401
    queue.session.return_value = SimpleNamespace(is_active=True, id="other")
    assert queue.put("x").status_code == 403
    queue.session.return_value = queue.user
    monkeypatch.setattr(storage_config, "current_profile", object())
    assert queue.put("x").json() == {"error": "stale"}
    assert not list(queue.root.iterdir())


def test_conflict_quota_growth_and_bad_lengths_preserve_original(queue):
    target = queue.root / "doc"
    target.write_bytes(b"old")
    assert queue.put("doc", b"new").json() == {"error": "exists"}
    overwrite = {"X-Upload-Overwrite": "1"}
    assert queue.put("doc", b"123456789", **overwrite).json() == {
        "error": "quota",
        "remaining": 5,
    }
    for size in ["-1", "?", "2", "4"]:
        result = queue.put("doc", b"new", **overwrite, **{"X-Upload-Size": size})
        assert result.json() == {"error": "length"}
    assert list(queue.root.iterdir()) == [target]
    assert target.read_bytes() == b"old"
    assert queue.put("doc", b"12345678", **overwrite).is_success
    assert queue.put("second", b"x").status_code == 413
    assert queue.put("doc", b"new", **overwrite).is_success
    assert target.read_bytes() == b"new"


def test_storage_failure_is_scoped_and_retryable(queue, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(
            queue.destination.manager,
            "upload_file",
            AsyncMock(side_effect=StoragePermissionError("private")),
        )
        assert queue.put("a", b"new").json() == {"error": "denied"}
    assert queue.put("b", b"other").is_success
    assert queue.put("a", b"new").is_success


def test_concurrent_tabs_share_quota(queue):
    async def source():
        await asyncio.sleep(0.01)
        yield b"12345"

    async def run():
        return await asyncio.gather(
            *(
                save_upload(queue.destination, queue.user, path, source(), 5)
                for path in ["first", "second"]
            ),
            return_exceptions=True,
        )

    results = asyncio.run(run())
    assert results.count(None) == 1
    assert [e.args for e in results if isinstance(e, UploadRejected)] == [("quota", 3)]
    assert len(list(queue.root.iterdir())) == 1


def test_stale_page_cannot_open_or_refresh_another_account(monkeypatch):
    from app.ui.components.table import FileBrowserTable

    table = FileBrowserTable.__new__(FileBrowserTable)
    table.file_manager = SimpleNamespace(user_id="one")
    table.upload_queue = Mock()
    table.refresh = AsyncMock()
    app = SimpleNamespace(storage=SimpleNamespace(user={"user_id": "other"}))
    monkeypatch.setattr("app.security.guards.app", app)
    monkeypatch.setattr("app.ui.components.table.app", app)
    monkeypatch.setattr(
        "app.security.guards.globals.get_user_manager",
        lambda: SimpleNamespace(
            current_user=AsyncMock(return_value=SimpleNamespace(is_active=True))
        ),
    )
    asyncio.run(table.handle_upload_button_click())
    asyncio.run(table.handle_upload_finished())
    table.upload_queue.open.assert_not_called()
    table.refresh.assert_not_awaited()


def test_large_file_check_is_read_only_and_write_rechecks(queue):
    assert queue.put("a", b"data", check=True).json() == {"ready": True}
    assert not list(queue.root.iterdir())
    (queue.root / "a").write_bytes(b"old")
    assert queue.put("a", b"data").status_code == 409
    assert queue.put("b", b"123456", check=True).json() == {
        "error": "quota",
        "remaining": 5,
    }
    assert (queue.root / "a").read_bytes() == b"old"


def test_hidden_upload_requires_opt_in_and_counts_against_quota(queue):
    headers = {"X-Upload-Include-Hidden": "1"}
    path = ".config/.env"
    assert queue.put(path, b"1234").status_code == 400
    assert queue.put(path, b"1234", check=True, **headers).is_success
    assert not list(queue.root.iterdir())
    assert queue.put(path, b"1234", **headers).is_success
    assert queue.put(path, b"more", **headers).json()["error"] == "exists"
    assert queue.put(".empty", **headers, **{"X-Upload-Directory": "1"}).is_success
    assert (queue.root / ".empty").is_dir()
    manager = queue.destination.manager
    assert {entry.name for entry in manager.list_files("目标")} == {".config", ".empty"}
    assert [
        entry.name for entry in asyncio.run(manager.search(".env", "目标", 0, 10))
    ] == [".env"]
    assert queue.put("visible", b"12345").status_code == 413
    assert queue.put("visible", b"1234").is_success
    assert queue.put(".extra", b"1", **headers).status_code == 413
    for invalid in (".", "..", "a/../b", ".x/./b", "/.x", ".x//b", ".x/.. "):
        assert queue.put(invalid, **headers).status_code == 400


def test_local_upload_staging_remains_private_and_outside_quota(queue):
    reserved = ".stardrive-upload-" + "a" * 32 + ".tmp"
    (queue.root / reserved).write_bytes(b"partial")
    assert not queue.destination.manager.list_files("目标")
    assert (
        queue.put(reserved, b"x", **{"X-Upload-Include-Hidden": "1"}).status_code == 403
    )
    assert queue.put("a/b", b"12345678").is_success
    assert queue.put("c", b"x").status_code == 413


def test_oss_upload_uses_user_prefix_and_directory_markers(queue):
    from app.storage.drivers.aliyun_oss.backend import AliyunOSSStorage
    from app.storage.base import StorageFileNotFoundError

    objects = {}
    backend = AliyunOSSStorage.__new__(AliyunOSSStorage)
    backend.root_prefix = "synthetic/users/one"
    backend.config = SimpleNamespace(bucket="synthetic")

    def put_object(request):
        objects[request.key] = (
            request.body if isinstance(request.body, bytes) else request.body.read()
        )

    backend.client = SimpleNamespace(put_object=put_object)
    backend._head = Mock(side_effect=StorageFileNotFoundError)
    backend._is_dir = lambda path: any(
        key.startswith(backend._path(path, directory=True)) for key in objects
    )
    manager = queue.destination.manager
    manager.register_backend(backend.name, backend)
    manager.set_current_backend(backend.name)
    queue.user.quota_bytes = 0
    assert queue.put(
        "资料/.config/.env", b"hidden", **{"X-Upload-Include-Hidden": "1"}
    ).is_success
    assert queue.put("资料/测试.txt", b"data").is_success
    assert queue.put("资料/空", **{"X-Upload-Directory": "1"}).is_success
    assert queue.put("资料/空", b"conflict").status_code == 409
    assert objects == {
        "synthetic/users/one/目标/资料/.config/.env": b"hidden",
        "synthetic/users/one/目标/资料/测试.txt": b"data",
        "synthetic/users/one/目标/资料/空/": b"",
    }


def test_unlimited_uploads_overlap_without_racing_same_target(queue):
    queue.user.quota_bytes = 0

    async def run():
        gate = asyncio.Barrier(2)

        async def stream():
            await asyncio.wait_for(gate.wait(), 3)
            yield b"x"

        return await asyncio.gather(
            *(
                save_upload(queue.destination, queue.user, path, stream(), 1)
                for path in ("a", "a", "b")
            ),
            return_exceptions=True,
        )

    results = asyncio.run(run())
    assert results.count(None) == 2
    assert [e.args for e in results if isinstance(e, UploadRejected)] == [("exists",)]
    assert (queue.root / "a").read_bytes() == (queue.root / "b").read_bytes() == b"x"
