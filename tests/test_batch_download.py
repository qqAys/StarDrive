"""Private archive regression tests with isolated synthetic data."""

import asyncio
import io
import json
import re
import tarfile
import threading
from contextlib import asynccontextmanager
from datetime import timedelta
from email.message import Message
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlmodel import Session, SQLModel, select
from starlette.requests import Request
from fastapi import HTTPException
from app.storage.base import StorageFileNotFoundError

from app.api import download
from app.api.download import download_form_browser_api
from app.models.file_download_model import FileDownloadInfo
from app.schemas.file_schema import FileSource, FileType
from app.security.tokens import decode_token
from app.services import file_service
from app.services.file_service import AsyncStreamWriter, StorageManager
from app.utils.time import utc_now


def record(**overrides):
    values = dict(
        name="bulk_download",
        path=json.dumps({"version": 1, "paths": ["a", "b", "folder"]}),
        type=FileType.MIXED,
        base_path=".",
        user_id="synthetic-owner",
        source=FileSource.DOWNLOAD,
        expires_at=utc_now() + timedelta(minutes=5),
    )
    values.update(overrides)
    return FileDownloadInfo(**values)


def test_batch_record_survives_sqlite_restart_and_legacy_paths(tmp_path):
    url = f"sqlite:///{tmp_path / 'downloads.db'}"
    engine = create_engine(url)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        batch = record()
        session.add(batch)
        session.commit()
        download_id = batch.id
    engine.dispose()
    engine = create_engine(url)
    with Session(engine) as session:
        assert session.get(FileDownloadInfo, download_id).archive_paths == [
            "a",
            "b",
            "folder",
        ]
    engine.dispose()
    for kind in [FileType.FILE, FileType.DIR]:
        assert record(type=kind, path='["literal"]').archive_paths == ['["literal"]']
    with pytest.raises(ValueError):
        record(path='{"version": 2, "paths": ["a"]}').archive_paths


def manager(root):
    storage = StorageManager(root_path=root)
    storage.set_current_backend(file_service.default_provider.id)
    return storage


def test_private_http_archive_contents_and_legacy_downloads(tmp_path, monkeypatch):
    import tarfile
    from app.api import download

    (tmp_path / "a").write_bytes(b"alpha")
    (tmp_path / "b").write_bytes(b"beta")
    (tmp_path / "folder").mkdir()
    (tmp_path / "folder" / "c").write_bytes(b"gamma")
    storage = manager(tmp_path)
    monkeypatch.setattr(download, "create_user_storage_manager", lambda owner: storage)
    monkeypatch.setattr(
        download,
        "globals",
        SimpleNamespace(
            get_user_manager=lambda: SimpleNamespace(
                current_user=AsyncMock(
                    return_value=SimpleNamespace(id="synthetic-owner")
                )
            )
        ),
    )
    request = Request({"type": "http", "headers": []})

    async def fetch(info):
        response = await download_form_browser_api(info, request)
        return b"".join([chunk async for chunk in response.body_iterator])

    data = asyncio.run(asyncio.wait_for(fetch(record()), 3))
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        assert archive.getnames() == ["a", "b", "folder", "folder/c"]
        for path, content in [("a", b"alpha"), ("b", b"beta"), ("folder/c", b"gamma")]:
            assert archive.extractfile(path).read() == content
    assert (
        asyncio.run(fetch(record(type=FileType.FILE, name="a", path="a"))) == b"alpha"
    )
    (tmp_path / "folder/.env").write_bytes(b"private")
    data = asyncio.run(fetch(record(type=FileType.DIR, name="folder", path="folder")))
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        assert archive.extractfile("folder/.env").read() == b"private"


@pytest.mark.parametrize("paths", [[], [1], ["../outside"], ["missing"]])
def test_archive_preflight_rejects_invalid_or_missing_sources(tmp_path, paths):
    async def collect():
        return [
            chunk
            async for chunk in manager(tmp_path).download_file_with_compressed_stream(
                paths, "."
            )
        ]

    with pytest.raises((ValueError, FileNotFoundError, StorageFileNotFoundError)):
        asyncio.run(asyncio.wait_for(collect(), 2))


