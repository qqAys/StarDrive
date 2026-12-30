"""Site-wide controls against migrated SQLite, with independent owner sessions."""

import asyncio
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.file_download_model import FileDownloadInfo
from app.models.upload_link import UploadLink
from app.models.user_model import User
from app.schemas.file_schema import FileSource, FileType
from app.security.tokens import create_token
from app.services import admin_link_service as admin, file_service, upload_link_service
from app.services.download_service import verify_download_token
from app.services.local_db_service import migrate_database
from app.services.storage_config_service import storage_config
from app.utils.time import utc_now


@pytest.fixture
def site(tmp_path, monkeypatch):
    dsn = f"sqlite+aiosqlite:///{tmp_path / 'admin-links.db'}"
    migrate_database(dsn)
    engine = create_async_engine(dsn)
    database = async_sessionmaker(engine, expire_on_commit=False)
    for module in (admin, file_service, upload_link_service):
        monkeypatch.setattr(module, "get_db_context", database)
    monkeypatch.setattr(storage_config, "current_profile", SimpleNamespace(id="local"))
    manager, alice, bob = [
        User(
            email=f"{name}@example.test",
            password_hash="unused",
            is_superuser=name == "admin",
        )
        for name in ("admin", "alice", "bob")
    ]

    async def seed(*extra):
        async with database() as db:
            db.add_all([manager, alice, bob, *extra])
            await db.commit()

    yield SimpleNamespace(db=database, seed=seed, manager=manager, alice=alice, bob=bob)
    asyncio.run(engine.dispose())


def link(user, upload=False, path="项目/资料_100%", **kwargs):
    fields = dict(
        user_id=user.id,
        path=path,
        url="https://example.test/link",
        access_code="sample",
    )
    if upload:
        fields.update(profile_id="local")
        return UploadLink(**(fields | kwargs))
    fields.update(
        name=path.split("/")[-1],
        type=FileType.FILE,
        base_path=".",
        source=FileSource.SHARE,
    )
    return FileDownloadInfo(**(fields | kwargs))


@pytest.mark.parametrize("upload", [False, True])
def test_owner_isolation_search_and_concurrent_changes(site, upload):
    async def run():
        first = link(
            site.alice,
            upload,
            open_count=2,
            max_opens=3,
            expires_at=utc_now() + timedelta(hours=1),
        )
        second = link(site.bob, upload)
        private = link(site.alice, source=FileSource.DOWNLOAD)
        await site.seed(
            first, second, private, link(site.bob, upload, "项目/资料B1000")
        )

        async def listing(**filters):
            return await admin.list_links(site.manager, upload=upload, **filters)

        assert (await listing(search="资料_100%"))[1] == 2
        assert (await listing(search="项目/"))[1] == 3
        [row], total, page = await listing(search="ALICE@")
        assert (total, page, row.id, row.status) == (1, 1, first.id, "enabled")
        assert not hasattr(row, "url") and not hasattr(row, "access_code")
        assert row.id not in repr(row)
        personal = (
            upload_link_service.get_user_upload_links
            if upload
            else file_service.get_user_share_links
        )
        assert (await personal(site.manager))[1] == 0
        assert (await personal(site.bob))[1] == 2
        assert not await admin.delete_link(
            site.manager, replace(row, user_id=site.bob.id)
        )
        if not upload:
            wrong = replace(row, id=private.id)
            assert not await admin.toggle_link(site.manager, wrong)
            assert not await admin.delete_link(site.manager, wrong)
        assert (
            sum(
                await asyncio.gather(
                    *(admin.toggle_link(site.manager, row) for _ in range(2))
                )
            )
            == 1
        )
        assert not await admin.delete_link(site.manager, row)
        assert not (await personal(site.alice))[0][0].enabled
        [disabled], _, _ = await listing(status="disabled")
        assert await admin.toggle_link(site.manager, disabled)
        [enabled], _, _ = await listing(search="alice")
        assert enabled == row
        assert await admin.delete_link(site.manager, enabled)
        assert not await admin.delete_link(site.manager, enabled)
        assert (await personal(site.alice))[1] == 0
        assert (await listing(status="enabled"))[1] == 2
        assert (await file_service.get_download_info(private.id)).enabled

    asyncio.run(run())


