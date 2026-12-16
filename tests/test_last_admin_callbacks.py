"""Real console callbacks and real SQLite; mock only UI transport and disk usage."""

import asyncio
from unittest.mock import AsyncMock
from types import SimpleNamespace

import pytest

from app.ui.pages.admin import users as console
from test_last_admin import accounts, seed, snapshot
from test_s3_console_callbacks import render_harness


@pytest.mark.parametrize(
    "operation,label",
    [("active", "Enable/Disable"), ("role", "Toggle admin"), ("delete", "Delete")],
)
def test_single_refusal_refreshes_and_allows_handoff(
    monkeypatch, accounts, operation, label
):
    manager, factory = accounts

    async def run():
        await seed(factory)
        find, _, _, _ = render_harness(monkeypatch)
        monkeypatch.setattr(
            console, "get_user_storage_usage", AsyncMock(return_value=0)
        )
        monkeypatch.setattr(
            console,
            "ConfirmDialog",
            lambda *a, **kw: SimpleNamespace(open=AsyncMock(return_value=True)),
        )
        await console._render_user_section(manager)
        table = find("table")
        before = await snapshot(factory)

        async def action():
            row = next(r for r in table.rows if r["email"] == "admin0@example.com")
            task = asyncio.create_task(
                table.handlers["info"](type("Event", (), {"args": row})())
            )
            await asyncio.sleep(0)
            await find("button", label).callback()
            await task

        await action()
        assert await snapshot(factory) == before
        console.notify.success.assert_not_called()
        assert "First enable" in console.notify.error.call_args.args[0]
        assert table.selected == []
        row = next(r for r in table.rows if r["email"] == "admin0@example.com")
        assert row["is_active"] and row["is_superuser"] and not row["is_deleted"]
        # Same registered callback succeeds after a real replacement is enabled.
        await manager.set_active(email="inactive@example.com", is_active=True)
        await action()
        console.notify.success.assert_called_once()
        after = await snapshot(factory)
        assert after != before
        assert (
            sum(
                admin and active and deleted is None
                for admin, active, deleted, _ in after.values()
            )
            == 1
        )

    asyncio.run(run())


@pytest.mark.parametrize(
    "label,operation", [("Disable selected", "active"), ("Delete", "delete")]
)
@pytest.mark.parametrize("count", [1, 2])
def test_batch_summary_matches_persisted_states(
    monkeypatch, accounts, label, operation, count
):
    manager, factory = accounts

    async def run():
        await seed(factory, count=count)
        find, _, _, _ = render_harness(monkeypatch)
        monkeypatch.setattr(
            console, "get_user_storage_usage", AsyncMock(return_value=0)
        )
        monkeypatch.setattr(
            console,
            "ConfirmDialog",
            lambda *a, **kw: SimpleNamespace(open=AsyncMock(return_value=True)),
        )
        await console._render_user_section(manager)
        table = find("table")
        table.selected = [r for r in table.rows if r["email"].startswith("admin")]
        await find("button", label).callback()
        console.notify.success.assert_not_called()
        console.notify.warning.assert_called_once_with(
            f"Succeeded: {count - 1}; failed: 1. The list shows current account states."
        )
        assert table.selected == []
        state = await snapshot(factory)
        assert (
            sum(
                admin and active and deleted is None
                for admin, active, deleted, _ in state.values()
            )
            == 1
        )
        for row in table.rows:
            admin, active, deleted, _ = state[row["email"]]
            assert (row["is_superuser"], row["is_active"], row["is_deleted"]) == (
                admin,
                active,
                deleted is not None,
            )
        assert (
            sum(
                (
                    not state[f"admin{i}@example.com"][1]
                    if operation == "active"
                    else state[f"admin{i}@example.com"][2] is not None
                )
                for i in range(count)
            )
            == count - 1
        )

    asyncio.run(run())


@pytest.mark.parametrize("label", ["Disable selected", "Delete"])
def test_batch_complete_success_keeps_positive_feedback(monkeypatch, accounts, label):
    manager, factory = accounts

    async def run():
        await seed(factory, count=2)
        find, _, _, _ = render_harness(monkeypatch)
        monkeypatch.setattr(
            console, "get_user_storage_usage", AsyncMock(return_value=0)
        )
        monkeypatch.setattr(
            console,
            "ConfirmDialog",
            lambda *a, **kw: SimpleNamespace(open=AsyncMock(return_value=True)),
        )
        await console._render_user_section(manager)
        table = find("table")
        table.selected = [r for r in table.rows if r["email"] == "admin0@example.com"]
        await find("button", label).callback()
        console.notify.error.assert_not_called()
        console.notify.warning.assert_not_called()
        console.notify.success.assert_called_once_with(
            "Updated 1 users." if label == "Disable selected" else "Deleted 1 users."
        )
        assert (
            len(
                [
                    v
                    for v in (await snapshot(factory)).values()
                    if v[0] and v[1] and v[2] is None
                ]
            )
            == 1
        )

    asyncio.run(run())


@pytest.mark.parametrize("label", ["Disable selected", "Delete"])
@pytest.mark.parametrize("failure", ["list", "usage"])
def test_batch_refresh_failure_clears_stale_rows(monkeypatch, accounts, label, failure):
    manager, factory = accounts

    async def run():
        await seed(factory, count=2)
        find, _, _, _ = render_harness(monkeypatch)
        monkeypatch.setattr(
            console, "get_user_storage_usage", AsyncMock(return_value=0)
        )
        monkeypatch.setattr(
            console,
            "ConfirmDialog",
            lambda *a, **kw: SimpleNamespace(open=AsyncMock(return_value=True)),
        )
        await console._render_user_section(manager)
        table = find("table")
        table.selected = [r for r in table.rows if r["email"].startswith("admin")]
        list_users = manager.list_users
        monkeypatch.setattr(
            manager if failure == "list" else console,
            "list_users" if failure == "list" else "get_user_storage_usage",
            AsyncMock(side_effect=RuntimeError("synthetic read failure")),
        )
        with pytest.raises(RuntimeError, match="synthetic read failure"):
            await find("button", label).callback()
        assert table.rows == []
        assert table.selected == []
        assert "Search to reload" in console.notify.error.call_args.args[0]
        console.notify.success.assert_not_called()
        console.notify.warning.assert_not_called()
        state = await snapshot(factory)
        assert (
            sum(
                admin and active and deleted is None
                for admin, active, deleted, _ in state.values()
            )
            == 1
        )
        monkeypatch.setattr(manager, "list_users", list_users)
        monkeypatch.setattr(
            console, "get_user_storage_usage", AsyncMock(return_value=0)
        )
        await find("button", "Search").callback()
        assert table.rows
        for row in table.rows:
            admin, active, deleted, _ = state[row["email"]]
            assert (row["is_superuser"], row["is_active"], row["is_deleted"]) == (
                admin,
                active,
                deleted is not None,
            )
        assert table.selected == []

    asyncio.run(run())