def test_archive_read_failure_propagates_and_closes_stream(tmp_path, monkeypatch):
    (tmp_path / "a").write_bytes(b"alpha")
    storage = manager(tmp_path)
    closed = threading.Event()

    def fail(*args):
        try:
            yield b"a"
            raise OSError("Synthetic read failure")
        finally:
            closed.set()

    monkeypatch.setattr(storage, "download_file_with_stream", fail)

    async def collect():
        return [
            part
            async for part in storage.download_file_with_compressed_stream(["a"], ".")
        ]

    with pytest.raises(OSError, match="Synthetic read failure"):
        asyncio.run(asyncio.wait_for(collect(), 2))
    assert closed.is_set()


def test_channel_zero_output_error_and_bounded_disconnect():
    async def check():
        writer = AsyncStreamWriter()
        writer.close()
        assert [part async for part in writer] == []
        writer = AsyncStreamWriter()
        writer.error = OSError("Synthetic producer failure")
        with pytest.raises(OSError):
            await anext(writer.__aiter__())
        writer = AsyncStreamWriter()
        finished = threading.Event()

        def produce():
            try:
                writer.write(b"x" * 2**20)
            except InterruptedError:
                pass
            finally:
                finished.set()

        thread = threading.Thread(target=produce)
        thread.start()
        try:
            await asyncio.sleep(0.1)
            assert writer.queue.qsize() == writer.queue.maxsize
            assert not finished.is_set()
        finally:
            writer.stopped.set()
            await asyncio.to_thread(thread.join, 1)
        assert finished.is_set()

    asyncio.run(asyncio.wait_for(check(), 3))


@pytest.mark.parametrize(
    "paths,names", [([], []), (["a", 1], ["a", "b"]), (["a"], "a")]
)
def test_generate_rejects_invalid_selection(paths, names):
    with pytest.raises(ValueError):
        asyncio.run(
            file_service.generate_download_url(
                paths, names, FileType.MIXED, FileSource.DOWNLOAD
            )
        )


def test_expired_download_token_is_rejected(monkeypatch):
    from app.services import download_service

    monkeypatch.setattr(
        download_service, "decode_token", lambda token: {"download_id": "synthetic"}
    )
    monkeypatch.setattr(
        download_service,
        "get_download_info",
        AsyncMock(return_value=record(expires_at=utc_now() - timedelta(seconds=1))),
    )
    assert asyncio.run(download_service.verify_download_token("synthetic")) is None


def test_private_download_rejects_other_account(monkeypatch):
    from app.api import download

    monkeypatch.setattr(
        download,
        "globals",
        SimpleNamespace(
            get_user_manager=lambda: SimpleNamespace(
                current_user=AsyncMock(
                    return_value=SimpleNamespace(id="other-synthetic-owner")
                )
            )
        ),
    )
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            download_form_browser_api(
                record(), Request({"type": "http", "headers": []})
            )
        )
    assert error.value.status_code == 403


def test_archive_disconnect_releases_producer_and_source(tmp_path, monkeypatch):
    (tmp_path / "a").write_bytes(b"a")
    storage = manager(tmp_path)
    closed = threading.Event()
    channel_closed = threading.Event()
    original_close = AsyncStreamWriter.close

    def close(writer):
        original_close(writer)
        channel_closed.set()

    def chunks(*args):
        import os

        try:
            for _ in range(200):
                yield os.urandom(65536)
        finally:
            closed.set()

    metadata = storage.get_file_metadata("a")
    metadata.size = 200 * 65536
    monkeypatch.setattr(storage, "get_file_metadata", lambda path: metadata)
    monkeypatch.setattr(storage, "download_file_with_stream", chunks)
    monkeypatch.setattr(AsyncStreamWriter, "close", close)

    async def consume():
        stream = storage.download_file_with_compressed_stream(["a"], ".")
        await anext(stream)
        await stream.aclose()

    asyncio.run(asyncio.wait_for(consume(), 3))
    assert closed.is_set()
    assert channel_closed.is_set()