@pytest.mark.parametrize(
    "changes",
    [
        {"is_superuser": False},
        {"is_active": False},
        {"token_version": 1},
        {"deleted_at": utc_now()},
        {"must_change_password": True},
    ],
)
def test_stale_admin_and_ordinary_user_cannot_query_or_write(site, changes):
    async def run():
        await site.seed(link(site.alice), link(site.bob, True))
        rows = [
            (await admin.list_links(site.manager, upload=kind))[0][0]
            for kind in (False, True)
        ]
        async with site.db() as db:
            await db.execute(
                update(User).where(User.id == site.manager.id).values(**changes)
            )
            await db.commit()
        for row in rows:
            for actor in (site.manager, site.alice, None):
                with pytest.raises(PermissionError):
                    await admin.list_links(actor, upload=row.upload)
                with pytest.raises(PermissionError):
                    await admin.toggle_link(actor, row)
                with pytest.raises(PermissionError):
                    await admin.delete_link(actor, row)
        assert (await file_service.get_user_share_links(site.alice))[0][0].enabled
        assert (await upload_link_service.get_user_upload_links(site.bob))[0][0].enabled

    asyncio.run(run())


def test_status_filters_and_page_after_last_deletion(site):
    async def run():
        await site.seed(
            *(link(site.alice, True, str(i)) for i in range(11)),
            link(site.bob, True, "inactive", profile_id="other"),
            link(site.alice, True, "old", expires_at=utc_now()),
            link(site.alice, True, "spent", open_count=1, max_opens=1),
            link(site.bob, url=None),
        )
        for status, path in (
            ("other", "inactive"),
            ("expired", "old"),
            ("exhausted", "spent"),
        ):
            [row], total, _ = await admin.list_links(
                site.manager, upload=True, status=status
            )
            assert (total, row.path, row.status) == (1, path, status)
        assert (
            await admin.list_links(site.manager, upload=False, status="unavailable")
        )[1] == 1

        async def last_page():
            return await admin.list_links(
                site.manager, upload=True, status="enabled", page=2
            )

        [row], total, page = await last_page()
        assert (total, page) == (11, 2)
        assert await admin.delete_link(site.manager, row)
        rows, total, page = await last_page()
        assert (len(rows), total, page) == (10, 10, 1)

    asyncio.run(run())


def test_share_and_download_revoked_atomically(site):
    async def run():
        share = link(site.alice, open_count=1, max_opens=1)
        child = link(
            site.alice,
            source=FileSource.DOWNLOAD,
            share_id=share.id,
            expires_at=utc_now() + timedelta(minutes=5),
        )
        await site.seed(share, child)
        token = create_token({"download_id": child.id}, timedelta(minutes=5))
        [row], _, _ = await admin.list_links(site.manager, upload=False)
        assert row.status == "exhausted" and await verify_download_token(token)
        assert await admin.toggle_link(site.manager, row)
        assert await verify_download_token(token) is None
        [disabled], _, _ = await admin.list_links(site.manager, upload=False)
        assert await admin.toggle_link(site.manager, disabled)
        assert await verify_download_token(token)
        assert not await file_service.record_share_open(share.id)
        async with site.db() as db:
            await db.execute(
                text(
                    """CREATE TRIGGER fail_parent BEFORE DELETE ON file_downloads
            WHEN OLD.source = 'SHARE' BEGIN SELECT RAISE(ABORT, 'fixture'); END"""
                )
            )
            await db.commit()
        with pytest.raises(IntegrityError):
            await admin.delete_link(site.manager, row)
        assert await verify_download_token(token)
        async with site.db() as db:
            await db.execute(text("DROP TRIGGER fail_parent"))
            await db.commit()
        assert await admin.delete_link(site.manager, row)
        assert await verify_download_token(token) is None
        assert not await file_service.get_download_info(child.id)

    asyncio.run(run())
