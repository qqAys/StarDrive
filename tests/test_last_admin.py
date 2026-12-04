"""Account management invariants on isolated, file-backed SQLite connections."""

import asyncio
from contextlib import asynccontextmanager
from itertools import combinations_with_replacement

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.crud.user_crud import UserCRUD
from app.models.user_model import User
from app.services.local_db_service import migrate_database
from app.services.user_service import UserManager
from app.utils.time import utc_now

OPERATIONS = ("role", "active", "delete")


@pytest.fixture
def accounts(tmp_path):
    path = tmp_path / "accounts.db"
    migrate_database(f"sqlite+aiosqlite:///{path}")
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def context():
        async with factory() as session:
            yield session

    yield UserManager(user_crud=UserCRUD, db_context=context), factory
    asyncio.run(engine.dispose())


async def seed(factory, count=1):
    async with factory() as session:
        for index in range(count):
            session.add(
                User(
                    email=f"admin{index}@example.com",
                    password_hash="synthetic",
                    is_active=True,
                    is_superuser=True,
                )
            )
        session.add(
            User(
                email="inactive@example.com",
                password_hash="synthetic",
                is_active=False,
                is_superuser=True,
            )
        )
        session.add(
            User(
                email="deleted@example.com",
                password_hash="synthetic",
                is_active=True,
                is_superuser=True,
                deleted_at=utc_now(),
            )
        )
        session.add(User(email="member@example.com", password_hash="synthetic"))
        await session.commit()


async def change(manager, operation, email="admin0@example.com"):
    if operation == "role":
        await manager.set_superuser(email=email, is_superuser=False)
    elif operation == "active":
        await manager.set_active(email=email, is_active=False)
    else:
        await manager.soft_delete_user(email=email)


async def snapshot(factory):
    async with factory() as session:
        users = (await session.execute(select(User))).scalars().all()
        return {
            u.email: (u.is_superuser, u.is_active, u.deleted_at, u.token_version)
            for u in users
        }


@pytest.mark.parametrize("operation", OPERATIONS)
def test_last_admin_refusal_is_unchanged_and_can_handoff(accounts, operation):
    manager, factory = accounts

    async def run():
        await seed(factory)
        await manager.initialize()
        before = await snapshot(factory)
        for _ in range(2):
            with pytest.raises(ValueError, match="administrator"):
                await change(manager, operation)
            assert await snapshot(factory) == before
        # Inactive and deleted administrators do not count. Activating a real
        # replacement makes the exact same request legal.
        await manager.set_active(email="inactive@example.com", is_active=True)
        await change(manager, operation)
        state = await snapshot(factory)
        assert state["inactive@example.com"][:2] == (True, True)
        assert state["admin0@example.com"] != before["admin0@example.com"]
        await manager.initialize()
        assert not await manager.setup_required()
        if operation == "delete":
            with pytest.raises(ValueError, match="does not exist"):
                await change(manager, operation)
        else:
            await change(manager, operation)
        async with factory() as session:
            assert await UserCRUD.count_available_admins(session) == 1

    asyncio.run(run())


@pytest.mark.parametrize("operation", OPERATIONS)
def test_regular_and_inactive_users_remain_modifiable(accounts, operation):
    manager, factory = accounts

    async def run():
        await seed(factory)
        await change(manager, operation, "member@example.com")
        await change(manager, operation, "inactive@example.com")
        if operation != "delete":
            await manager.set_superuser(email="member@example.com", is_superuser=True)
        async with factory() as session:
            assert await UserCRUD.count_available_admins(session) >= 1

    asyncio.run(run())


@pytest.mark.parametrize(
    "operations", list(combinations_with_replacement(OPERATIONS, 2))
)
def test_concurrent_removals_preserve_one_admin(accounts, operations):
    manager, factory = accounts

    async def run():
        await seed(factory, count=2)
        for _ in range(20):
            # Restore both candidates for each independent competition.
            for email in ("admin0@example.com", "admin1@example.com"):
                async with factory() as session:
                    user = await UserCRUD.get_by_email(
                        session, email, include_deleted=True
                    )
                    user.is_superuser = True
                    user.is_active = True
                    user.deleted_at = None
                    session.add(user)
                    await session.commit()
            before = await snapshot(factory)
            ready = asyncio.Event()
            arrivals = 0

            async def contender(index):
                nonlocal arrivals
                arrivals += 1
                if arrivals == 2:
                    ready.set()
                await ready.wait()
                return await change(
                    manager, operations[index], f"admin{index}@example.com"
                )

            results = await asyncio.gather(
                contender(0), contender(1), return_exceptions=True
            )
            assert sum(result is None for result in results) == 1
            assert sum(isinstance(result, ValueError) for result in results) == 1
            state = await snapshot(factory)
            for index, result in enumerate(results):
                if isinstance(result, ValueError):
                    email = f"admin{index}@example.com"
                    assert state[email] == before[email]
            async with factory() as session:
                assert await UserCRUD.count_available_admins(session) == 1

    asyncio.run(run())


@pytest.mark.parametrize("operation", OPERATIONS)
def test_failed_commit_rolls_back_and_session_can_retry(
    accounts, monkeypatch, operation
):
    manager, factory = accounts

    async def run():
        await seed(factory, count=2)
        before = await snapshot(factory)
        async with factory() as session:

            @asynccontextmanager
            async def context():
                yield session

            manager.db_context = context
            original = session.commit

            async def fail():
                await session.flush()
                raise RuntimeError("synthetic commit failure")

            monkeypatch.setattr(session, "commit", fail)
            with pytest.raises(RuntimeError, match="synthetic"):
                await change(manager, operation)
            assert await snapshot(factory) == before
            monkeypatch.setattr(session, "commit", original)
            await change(manager, operation)
            # Reuse the same session after a policy refusal as well.
            with pytest.raises(ValueError, match="administrator"):
                await change(manager, operation, "admin1@example.com")
            await manager.set_superuser(email="member@example.com", is_superuser=True)
            assert await UserCRUD.count_available_admins(session) >= 1

    asyncio.run(run())


def test_lock_timeout_rolls_back_and_allows_retry(accounts):
    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    manager, factory = accounts

    async def run():
        await seed(factory, count=2)
        before = await snapshot(factory)
        async with factory() as blocked, factory() as holder:
            # Set a short timeout on this synthetic connection only.
            await blocked.execute(text("PRAGMA busy_timeout=1"))
            await blocked.rollback()

            @asynccontextmanager
            async def context():
                yield blocked

            manager.db_context = context
            await holder.execute(text("BEGIN IMMEDIATE"))
            try:
                with pytest.raises(OperationalError, match="locked"):
                    await change(manager, "active")
                assert not blocked.in_transaction()
                assert await snapshot(factory) == before
            finally:
                await holder.rollback()
            await change(manager, "active")
            async with factory() as session:
                assert await UserCRUD.count_available_admins(session) == 1

    asyncio.run(run())