def test_source_disappears_after_preflight(tmp_path, monkeypatch):
    (tmp_path / "a").write_bytes(b"synthetic")
    storage = manager(tmp_path)
    monkeypatch.setattr(storage, "exists", lambda path: False)

    async def consume():
        return [
            part
            async for part in storage.download_file_with_compressed_stream(["a"], ".")
        ]

    with pytest.raises(FileNotFoundError):
        asyncio.run(asyncio.wait_for(consume(), 2))


def test_share_directory_archive_keeps_existing_entry_path(tmp_path, monkeypatch):
    from app.api import download

    (tmp_path / "folder").mkdir()
    (tmp_path / "folder/.env").write_text("private")
    (tmp_path / "folder/.config").mkdir()
    (tmp_path / "folder/.config/file").write_text("private")
    (tmp_path / "folder/public").write_text("visible")
    storage = manager(tmp_path)
    monkeypatch.setattr(download, "create_user_storage_manager", lambda owner: storage)
    share = record(type=FileType.DIR, path="folder", source=FileSource.SHARE)
    assert not share.allows_download("folder/.config/file", FileType.FILE)
    assert not share.allows_download("folder/.env", FileType.FILE)
    assert share.allows_download("folder/public", FileType.FILE)

    async def consume():
        response = await download_form_browser_api(
            record(
                type=FileType.DIR,
                path="folder",
                name="folder",
                share_id="synthetic-share",
            ),
            Request({"type": "http", "headers": []}),
        )
        return b"".join([part async for part in response.body_iterator])

    data = asyncio.run(asyncio.wait_for(consume(), 2))
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        assert archive.getnames() == ["folder", "folder/public"]


@pytest.mark.parametrize("general", [{}, {"service_url": "https://example.test"}])
def test_generate_persists_versioned_selection(monkeypatch, general):
    @asynccontextmanager
    async def database():
        yield object()

    created = AsyncMock(return_value=record())
    monkeypatch.setattr(file_service, "get_db_context", database)
    monkeypatch.setattr(file_service.FileDownloadCRUD, "create", created)
    monkeypatch.setattr(file_service.FileDownloadCRUD, "update_url", AsyncMock())
    monkeypatch.setattr(
        file_service, "create_token", lambda *args, **kwargs: "synthetic"
    )
    monkeypatch.setattr(
        file_service,
        "app",
        SimpleNamespace(
            storage=SimpleNamespace(general=general, user={"last_path": "."})
        ),
    )
    url = asyncio.run(
        file_service.generate_download_url(
            ["a", "b", "folder"],
            ["a", "b", "folder"],
            FileType.MIXED,
            FileSource.DOWNLOAD,
            current_user=SimpleNamespace(id="synthetic-owner"),
        )
    )
    values = created.call_args.kwargs
    assert values["type"] == FileType.MIXED
    assert values["name"] == "bulk_download"
    assert json.loads(values["path"]) == {
        "version": 1,
        "paths": ["a", "b", "folder"],
    }
    assert url == "/api/download-form-browser/synthetic"


@pytest.fixture
def download_http(tmp_path, monkeypatch):
    general = {}
    user = SimpleNamespace(id="synthetic-owner")
    file_root = tmp_path / "files"
    (file_root / "folder").mkdir(parents=True)
    (file_root / "a.txt").write_bytes(b"alpha")
    (file_root / "folder" / "b.txt").write_bytes(b"beta")
    storage = manager(file_root)
    current_user = AsyncMock(return_value=user)
    monkeypatch.setattr(
        download.globals,
        "get_user_manager",
        lambda: SimpleNamespace(current_user=current_user),
    )
    monkeypatch.setattr(download, "create_user_storage_manager", lambda owner: storage)
    monkeypatch.setattr(
        file_service,
        "app",
        SimpleNamespace(
            storage=SimpleNamespace(general=general, user={"last_path": "."})
        ),
    )
    application = FastAPI()
    application.include_router(download.router)

    @asynccontextmanager
    async def open_client():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'downloads.db'}")

        @asynccontextmanager
        async def database():
            async with AsyncSession(engine, expire_on_commit=False) as session:
                yield session

        monkeypatch.setattr(file_service, "get_db_context", database)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(FileDownloadInfo.__table__.create)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=application),
                base_url="https://files.example.test",
            ) as client:
                yield client, database
        finally:
            await engine.dispose()

    return open_client, general, user, current_user


