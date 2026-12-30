"""Upload links use a disposable SQLite database and real local relay writes."""

import asyncio
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import quote

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlmodel import SQLModel

from app.api.upload import router
from app.models.upload_link import UploadLink
from app.models.user_model import User
from app.services import admin_link_service as admin
from app.services import upload_link_service as links
from app.services.file_service import create_user_storage_manager
from app.services.storage_config_service import storage_config
from app.services.upload_service import UploadDestination
from app.utils.time import utc_now


@pytest.fixture
def invitation(tmp_path, monkeypatch):
    monkeypatch.setattr("app.storage.drivers.local.provider.USER_STORAGE_DIR", tmp_path)
    profile = SimpleNamespace(id="local")
    monkeypatch.setattr(storage_config, "current_profile", profile)
    owner = User(email="owner@example.test", password_hash="unused", quota_bytes=8)
    other = User(email="other@example.test", password_hash="unused")
    visitor = AsyncMock(return_value=None)
    monkeypatch.setattr(
        "app.globals.get_user_manager", lambda: SimpleNamespace(current_user=visitor)
    )
    manager = create_user_storage_manager(owner.id)
    manager.create_directory("收件")
    root = tmp_path / owner.id / "收件"
    application = FastAPI()
    application.include_router(router)

    @application.middleware("http")
    async def session(request, call_next):
        request.scope["session"] = {"id": request.headers.get("test-session", "guest")}
        return await call_next(request)

    @asynccontextmanager
    async def setup(anonymous=True):
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'links.db'}")

        @asynccontextmanager
        async def database():
            async with AsyncSession(engine, expire_on_commit=False) as session:
                yield session

        monkeypatch.setattr(links, "get_db_context", database)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(SQLModel.metadata.create_all)
            async with database() as db:
                db.add_all([owner, other])
                await db.commit()
            url = await links.create_upload_link(
                owner,
                manager,
                "收件",
                "https://example.test/",
                expires_at=None,
                max_opens=1,
                anonymous=anonymous,
            )
            link, _owner = await links.active_upload_link(url.split("/")[-1])
            destination = UploadDestination(
                manager,
                Path(link.path),
                profile,
                admission=links.UploadAdmission(
                    link.id, "guest", None if anonymous else other.id
                ),
            )
            key = destination.register()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=application),
                base_url="https://example.test",
            ) as client:

                async def put(
                    path="a", data=b"123", *, endpoint="/api/upload", **headers
                ):
                    return await client.request(
                        "PUT" if endpoint == "/api/upload" else "POST",
                        endpoint,
                        headers={
                            "X-Upload-Destination": key,
                            "X-Upload-Path": quote(path),
                            "X-Upload-Size": "3",
                            **headers,
                        },
                        content=data,
                    )

                yield SimpleNamespace(
                    link=link,
                    owner=owner,
                    other=other,
                    manager=manager,
                    root=root,
                    put=put,
                    visitor=visitor,
                    database=database,
                )
        finally:
            await engine.dispose()
            manager.close()

    return setup


def test_single_open_concurrency_and_owner_controls(invitation):
    async def run():
        async with invitation() as t:
            link = t.link
            assert (await links.get_user_upload_links(t.other))[1] == 0
            assert (await links.get_user_upload_links(t.owner, search="收"))[1] == 1
            assert not await links.delete_upload_link(t.other, link.id)
            assert not await links.set_upload_enabled(t.other, link.id, False)
            assert (
                sum(
                    await asyncio.gather(
                        *(links.record_upload_open(link) for _ in range(4))
                    )
                )
                == 1
            )
            assert (await t.put("甲/乙")).is_success
            assert (await t.put("丙")).is_success
            assert (t.root / "甲/乙").read_bytes() == b"123"
            assert (await t.put("丁")).json() == {"error": "quota"}
            assert await links.set_upload_enabled(t.owner, link.id, False)
            assert (await t.put()).status_code == 403
            assert await links.set_upload_enabled(t.owner, link.id, True)
            assert not await links.record_upload_open(link)
            assert await links.delete_upload_link(t.owner, link.id)
            assert (await t.put()).status_code == 403
            assert not (t.root / "a").exists()

    asyncio.run(run())