@pytest.mark.parametrize(
    ("kind", "path", "name", "filename_pattern", "members"),
    [
        (FileType.FILE, "a.txt", "a.txt", r"a\.txt", None),
        (
            FileType.DIR,
            "folder",
            "folder",
            r"folder_archive_\d+\.tar\.gz",
            {"folder/b.txt": b"beta"},
        ),
        (
            FileType.MIXED,
            ["a.txt", "folder"],
            ["a.txt", "folder"],
            r"bulk_download_\d+\.tar\.gz",
            {"a.txt": b"alpha", "folder/b.txt": b"beta"},
        ),
    ],
)
def test_private_generated_link_downloads_without_service_url(
    download_http, kind, path, name, filename_pattern, members
):
    open_client, _, user, _ = download_http

    async def check():
        async with open_client() as (client, _):
            url = await file_service.generate_download_url(
                path, name, kind, FileSource.DOWNLOAD, current_user=user
            )
            assert url.startswith("/api/download-form-browser/")
            response = await client.get(url)
            assert response.status_code == 200
            headers = Message()
            headers["Content-Disposition"] = response.headers["content-disposition"]
            assert headers.get_content_disposition() == "attachment"
            assert re.fullmatch(filename_pattern, headers.get_filename())
            if members is None:
                assert response.content == b"alpha"
                return
            with tarfile.open(
                fileobj=io.BytesIO(response.content), mode="r:gz"
            ) as archive:
                assert {
                    entry.name for entry in archive if entry.isfile()
                } == members.keys()
                for member, content in members.items():
                    assert archive.extractfile(member).read() == content

    asyncio.run(check())


def test_public_share_requires_service_url_and_derived_download_is_relative(
    download_http, monkeypatch
):
    open_client, general, user, current_user = download_http
    notifications = []
    monkeypatch.setattr(
        file_service, "notify", SimpleNamespace(error=notifications.append)
    )
    monkeypatch.setattr(file_service, "_", lambda message: message)

    async def check():
        async with open_client() as (client, database):
            args = ("a.txt", "a.txt", FileType.FILE, FileSource.SHARE)
            assert (
                await file_service.generate_download_url(*args, current_user=user)
                is None
            )
            assert (
                len(notifications) == 1
                and "Service URL is not configured" in notifications[0]
            )
            async with database() as session:
                assert (await session.execute(select(FileDownloadInfo))).first() is None

            general["service_url"] = "https://files.example.test/"
            share_url = await file_service.generate_download_url(
                *args, current_user=user
            )
            assert share_url.startswith("https://files.example.test/share/")
            share_id = decode_token(urlsplit(share_url).path.rsplit("/", 1)[1])[
                "download_id"
            ]
            share = await file_service.get_download_info(share_id)
            assert share.source == FileSource.SHARE
            assert share.url == share_url

            general.clear()
            current_user.return_value = None
            url = await file_service.generate_download_url(
                share.path,
                share.name,
                share.type,
                FileSource.DOWNLOAD,
                share_id=share.id,
                base_path=share.path,
            )
            assert url.startswith("/api/download-form-browser/")
            response = await client.get(url)
            assert response.status_code == 200
            assert response.content == b"alpha"

    asyncio.run(check())


@pytest.mark.parametrize(
    "state", ["active", "anonymous", "revoked", "disabled", "other"]
)
def test_private_http_validates_current_session(tmp_path, monkeypatch, state):
    from contextlib import asynccontextmanager
    from fastapi import FastAPI
    import httpx
    from app.api import download
    from app.services import user_service
    from app.services.user_service import UserManager

    (tmp_path / "a").write_bytes(b"synthetic")
    user = SimpleNamespace(
        id="other" if state == "other" else "synthetic-owner",
        is_active=state != "disabled",
        must_change_password=False,
        token_version=2 if state == "revoked" else 1,
    )
    session_data = (
        {}
        if state == "anonymous"
        else {
            "email": "synthetic@example.test",
            "token_version": 1,
            "user_id": "synthetic-owner",
        }
    )

    @asynccontextmanager
    async def database():
        yield None

    user_manager = UserManager(
        user_crud=SimpleNamespace(get_by_email=AsyncMock(return_value=user)),
        db_context=database,
    )
    monkeypatch.setattr(
        user_service, "app", SimpleNamespace(storage=SimpleNamespace(user=session_data))
    )
    monkeypatch.setattr(download.globals, "get_user_manager", lambda: user_manager)
    monkeypatch.setattr(
        download,
        "create_user_storage_manager",
        lambda owner: manager(tmp_path),
    )
    application = FastAPI()
    application.include_router(download.router)
    application.dependency_overrides[download.verify_download_token] = lambda: record(
        type=FileType.FILE, name="a", path="a"
    )

    async def fetch():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application), base_url="http://synthetic"
        ) as client:
            response = await client.get("/api/download-form-browser/synthetic")
            assert response.status_code == (200 if state == "active" else 403)
            if state == "active":
                assert response.content == b"synthetic"

    asyncio.run(fetch())
    if state in {"revoked", "disabled"}:
        assert session_data == {}


@pytest.mark.parametrize("failure", ["disconnect", "send", "cancel"])
def test_archive_asgi_disconnect_and_send_failure(tmp_path, monkeypatch, failure):
    from app.api.download import DownloadStreamingResponse
    from starlette.requests import ClientDisconnect
    import os

    (tmp_path / "a").write_bytes(b"synthetic")
    storage = manager(tmp_path)
    closed = threading.Event()
    done = threading.Event()
    original_close = AsyncStreamWriter.close

    def close(writer):
        original_close(writer)
        done.set()

    def chunks(*args):
        try:
            for _ in range(200):
                yield os.urandom(65536)
        finally:
            closed.set()

    metadata = storage.get_file_metadata("a")
    metadata.size = 200 * 65536
    monkeypatch.setattr(storage, "get_file_metadata", lambda path: metadata)
    monkeypatch.setattr(storage, "download_file_with_stream", chunks)
    monkeypatch.setattr(AsyncStreamWriter, "close", close)

    async def run():
        sent = asyncio.Event()
        response = DownloadStreamingResponse(
            storage.download_file_with_compressed_stream(["a"], ".")
        )

        async def receive():
            await sent.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body" and message.get("body"):
                sent.set()
                # Let the bounded queue fill while the transport is blocked.
                await asyncio.sleep(0.1)
                if failure == "send":
                    raise OSError("Synthetic transport failure")
                await asyncio.Event().wait()

        task = asyncio.create_task(
            response(
                {
                    "type": "http",
                    "asgi": {
                        "spec_version": "2.0" if failure == "disconnect" else "2.4"
                    },
                },
                receive,
                send,
            )
        )
        if failure == "cancel":
            await sent.wait()
            task.cancel()
        if failure == "disconnect":
            await task
        else:
            with pytest.raises(
                asyncio.CancelledError if failure == "cancel" else ClientDisconnect
            ):
                await task
        assert closed.is_set()
        assert done.is_set()

    asyncio.run(asyncio.wait_for(run(), 3))