def test_admin_revocation_blocks_existing_upload_destination(invitation, monkeypatch):
    async def run():
        async with invitation() as t:
            monkeypatch.setattr(admin, "get_db_context", t.database)
            actor = User(
                email="admin@example.test", password_hash="unused", is_superuser=True
            )
            async with t.database() as db:
                db.add(actor)
                await db.commit()
            assert await links.record_upload_open(t.link)
            assert (await t.put("received")).is_success
            [row], _, _ = await admin.list_links(actor, upload=True)
            assert await admin.toggle_link(actor, row)
            assert (await t.put("blocked")).status_code == 403
            [disabled], _, _ = await admin.list_links(actor, upload=True)
            assert await admin.toggle_link(actor, disabled)
            assert not await links.record_upload_open(t.link)
            assert (await t.put("resumed")).is_success
            assert await admin.delete_link(actor, row)
            assert (await t.put("deleted")).status_code == 403
            assert sorted(p.name for p in t.root.iterdir()) == ["received", "resumed"]

    asyncio.run(run())


def test_login_required_and_session_bound(invitation):
    async def run():
        async with invitation(anonymous=False) as t:
            assert (await t.put()).status_code == 401
            t.visitor.return_value = t.owner
            assert (await t.put()).status_code == 401
            t.visitor.return_value = t.other
            assert (await t.put(**{"test-session": "another"})).status_code == 403
            assert (await t.put()).is_success
            assert (t.root / "a").read_bytes() == b"123"
            t.visitor.return_value = None
            assert (await t.put("b")).status_code == 401

    asyncio.run(run())


def test_no_overwrite_escape_hidden_or_direct_upload(invitation):
    async def run():
        async with invitation() as t:
            original = t.root / "file"
            original.write_bytes(b"old")
            assert (await t.put("file")).status_code == 409
            assert (
                await t.put("file", **{"X-Upload-Overwrite": "1"})
            ).status_code == 403
            assert original.read_bytes() == b"old"
            assert (await t.put("../other")).status_code == 400
            assert (
                await t.put(".env", **{"X-Upload-Include-Hidden": "1"})
            ).status_code == 403
            assert (await t.put(endpoint="/api/upload/direct/start")).status_code == 403
            (t.root / "alias").symlink_to(t.root.parent)
            assert (await t.put("alias/out")).status_code == 403
            assert not (t.root.parent / "out").exists()
            t.root.rename(t.root.parent / "moved")
            assert (await t.put()).status_code == 403
            assert not t.root.exists()

    asyncio.run(run())


@pytest.mark.parametrize("reason", ["disabled", "expired", "owner", "profile"])
def test_recheck_before_publishing(invitation, reason, monkeypatch):
    async def run():
        async with invitation() as t:

            async def stream():
                yield b"123"
                async with t.database() as db:
                    if reason == "disabled":
                        await links.set_upload_enabled(t.owner, t.link.id, False)
                    elif reason == "expired":
                        (await db.get(UploadLink, t.link.id)).expires_at = (
                            utc_now() - timedelta(seconds=1)
                        )
                    elif reason == "owner":
                        (await db.get(User, t.owner.id)).is_active = False
                    else:
                        monkeypatch.setattr(
                            storage_config, "current_profile", SimpleNamespace(id="new")
                        )
                    await db.commit()

            assert (await t.put(data=stream())).status_code == 403
            assert not list(t.root.iterdir())
            assert not await links.active_upload_link(t.link.id)

    asyncio.run(run())


def test_creation_requires_valid_folder_owner_deadline_and_limit(invitation):
    async def run():
        async with invitation() as t:

            async def create(
                user=t.owner,
                path="收件",
                service_url="https://example.test",
                deadline=None,
                limit=None,
            ):
                return await links.create_upload_link(
                    user,
                    t.manager,
                    path,
                    service_url,
                    expires_at=deadline,
                    max_opens=limit,
                    anonymous=False,
                )

            (t.root / "file").touch()
            assert not await create(t.other)
            assert not await create(path="收件/file")
            assert not await create(path="missing")
            assert not await create(service_url="")
            assert not await create(deadline=utc_now() - timedelta(seconds=1))
            for limit in (0, -1, True, 1.5, 2**53):
                assert not await create(limit=limit)
            deadline = utc_now() + timedelta(days=1)
            url = await create(deadline=deadline, limit=2)
            saved, owner = await links.active_upload_link(url.split("/")[-1])
            assert owner.id == t.owner.id
            assert saved.expires_at_utc == deadline
            assert saved.max_opens == 2 and not saved.anonymous
            assert (await links.get_user_upload_links(t.owner, "收件"))[1] == 2

    asyncio.run(run())