def test_batch_record_backup_isolation_and_restore(tmp_path):
    import shutil
    from sqlmodel import select

    path = tmp_path / "downloads.db"
    engine = create_engine(f"sqlite:///{path}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(record())
        session.add(record(type=FileType.FILE, path="a", name="a"))
        session.commit()
    engine.dispose()
    backup = tmp_path / "backup.db"
    shutil.copyfile(path, backup)
    engine = create_engine(f"sqlite:///{path}")
    with Session(engine) as session:
        for row in session.exec(
            select(FileDownloadInfo).where(FileDownloadInfo.type == FileType.MIXED)
        ):
            session.delete(row)
        session.commit()
        remaining = session.exec(select(FileDownloadInfo)).all()
        assert len(remaining) == 1 and remaining[0].archive_paths == ["a"]
    engine.dispose()
    shutil.copyfile(backup, path)
    engine = create_engine(f"sqlite:///{path}")
    with Session(engine) as session:
        restored = session.exec(select(FileDownloadInfo)).all()
        assert sorted(row.archive_paths for row in restored) == [
            ["a"],
            ["a", "b", "folder"],
        ]
    engine.dispose()


def test_history_is_scoped_and_delete_revokes_downloads(download_http):
    open_client, general, user, current_user = download_http
    general["service_url"] = "https://files.example.test"
    other = SimpleNamespace(id="another-owner")

    async def check():
        async with open_client() as (client, database):
            for owner in (user, other):
                for path in ("nested/a.txt", "a.txt"):
                    await file_service.generate_download_url(
                        path, "a.txt", FileType.FILE, FileSource.SHARE, owner
                    )
            links, total = await file_service.get_user_share_links(user)
            assert total == 2 and [item.path for item in links] == [
                "a.txt",
                "nested/a.txt",
            ]
            assert all(item.user_id == user.id for item in links)
            assert (await file_service.get_user_share_links(user, "a.txt"))[1] == 1
            assert (await file_service.get_user_share_links(user, search="%"))[1] == 0
            share = links[0]
            url = await file_service.generate_download_url(
                share.path,
                share.name,
                share.type,
                FileSource.DOWNLOAD,
                share_id=share.id,
                base_path=share.path,
            )
            assert not await file_service.delete_share_link(other, share.id)
            assert (await client.get(url)).status_code == 200
            assert (await file_service.get_user_share_links(user))[1] == 2
            assert await file_service.delete_share_link(user, share.id)
            assert (await client.get(url)).status_code == 401
            assert (await file_service.get_user_share_links(other))[1] == 2

    asyncio.run(check())


def test_share_toggle_checks_parent_and_preserves_expiry(download_http):
    open_client, general, user, current_user = download_http
    general["service_url"] = "https://files.example.test"

    async def check():
        async with open_client() as (client, database):
            url = await file_service.generate_download_url(
                "folder", "folder", FileType.DIR, FileSource.SHARE, user
            )
            share = (await file_service.get_user_share_links(user))[0][0]
            current_user.return_value = None

            async def child(path):
                return await file_service.generate_download_url(
                    path, "b.txt", FileType.FILE, FileSource.DOWNLOAD, share_id=share.id
                )

            assert not await child("a.txt")
            assert not await child("folder/../a.txt")
            download_url = await child("folder/b.txt")
            assert (await client.get(download_url)).content == b"beta"
            assert not await file_service.set_share_enabled(
                SimpleNamespace(id="other"), share.id, False
            )
            assert await file_service.set_share_enabled(user, share.id, False)
            assert not await child("folder/b.txt")
            assert (await client.get(download_url)).status_code == 401
            assert (await client.post(download_url)).status_code == 401
            assert await file_service.set_share_enabled(user, share.id, True)
            assert (await client.get(download_url)).content == b"beta"
            refreshed = await file_service.get_download_info(share.id)
            assert (refreshed.expires_at, refreshed.url) == (share.expires_at, url)
            async with database() as session:
                refreshed.expires_at = utc_now() - timedelta(minutes=1)
                session.add(refreshed)
                await session.commit()
            assert (await client.get(download_url)).status_code == 401

    asyncio.run(check())


def test_permanent_share_does_not_extend_download_ttl(download_http):
    open_client, general, user, current_user = download_http
    general["service_url"] = "https://files.example.test"

    async def check():
        async with open_client() as (client, database):
            args = ("a.txt", "a.txt", FileType.FILE)
            for source, days in [
                (FileSource.DOWNLOAD, None),
                (FileSource.SHARE, 1),
                (FileSource.SHARE, 0),
            ]:
                with pytest.raises(ValueError):
                    await file_service.generate_download_url(
                        *args, source, user, never_expires=True, expire_days=days
                    )
            url = await file_service.generate_download_url(
                *args, FileSource.SHARE, user, never_expires=True
            )
            payload = decode_token(url.rsplit("/", 1)[1])
            assert "exp" not in payload
            share = await download.verify_download_token(url.rsplit("/", 1)[1])
            assert share.active_share and share.expires_at_utc is None
            derived = await file_service.generate_download_url(
                *args, FileSource.DOWNLOAD, share_id=share.id
            )
            assert "exp" in decode_token(derived.rsplit("/", 1)[1])
            assert (await client.get(derived)).content == b"alpha"
            assert await file_service.set_share_enabled(user, share.id, False)
            assert (await client.get(derived)).status_code == 401
            assert not await download.verify_download_token(url.rsplit("/", 1)[1])

    asyncio.run(check())


@pytest.mark.parametrize("limit", [1, 3, None])
def test_share_admission_is_atomic_and_last_page_can_download(download_http, limit):
    open_client, general, user, current_user = download_http
    general["service_url"] = "https://files.example.test"

    async def check():
        async with open_client() as (client, database):
            args = ("a.txt", "a.txt", FileType.FILE)
            for bad in [True, 0, -1, 1.5, 2**53]:
                with pytest.raises(ValueError):
                    await file_service.generate_download_url(
                        *args, FileSource.SHARE, user, max_opens=bad
                    )
            await file_service.generate_download_url(
                *args, FileSource.SHARE, user, max_opens=limit, never_expires=limit == 1
            )
            share = (await file_service.get_user_share_links(user))[0][0]

            async def enter():
                return await file_service.record_share_open(share.id)

            assert sum(await asyncio.gather(*(enter() for i in range(8)))) == (
                limit or 8
            )
            derived = await file_service.generate_download_url(
                *args, FileSource.DOWNLOAD, share_id=share.id
            )
            assert (await client.get(derived)).content == b"alpha"
            assert (
                await client.get(derived, headers={"range": "bytes=1-2"})
            ).content == b"lp"
            assert await file_service.set_share_enabled(user, share.id, False)
            assert not await enter()
            assert await file_service.set_share_enabled(user, share.id, True)
            latest = await file_service.get_download_info(share.id)
            assert latest.open_count == (limit or 8)
            assert latest.exhausted == (limit is not None)
            assert await enter() == (limit is None)
            assert await file_service.delete_share_link(user, share.id)
            assert not await enter()

    asyncio.run(check())


def test_clear_invalid_shares_across_pages_and_owners(download_http):
    open_client, general, user, _ = download_http
    other = SimpleNamespace(id="another-owner")
    general["service_url"] = "https://files.example.test"

    def metadata(path):
        if path == "missing":
            raise StorageFileNotFoundError(path)
        if path == "offline":
            raise OSError()
        return SimpleNamespace(
            type=FileType.DIR if path == "changed" else FileType.FILE
        )

    async def check():
        async with open_client() as (client, database):
            manager = SimpleNamespace(user_id=user.id, get_file_metadata=metadata)
            for path in [
                "a.txt",
                "disabled",
                "offline",
                "missing",
                "changed",
                "valid",
                "expired",
            ] + [f"ok{i}" for i in range(11)]:
                await file_service.generate_download_url(
                    path,
                    path,
                    FileType.FILE,
                    FileSource.SHARE,
                    user,
                    never_expires=True,
                )
            await file_service.generate_download_url(
                "missing", "missing", FileType.FILE, FileSource.SHARE, other
            )
            async with database() as session:
                links = {
                    row.path: row
                    for row in (
                        await session.scalars(
                            select(FileDownloadInfo).where(
                                FileDownloadInfo.user_id == user.id
                            )
                        )
                    ).all()
                }
                links["disabled"].enabled = False
                links["a.txt"].open_count = links["a.txt"].max_opens = 1
                links["expired"].expires_at = utc_now() - timedelta(minutes=1)
                await session.commit()
            url = await file_service.generate_download_url(
                "a.txt",
                "a.txt",
                FileType.FILE,
                FileSource.DOWNLOAD,
                share_id=links["a.txt"].id,
            )
            assert (await client.get(url)).status_code == 200
            ids, incomplete = await file_service.invalid_share_ids(user, manager)
            assert incomplete
            assert set(ids) == {
                links[k].id for k in ("expired", "a.txt", "missing", "changed")
            }
            assert not await file_service.delete_share_links(other, ids)
            assert await file_service.delete_share_links(user, ids) == 4
            assert not await file_service.delete_share_links(user, ids)
            assert (await client.get(url)).status_code == 401
            assert (await file_service.get_user_share_links(user))[1] == 14
            assert (await file_service.get_user_share_links(other))[1] == 1

    asyncio.run(check())
