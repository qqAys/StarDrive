import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.schemas.file_schema import DirMetadata, FileMetadata
from app.ui.components.table import FileBrowserTable


class FakeRefreshable:
    targets = [object()]

    def __init__(self):
        self.active = 0
        self.max_active = 0
        self.calls = 0

    async def refresh(self):
        self.calls += 1
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(0)
        self.active -= 1


def test_refresh_serializes_concurrent_refreshable_calls():
    async def run_test():
        table = FileBrowserTable.__new__(FileBrowserTable)
        table.refresh_func = FakeRefreshable()
        table._refresh_lock = asyncio.Lock()

        await asyncio.gather(table.refresh(), table.refresh())

        assert table.refresh_func.calls == 2
        assert table.refresh_func.max_active == 1

    asyncio.run(run_test())


@pytest.fixture
def filter_table():
    table = FileBrowserTable.__new__(FileBrowserTable)
    table.user_timezone = None
    table.name_filter = ""
    table.directory_rows = [
        {"raw_name": "Report.TXT", "path": "Report.TXT", "type": "file"},
        {"raw_name": "中文资料", "path": "中文资料", "type": "dir"},
        {"raw_name": "a[1]%.txt", "path": "a[1]%.txt", "type": "file"},
    ]
    for row in table.directory_rows:
        row.update(metadata_size=0, metadata_updated_at=None, extension="-")
    table.browser_table = SimpleNamespace(
        rows=list(table.directory_rows),
        selected=list(table.directory_rows),
        pagination={"page": 8, "rowsPerPage": 15, "sortBy": "name"},
        update=Mock(),
    )
    table.footer_container = Mock()
    table.is_select_mode = True
    return table


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("", ["中文资料", "a[1]%.txt", "Report.TXT"]),
        (None, ["中文资料", "a[1]%.txt", "Report.TXT"]),
        ("rEpOrT", ["Report.TXT"]),
        ("资料", ["中文资料"]),
        ("[1]%", ["a[1]%.txt"]),
        ("missing", []),
    ],
)
def test_filter_change_updates_rows_selection_and_page(filter_table, query, expected):
    asyncio.run(filter_table.handle_name_filter_change(SimpleNamespace(value=query)))

    assert [row["raw_name"] for row in filter_table.browser_table.rows] == expected
    assert filter_table.browser_table.selected == filter_table.browser_table.rows
    assert filter_table.browser_table.pagination == {
        "page": 1,
        "rowsPerPage": 15,
        "sortBy": "name",
        "descending": False,
        "rowsNumber": len(expected),
    }
    filter_table.footer_container.clear.assert_not_called()
    filter_table.browser_table.update.assert_called_once()


def test_clear_restores_rows_without_hidden_selection(filter_table):
    async def run_test():
        await filter_table.handle_name_filter_change(SimpleNamespace(value="资料"))
        await filter_table.handle_name_filter_change(SimpleNamespace(value=None))

    asyncio.run(run_test())
    assert filter_table.browser_table.rows == [
        filter_table.directory_rows[i] for i in (1, 2, 0)
    ]
    assert filter_table.browser_table.selected == [filter_table.directory_rows[1]]


def test_navigation_resets_filter_but_same_directory_preserves_it(
    filter_table, monkeypatch
):
    save_path = Mock()
    monkeypatch.setattr("app.ui.components.table.set_user_last_path", save_path)
    filter_table._current_path = Path("docs")
    filter_table.name_filter = "report"
    filter_table.current_path = Path("docs")
    assert filter_table.name_filter == "report"
    filter_table.refresh = AsyncMock()
    asyncio.run(filter_table.goto_func(Path("other")))
    assert filter_table.name_filter == ""
    save_path.assert_called_once_with(Path("other"))
    filter_table.refresh.assert_awaited_once()


async def command(table, action, path=None, paths=None):
    await table.handle_command(
        SimpleNamespace(
            sender=table.controls, args=dict(action=action, path=path, paths=paths)
        )
    )


async def space(table):
    rows = table.browser_table.selected
    await command(table, "preview", rows[0]["path"] if rows else None)


def test_hidden_mouse_row_and_empty_enter_are_ignored(preview_table):
    table, preview = preview_table
    hidden = table.directory_rows[0]

    async def run_test():
        await table.handle_name_filter_change(SimpleNamespace(value="missing"))
        await command(table, "toggle", hidden["path"])
        await command(table, "open")
        await table.handle_row_double_click(SimpleNamespace(args=[None, hidden, 0]))

    asyncio.run(run_test())
    assert table.browser_table.selected == []
    preview.assert_not_called()


def test_keyboard_moves_only_among_filtered_rows(preview_table):
    table, _ = preview_table
    table.goto_func = AsyncMock()

    async def run_test():
        await table.handle_name_filter_change(SimpleNamespace(value="资料"))
        await command(table, "open", "Report.TXT")
        await command(table, "open", "中文资料")

    asyncio.run(run_test())
    table.goto_func.assert_awaited_once_with(Path("中文资料"))


@pytest.mark.parametrize("prefix", ["local/docs", "oss-prefix/users/sample/docs"])
def test_metadata_rows_share_name_matching(filter_table, prefix):
    metadata = [
        FileMetadata(name="Report.TXT", path=f"{prefix}/Report.TXT"),
        DirMetadata(name="中文资料", path=f"{prefix}/中文资料"),
    ]
    filter_table.directory_rows = [
        {"raw_name": item.name, "path": item.path, "type": item.type}
        for item in metadata
    ]
    asyncio.run(filter_table.handle_name_filter_change(SimpleNamespace(value="REPORT")))
    assert filter_table.browser_table.rows == [filter_table.directory_rows[0]]


@pytest.fixture
def preview_table(filter_table, monkeypatch):
    filter_table.is_select_mode = False
    filter_table.has_dialog_open = False
    filter_table.file_manager = Mock(
        backend_name="LocalStorage", user_id="isolated-user"
    )
    storage = SimpleNamespace(user={"user_id": "isolated-user"})
    app = SimpleNamespace(storage=storage)
    user_manager = SimpleNamespace(
        current_user=AsyncMock(return_value=SimpleNamespace(is_active=True))
    )
    monkeypatch.setattr("app.security.guards.app", app)
    monkeypatch.setattr(
        "app.security.guards.globals.get_user_manager", lambda: user_manager
    )
    monkeypatch.setattr("app.security.guards.navigate_to", Mock())
    monkeypatch.setattr("app.ui.components.table.app", app)
    dialog = Mock()
    dialog.return_value.open = AsyncMock()
    monkeypatch.setattr("app.ui.components.table.MediaDialog", dialog)
    monkeypatch.setattr("app.ui.components.table.notify.error", Mock())
    return filter_table, dialog


async def click_preview(table, args):
    await table.handle_preview_button_click(SimpleNamespace(args=args))


@pytest.mark.parametrize("session", [{}, {"user_id": "other-user"}])
def test_preview_rejects_stale_page_after_session_change(preview_table, session):
    from app.ui.components.table import app

    table, dialog = preview_table
    table.browser_table.selected = [table.directory_rows[0]]
    app.storage.user = session

    async def run_test():
        await click_preview(table, {"path": "Report.TXT"})
        await space(table)

    asyncio.run(run_test())
    dialog.assert_not_called()


@pytest.mark.parametrize("backend", ["LocalStorage", "AliyunOSSStorage"])
def test_preview_button_uses_visible_path_and_existing_user_manager(
    preview_table, backend
):
    table, dialog = preview_table
    table.file_manager.backend_name = backend
    table.file_manager.user_id = "isolated-user"
    table.browser_table.selected = [table.directory_rows[1]]
    selected = list(table.browser_table.selected)
    asyncio.run(click_preview(table, {"path": "Report.TXT", "type": "dir"}))
    dialog.assert_called_once_with(table.file_manager, Path("Report.TXT"))
    dialog.return_value.open.assert_awaited_once()
    assert table.browser_table.selected == selected
    assert table.has_dialog_open is False


@pytest.mark.parametrize(
    "args",
    [
        {},
        None,
        [],
        {"path": None},
        {"path": []},
        {"path": ""},
        {"path": "missing.txt"},
        {"path": "../other-user/private.txt"},
        {"path": "中文资料", "type": "file"},
    ],
)
def test_preview_rejects_missing_forged_and_directory_targets(preview_table, args):
    table, dialog = preview_table
    asyncio.run(click_preview(table, args))
    dialog.assert_not_called()
    assert table.has_dialog_open is False


def test_preview_rejects_hidden_target_and_select_mode(preview_table):
    table, dialog = preview_table

    async def run_test():
        await table.handle_name_filter_change(SimpleNamespace(value="资料"))
        await click_preview(table, {"path": "Report.TXT"})
        await table.handle_name_filter_change(SimpleNamespace(value=""))
        table.is_select_mode = True
        await click_preview(table, {"path": "Report.TXT"})

    asyncio.run(run_test())
    dialog.assert_not_called()


def test_preview_click_and_space_share_guard_and_allow_reopening(preview_table):
    table, dialog = preview_table

    async def run_test():
        entered = asyncio.Event()
        closed = asyncio.Event()

        async def open_dialog():
            entered.set()
            await closed.wait()

        dialog.return_value.open.side_effect = open_dialog
        table.browser_table.selected = [table.directory_rows[0]]
        opening = asyncio.create_task(click_preview(table, {"path": "Report.TXT"}))
        await entered.wait()
        assert table.has_dialog_open is True
        await click_preview(table, {"path": "Report.TXT"})
        await space(table)
        dialog.assert_called_once()
        closed.set()
        await opening
        await space(table)

    asyncio.run(run_test())
    assert dialog.call_count == 2
    assert table.has_dialog_open is False


@pytest.mark.parametrize("failure", ["construct", "open"])
def test_preview_failure_restores_guard_and_reports_existing_error(
    preview_table, failure, monkeypatch
):
    table, dialog = preview_table
    error = Mock()
    monkeypatch.setattr("app.ui.components.table.notify.error", error)
    if failure == "construct":
        dialog.side_effect = RuntimeError("preview unavailable")
    else:
        dialog.return_value.open.side_effect = RuntimeError("preview unavailable")
    asyncio.run(click_preview(table, {"path": "Report.TXT"}))
    assert table.has_dialog_open is False
    error.assert_called_once()
    assert "preview unavailable" in error.call_args.args[0]
    dialog.side_effect = None
    dialog.return_value.open.side_effect = None
    asyncio.run(click_preview(table, {"path": "Report.TXT"}))
    assert dialog.call_count == 2
    assert table.has_dialog_open is False


def test_preview_slot_wires_accessible_button_and_stops_row_events():
    import inspect

    from app.ui.components.file_view import mount

    source = inspect.getsource(mount)
    button = next(line for line in source.splitlines() if 'icon="visibility"' in line)
    assert "v-if=\"props.row.type === 'file'\"" in button
    assert "aria-label=" in button
    assert "@click.stop=\"$parent.$emit('preview'," in button
    assert "@dblclick.stop" in button
    assert "@keydown.stop" in button
    assert "@keyup.stop" in button
    assert (
        "if controller.is_select_mode:\n        columns.remove(controller.action_column)"
        in source
    )
    assert (
        'controller.browser_table.on("preview", controller.handle_preview_button_click)'
        in source
    )


def test_space_preview_rejects_stale_selection_and_directory(preview_table):
    table, dialog = preview_table

    async def run_test():
        for selected in ([], [table.directory_rows[1]], [{"path": "hidden.txt"}]):
            table.browser_table.selected = selected
            await space(table)

    asyncio.run(run_test())
    dialog.assert_not_called()


def test_double_click_opens_preview_without_download_confirmation(
    preview_table, monkeypatch
):
    table, preview = preview_table
    confirm = Mock()
    confirm.return_value.open = AsyncMock(return_value=False)
    monkeypatch.setattr("app.ui.components.table.ConfirmDialog", confirm)
    asyncio.run(
        table.handle_row_double_click(
            SimpleNamespace(args=[None, table.directory_rows[0], 0])
        )
    )
    confirm.return_value.open.assert_not_awaited()
    preview.assert_called_once_with(table.file_manager, Path("Report.TXT"))


@pytest.mark.parametrize("kind, count", [("all", 61), ("file", 60), ("dir", 1)])
def test_type_filter_full_directory_resets_page_and_selection(
    filter_table, kind, count
):
    filter_table.directory_rows = [
        {"raw_name": f"report-{index}", "path": f"report-{index}", "type": "file"}
        for index in range(60)
    ] + [{"raw_name": "reports", "path": "reports", "type": "dir"}]
    filter_table.file_manager = Mock()
    asyncio.run(filter_table.handle_type_filter_change(SimpleNamespace(value=kind)))
    assert filter_table.browser_table.pagination["rowsNumber"] == count
    assert len(filter_table.browser_table.rows) == min(count, 15)
    assert len(filter_table.filtered_rows()) == count
    assert filter_table.browser_table.selected == []
    assert filter_table.browser_table.pagination["page"] == 1
    filter_table.file_manager.assert_not_called()
    assert filter_table.file_manager.mock_calls == []


def test_type_filter_combines_name_and_resets_controls(filter_table):
    filter_table.search_input = SimpleNamespace(set_value=Mock())
    filter_table.type_filter_input = SimpleNamespace(set_value=Mock())

    async def run_test():
        await filter_table.handle_type_filter_change(SimpleNamespace(value="file"))
        await filter_table.handle_name_filter_change(SimpleNamespace(value="资料"))
        assert filter_table.browser_table.rows == []
        await filter_table.reset_filters()

    asyncio.run(run_test())
    assert filter_table.browser_table.rows == [
        filter_table.directory_rows[i] for i in (1, 2, 0)
    ]
    assert filter_table.browser_table.selected == []
    assert filter_table.name_filter == ""
    assert filter_table.type_filter == "all"
    filter_table.search_input.set_value.assert_called_once_with("")
    filter_table.type_filter_input.set_value.assert_called_once_with("all")


def test_empty_type_results_ignore_keyboard(preview_table):
    table, preview = preview_table

    async def run_test():
        await table.handle_type_filter_change(SimpleNamespace(value="dir"))
        await table.handle_name_filter_change(SimpleNamespace(value="missing"))
        for action in ("open", "preview", "toggle", "range"):
            await command(table, action, "Report.TXT")

    asyncio.run(run_test())
    preview.assert_not_called()
    assert table.browser_table.selected == []


def test_type_filter_resets_on_navigation(filter_table, monkeypatch):
    monkeypatch.setattr("app.ui.components.table.set_user_last_path", Mock())
    filter_table._current_path = Path("docs")
    filter_table.type_filter = "dir"
    filter_table.current_path = Path("docs")
    assert filter_table.type_filter == "dir"
    filter_table.current_path = Path("other")
    assert filter_table.type_filter == "all"


def test_invalid_type_selection_restores_all(filter_table):
    asyncio.run(filter_table.handle_type_filter_change(SimpleNamespace(value=None)))
    assert filter_table.type_filter == "all"
    assert filter_table.browser_table.rows == [
        filter_table.directory_rows[i] for i in (1, 2, 0)
    ]


@pytest.fixture
def size_filter_table(filter_table):
    filter_table.minimum_size_input = SimpleNamespace(
        value="", error=None, set_value=Mock()
    )
    filter_table.maximum_size_input = SimpleNamespace(
        value="", error=None, set_value=Mock()
    )
    filter_table.search_input = Mock()
    filter_table.type_filter_input = Mock()
    filter_table.file_manager = Mock()
    for row, size in zip(filter_table.directory_rows, [0, 0, 1048576]):
        row["metadata_size"] = size
        row["raw_size"] = size or -1
    return filter_table


def test_size_callback_zero_clear_and_combinations(size_filter_table):
    table = size_filter_table

    async def run_test():
        table.maximum_size_input.value = "0"
        await table.handle_size_filter_change(None)
        assert table.browser_table.rows == [table.directory_rows[0]]
        assert table.browser_table.selected == []
        assert table.browser_table.pagination["page"] == 1
        await table.handle_type_filter_change(SimpleNamespace(value="dir"))
        assert table.browser_table.rows == []
        table.maximum_size_input.value = ""
        await table.handle_size_filter_change(None)
        assert table.browser_table.rows == [table.directory_rows[1]]
        await table.handle_type_filter_change(SimpleNamespace(value="file"))
        await table.handle_name_filter_change(SimpleNamespace(value="[1]%"))
        table.minimum_size_input.value = "1"
        table.maximum_size_input.value = "1"
        await table.handle_size_filter_change(None)
        assert table.browser_table.rows == [table.directory_rows[2]]

    asyncio.run(run_test())
    assert table.file_manager.mock_calls == []


@pytest.mark.parametrize(
    "lower,upper",
    [("-1", ""), ("nan", ""), ("", "inf"), ("2", "1"), ("abc", "")],
)
def test_size_invalid_input_keeps_last_result(size_filter_table, lower, upper):
    table = size_filter_table

    async def run_test():
        table.maximum_size_input.value = "0"
        await table.handle_size_filter_change(None)
        rows = table.browser_table.rows
        table.browser_table.selected = list(rows)
        table.browser_table.pagination["page"] = 3
        table.browser_table.update.reset_mock()
        table.minimum_size_input.value = lower
        table.maximum_size_input.value = upper
        await table.handle_size_filter_change(None)
        assert table.size_bounds == (None, 0)
        assert table.browser_table.rows is rows
        assert table.browser_table.selected == rows
        assert table.browser_table.pagination["page"] == 3
        assert table.minimum_size_input.error
        assert table.maximum_size_input.error
        table.browser_table.update.assert_not_called()
        await table.reset_filters()
        assert table.size_bounds == (None, None)
        assert table.browser_table.rows == [table.directory_rows[i] for i in (1, 2, 0)]
        assert table.minimum_size_input.error is None
        assert table.maximum_size_input.error is None

    asyncio.run(run_test())
    assert table.file_manager.mock_calls == []


def test_size_navigation_resets_only_on_directory_change(
    size_filter_table, monkeypatch
):
    table = size_filter_table
    monkeypatch.setattr("app.ui.components.table.set_user_last_path", Mock())
    table._current_path = Path("docs")
    table.size_bounds = (0, 1048576)
    table.minimum_size_text = "0"
    table.maximum_size_text = "1"
    table.current_path = Path("docs")
    assert table.size_bounds == (0, 1048576)
    table.current_path = Path("other")
    assert table.size_bounds == (None, None)
    assert table.minimum_size_text == table.maximum_size_text == ""


def test_size_error_correction_applies_new_bounds(size_filter_table):
    table = size_filter_table

    async def run_test():
        table.minimum_size_input.value = "2"
        table.maximum_size_input.value = "1"
        await table.handle_size_filter_change(None)
        assert table.browser_table.rows == table.directory_rows
        assert table.minimum_size_input.error

        table.minimum_size_input.value = "1"
        await table.handle_size_filter_change(None)
        assert table.browser_table.rows == [table.directory_rows[2]]
        assert table.size_bounds == (1048576, 1048576)
        assert table.minimum_size_input.error is None
        assert table.maximum_size_input.error is None
        assert table.browser_table.selected == []
        assert table.browser_table.pagination == {
            "page": 1,
            "rowsPerPage": 15,
            "sortBy": "name",
            "descending": False,
            "rowsNumber": 1,
        }

    asyncio.run(run_test())
    assert table.file_manager.mock_calls == []


@pytest.mark.parametrize("lower,upper", [("", "abc"), ("2", "1"), ("-1", "")])
def test_size_error_survives_real_control_refresh(monkeypatch, lower, upper):
    from zoneinfo import ZoneInfo

    from nicegui import Client, ui

    monkeypatch.setattr("app.ui.components.table.require_user", lambda func: func)
    monkeypatch.setattr(
        "app.ui.components.table.get_user_timezone", lambda: ZoneInfo("UTC")
    )
    monkeypatch.setattr("app.ui.components.table.get_user_last_path", lambda: ".")
    monkeypatch.setattr("app.ui.components.table.set_user_last_path", Mock())
    manager = Mock()
    manager.list_files.return_value = [
        FileMetadata(name="zero.txt", path="zero.txt", size=0),
        FileMetadata(name="large.txt", path="large.txt", size=2097152),
        DirMetadata(name="folder", path="folder"),
    ]

    async def run_test():
        monkeypatch.setattr("nicegui.core.loop", asyncio.get_running_loop())
        with Client(ui.page("/size-filter-refresh-test")) as client:
            try:
                await check_refresh()
            finally:
                client.delete()

    async def check_refresh():
        with ui.element() as container:
            monkeypatch.setattr(
                "app.ui.components.table.app",
                SimpleNamespace(
                    storage=SimpleNamespace(
                        client=ui.context.client, user={"user_id": manager.user_id}
                    )
                ),
            )
            table = FileBrowserTable(
                manager,
                Mock(),
                footer_container=ui.row(),
            )
            table.run_action = AsyncMock()
            await table.refresh()
            assert not table.filter_panel.visible
            assert table.filter_button.props["aria-expanded"] == "false"
            assert table.browser_table.rows[2]["size"] == "0.00 Bytes"
            assert table.browser_table.rows[0]["icon"] == "folder"
            table.toggle_filters()
            assert table.filter_panel.visible
            table.start_date_input.set_value("2026-11-30")
            await table.handle_date_filter_change(None)
            assert table.browser_table.rows == []  # Unknown times are excluded.
            assert table.filter_button.text.endswith("(1)")
            valid_dates = table.date_bounds
            table.end_date_input.set_value("invalid")
            await table.handle_date_filter_change(None)
            date_error = table.end_date_input.error
            assert date_error
            old_date_control = table.end_date_input
            await table.refresh()
            assert table.filter_panel.visible
            assert table.end_date_input is old_date_control
            assert table.end_date_input.value == "invalid"
            assert table.end_date_input.error == date_error
            assert table.end_date_input._props["error"] is True
            assert table.date_bounds == valid_dates
            await table.reset_filters()
            assert table.date_bounds == (None, None)
            assert table.end_date_input.error is None
            assert len(table.browser_table.rows) == 3
            table.maximum_size_input.set_value("1")
            await table.handle_size_filter_change(None)
            table.minimum_size_input.set_value(lower)
            table.maximum_size_input.set_value(upper)
            await table.handle_size_filter_change(None)
            error = table.maximum_size_input.error
            old_control = table.maximum_size_input

            await table.refresh()
            assert table.maximum_size_input is old_control
            assert table.minimum_size_input.value == lower
            assert table.maximum_size_input.value == upper
            assert table.minimum_size_input.error == error
            assert table.maximum_size_input.error == error
            assert error
            assert table.maximum_size_input._props["error"] is True
            assert table.maximum_size_input._props["error-message"] == error
            assert table.size_bounds == (None, 1048576)
            assert [row["raw_name"] for row in table.browser_table.rows] == ["zero.txt"]

            await table.reset_filters()
            await table.refresh()
            assert table.maximum_size_input.error is None
            assert table.minimum_size_input.error is None
            assert len(table.browser_table.rows) == 3
            assert table.filter_button.text == "Filters"
            table.handle_edit_button_click()
            assert table.browser_table.selection == "multiple"
            assert not table.upload_button.visible
            assert not table.new_directory_button.visible
            table.browser_table.selected = [table.browser_table.rows[0]]
            table.run_action.reset_mock()
            await table.refresh()
            table.run_action.assert_not_awaited()
            assert table.browser_table.selected == []
            table.handle_edit_button_click()
            assert table.upload_button.visible
            assert table.browser_table.selection is None
            await table.goto_func(Path("folder"))
            assert not table.filter_panel.visible
        container.delete()

    asyncio.run(run_test())


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (".", []),
        ("a/b/c", []),
        ("a/b/c/d", ["a/b"]),
        ("a/重复/重复/d/e/f", ["a/重复", "a/重复/重复", "a/重复/重复/d"]),
    ],
)
def test_hidden_ancestors_use_complete_paths(path, expected):
    table = FileBrowserTable.__new__(FileBrowserTable)
    table._current_path = Path(path)
    assert table.hidden_ancestor_paths() == [Path(p) for p in expected]


@pytest.mark.parametrize("invalid_target", ["outside", "/a/b", "a/b/../outside", "."])
def test_ancestor_navigation_closes_menu_and_ignores_replayed_callback(invalid_target):
    table = FileBrowserTable.__new__(FileBrowserTable)
    table._current_path = Path("a/b/c/d/e")
    generation = table._breadcrumb_generation = object()
    menu = Mock()
    table.goto_func = AsyncMock()

    async def run_test():
        await table.navigate_hidden_ancestor(Path(invalid_target), generation, menu)
        table.goto_func.assert_not_awaited()
        menu.close.assert_not_called()
        await table.navigate_hidden_ancestor(Path("a/b/c"), generation, menu)
        await table.navigate_hidden_ancestor(Path("a/b"), generation, menu)

    asyncio.run(run_test())
    menu.close.assert_called_once()
    table.goto_func.assert_awaited_once_with(Path("a/b/c"))


def test_refresh_invalidates_old_ancestor_menu():
    table = FileBrowserTable.__new__(FileBrowserTable)
    table._current_path = Path("a/b/c/d/e")
    generation = table._breadcrumb_generation = object()
    table._refresh_lock = asyncio.Lock()
    table.refresh_func = FakeRefreshable()
    table.goto_func = AsyncMock()
    menu = Mock()

    async def run_test():
        await table.refresh()
        await table.navigate_hidden_ancestor(Path("a/b"), generation, menu)

    asyncio.run(run_test())
    table.goto_func.assert_not_awaited()


def test_ancestor_menu_closes_before_failed_navigation():
    table = FileBrowserTable.__new__(FileBrowserTable)
    table._current_path = Path("a/b/c/d/e")
    generation = table._breadcrumb_generation = object()
    menu = Mock()

    async def fail(path):
        menu.close.assert_called_once()
        raise OSError("synthetic listing failure")

    table.goto_func = fail
    with pytest.raises(OSError, match="synthetic listing failure"):
        asyncio.run(table.navigate_hidden_ancestor(Path("a/b"), generation, menu))
    assert table._breadcrumb_generation is not generation


@pytest.mark.parametrize("failure", [FileNotFoundError, OSError])
def test_real_ancestor_menu_navigation_and_home_recovery(monkeypatch, failure):
    """Exercise native menu callbacks and refreshable container replacement."""
    from zoneinfo import ZoneInfo

    from nicegui import Client, events, ui

    monkeypatch.setattr("app.ui.components.table.require_user", lambda func: func)
    monkeypatch.setattr(
        "app.ui.components.table.get_user_timezone", lambda: ZoneInfo("UTC")
    )
    monkeypatch.setattr("app.ui.components.table.get_user_last_path", lambda: ".")
    monkeypatch.setattr("app.ui.components.table.set_user_last_path", Mock())
    deep = Path("a/重复/重复/d/e/f")
    broken = set()
    manager = Mock()

    def listing(path):
        if path in broken:
            raise failure("synthetic listing failure")
        return [
            FileMetadata(name="sample.txt", path=str(Path(path) / "sample.txt"), size=1)
        ]

    manager.list_files.side_effect = listing

    async def click(element):
        before = asyncio.all_tasks()
        for listener in list(element._event_listeners.values()):
            if listener.type == "click":
                events.handle_event(
                    listener.handler,
                    events.ClickEventArguments(sender=element, client=element.client),
                )
        # Native events schedule async handlers as background tasks.
        scheduled = asyncio.all_tasks() - before
        if scheduled:
            await asyncio.wait_for(asyncio.gather(*scheduled), timeout=3)

    def menus(client):
        return [
            element
            for element in client.elements.values()
            if isinstance(element, ui.menu)
            and element.parent_slot.parent.props.get("aria-label")
            not in ("Search scope", "Sort")
        ]

    async def run_test():
        monkeypatch.setattr("nicegui.core.loop", asyncio.get_running_loop())
        with Client(ui.page("/ancestor-recovery-test")) as client:
            try:
                monkeypatch.setattr(
                    "app.ui.components.table.app",
                    SimpleNamespace(
                        storage=SimpleNamespace(
                            client=client, user={"user_id": manager.user_id}
                        )
                    ),
                )
                tables = []
                for _ in range(2):
                    with ui.column():
                        table = FileBrowserTable(
                            manager,
                            Mock(),
                            footer_container=ui.row(),
                        )
                        table.run_action = AsyncMock()
                        await table.refresh()
                        tables.append(table)
                table, other = tables
                assert not menus(client)  # No ancestor menu at the root.
                await table.goto_func(deep)
                expected = ["a/重复", "a/重复/重复", "a/重复/重复/d"]
                menu = menus(client)[0]
                items = list(menu.default_slot.children)
                # Native items render their label in child elements, not in
                # MenuItem._text. Check the complete rendered text per item.
                assert [
                    [
                        element._text
                        for element in item.descendants()
                        if element._text is not None
                    ]
                    for item in items
                ] == [[target] for target in expected]
                selected = table.browser_table.selected = list(table.browser_table.rows)
                menu.open()
                menu.close()
                assert table.current_path == deep
                assert table.browser_table.selected == selected
                for index, target in enumerate(expected):
                    await table.goto_func(deep)
                    menu = menus(client)[0]
                    await click(list(menu.default_slot.children)[index])
                    assert table.current_path == Path(target)
                    assert table.browser_table.rows[0]["path"] == str(
                        Path(target) / "sample.txt"
                    )
                    assert other.current_path == Path(".")
                    # Current breadcrumb still exposes the complete copy-path tooltip.
                    assert any(
                        isinstance(e, ui.tooltip) and e.text == target
                        for e in client.elements.values()
                    )
                await table.goto_func(deep)
                old_item = list(menus(client)[0].default_slot.children)[0]
                await table.refresh()
                await click(old_item)
                assert table.current_path == deep
                menu = menus(client)[0]
                existing_ids = set(client.elements)
                broken.add(expected[0])
                menu.open()
                assert menu.value is True
                await click(list(menu.default_slot.children)[0])
                assert menu.value is False
                assert table.browser_table is None
                assert not table.initial_loading.visible
                assert table.directory_rows == []
                assert not table.footer_container.default_slot.children
                assert any(
                    isinstance(e, ui.label) and e.text == "Failed to load directory."
                    for e in client.elements.values()
                )
                # Find the actual recovery button created after failed refresh.
                home_label = next(
                    e
                    for e in client.elements.values()
                    if e.id not in existing_ids
                    and isinstance(e, ui.label)
                    and e.text == "Home"
                )
                await click(home_label.parent_slot.parent)
                assert table.current_path == Path(".")
                assert table.browser_table.rows[0]["path"] == "sample.txt"
                assert not table.initial_loading.visible
            finally:
                client.delete()

    asyncio.run(run_test())


def test_date_callback_invalid_recovery_clear_and_navigation(filter_table, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    table = filter_table
    table.user_timezone = ZoneInfo("Asia/Shanghai")
    stamp = datetime(2026, 11, 30, 23, 59, 59, tzinfo=table.user_timezone).timestamp()
    table.directory_rows[0]["metadata_updated_at"] = stamp
    table.directory_rows[1]["metadata_updated_at"] = stamp
    table.start_date_input = SimpleNamespace(value="2026-11-30", error=None)
    table.end_date_input = SimpleNamespace(value="2026-11-30", error=None)

    async def run_test():
        await table.handle_date_filter_change(None)
        assert table.browser_table.rows == [
            table.directory_rows[1],
            table.directory_rows[0],
        ]
        assert table.browser_table.selected == []
        assert table.browser_table.pagination["page"] == 1
        valid = table.date_bounds
        table.browser_table.pagination["page"] = 2
        table.end_date_input.value = "2026-11-29"
        await table.handle_date_filter_change(None)
        assert table.date_bounds == valid
        assert table.end_date_input.error
        assert table.browser_table.pagination["page"] == 2
        table.end_date_input.value = "2026-12-01"
        await table.handle_date_filter_change(None)
        assert table.end_date_input.error is None
        table.type_filter = "file"
        table.apply_filters()
        assert table.browser_table.rows == table.directory_rows[:1]
        table.start_date_input.value = ""
        table.end_date_input.value = ""
        await table.handle_date_filter_change(None)
        assert table.browser_table.rows == [
            table.directory_rows[2],
            table.directory_rows[0],
        ]
        table.start_date_input.value = "2027-01-01"
        await table.handle_date_filter_change(None)
        assert table.browser_table.rows == []
        table._current_path = Path("old")
        table.current_path = Path("old")
        assert table.start_date_text == "2027-01-01"
        table.current_path = Path("new")
        assert table.date_bounds == (None, None)
        assert table.start_date_text == table.end_date_text == ""

    monkeypatch.setattr("app.ui.components.table.set_user_last_path", Mock())
    asyncio.run(run_test())


def test_folder_button_uses_only_current_visible_directory(preview_table):
    from app.ui.components.table import app

    table, _ = preview_table
    table.goto_func = AsyncMock()
    table.directory_rows[1]["path"] = "parent/中文资料"

    async def click(name, *, stale=False):
        await table.handle_folder_click(
            SimpleNamespace(
                sender=object() if stale else table.browser_table,
                args={"name": name, "path": "ignored"},
            )
        )

    async def scenario():
        await click("Report.TXT")
        await click("missing")
        await click("中文资料", stale=True)
        table.is_select_mode = True
        await click("中文资料")
        table.is_select_mode = False
        await table.handle_name_filter_change(SimpleNamespace(value="report"))
        await click("中文资料")
        await table.handle_name_filter_change(SimpleNamespace(value=""))
        app.storage.user["user_id"] = "other"
        await click("中文资料")
        table.goto_func.assert_not_awaited()
        app.storage.user["user_id"] = "isolated-user"
        await click("中文资料")
        table.goto_func.assert_awaited_once_with(Path("parent/中文资料"))

    asyncio.run(scenario())


def test_batch_mode_preserves_selection_until_explicit_action(preview_table):
    table, preview = preview_table
    table.is_select_mode = True
    table.back_func = AsyncMock()
    table.run_action = AsyncMock()
    original = list(table.browser_table.selected)

    async def scenario():
        for action in ("open", "preview", "back", "rename", "delete"):
            await command(table, action, "Report.TXT")
        assert table.browser_table.selected == original
        table.clear_selection()
        await command(
            table, "range", "Report.TXT", ["hidden", "Report.TXT", "中文资料"]
        )
        assert table.browser_table.selected == original[:2]
        await command(table, "toggle", "中文资料")
        assert table.browser_table.selected == original[:1]
        await command(table, "all")
        assert table.browser_table.selected == original

    asyncio.run(scenario())
    table.back_func.assert_not_awaited()
    table.run_action.assert_not_awaited()
    preview.assert_not_called()


@pytest.mark.parametrize("field", ["size", "name", "updated_at", "extension"])
def test_snapshot_paging_complete_deterministic_and_bounded(field):
    from app.ui.components.directory_page import directory_page

    rows = [
        dict(
            raw_name=f"Δ{i}",
            path=f"Δ{i}",
            type="file",
            extension=".txt",
            metadata_size=i % 7,
            metadata_updated_at=i % 4,
        )
        for i in range(1000)
    ]
    seen = []
    for page in range(1, 18):
        batch, state = directory_page(
            rows, dict(page=page, rowsPerPage=60, sortBy=field), None
        )
        assert state["rowsNumber"] == 1000 and state["page"] == page
        assert len(batch) == (60 if page < 17 else 40)
        seen.extend(batch)
    assert len(set(r["path"] for r in seen)) == len(rows)
    located, state = directory_page(
        rows, dict(page=1, rowsPerPage=60, sortBy=field), None, locate=seen[742]["path"]
    )
    assert state["page"] == 13 and located[22] == seen[742]
    if field == "size":
        assert [r["metadata_size"] for r in seen] == sorted(
            r["metadata_size"] for r in rows
        )
    batch, state = directory_page(
        rows, dict(page=10**12, rowsPerPage=0, sortBy="path"), None
    )
    assert len(batch) == 10 and state["page"] == 67 and state["sortBy"] == "name"


def test_batch_selection_uses_only_current_page_metadata(filter_table):
    table = filter_table.browser_table
    table.selected = [
        dict(path="Report.TXT", raw_name="other", type="dir"),
        dict(path="hidden"),
        None,
    ]
    filter_table.validate_selection()
    assert table.selected == [table.rows[0]]


@pytest.mark.parametrize("fails", [True, False])
def test_late_listing_cannot_replace_newer_navigation(monkeypatch, fails):
    from zoneinfo import ZoneInfo

    from nicegui import Client, ui

    monkeypatch.setattr("app.ui.components.table.require_user", lambda fn: fn)
    monkeypatch.setattr(
        "app.ui.components.table.get_user_timezone", lambda: ZoneInfo("UTC")
    )
    monkeypatch.setattr("app.ui.components.table.get_user_last_path", lambda: ".")
    monkeypatch.setattr("app.ui.components.table.set_user_last_path", Mock())
    manager = Mock()
    requested = asyncio.Event()
    release = asyncio.Event()

    async def listing(operation, *args):
        if args[-1] == Path("slow"):
            requested.set()
            await release.wait()
            if fails:
                raise OSError("stale failure")
        name = str(args[-1]) + "/report.txt"
        return [
            dict(
                path=name,
                type="file",
                raw_name="report.txt",
                metadata_size=0,
                metadata_updated_at=None,
                extension=".txt",
            )
        ]

    monkeypatch.setattr("app.ui.components.table.finish_io", listing)

    async def scenario():
        monkeypatch.setattr("nicegui.core.loop", asyncio.get_running_loop())
        with Client(ui.page("/superseded-listing-test")) as client:
            try:
                monkeypatch.setattr(
                    "app.ui.components.table.app",
                    SimpleNamespace(
                        storage=SimpleNamespace(
                            client=client, user={"user_id": manager.user_id}
                        )
                    ),
                )
                table = FileBrowserTable(manager, Mock(), footer_container=ui.row())
                await table.refresh()
                original = table.browser_table
                published = []
                show = table.show_page

                def capture(requested):
                    show(requested)
                    published.append(table.browser_table.rows[0]["path"])

                table.show_page = capture
                slot = ui.context.slot

                async def navigate(name):
                    with slot:
                        await table.goto_func(Path(name))

                first = asyncio.create_task(navigate("slow"))
                await asyncio.wait_for(requested.wait(), timeout=2)
                assert original.props["loading"] and original.props["inert"]
                assert not table.initial_loading.visible
                second = asyncio.create_task(navigate("latest"))
                await asyncio.sleep(0)
                assert table.current_path == Path("latest")
                release.set()
                await asyncio.gather(first, second)
                assert table.browser_table is original
                assert published and set(published) == {"latest/report.txt"}
                assert original.rows[0]["path"] == "latest/report.txt"
                assert not original.props.get("loading")
                assert not original.props.get("inert")
                assert not table.initial_loading.visible
                assert not table.busy
                assert all(
                    element._text != "Failed to load directory."
                    for element in client.elements.values()
                    if isinstance(element, ui.label)
                )
            finally:
                release.set()
                client.delete()

    asyncio.run(scenario())


def test_tree_accepts_only_visible_nodes_and_discards_stale_loads(preview_table):
    from app.ui.components.folder_tree import FolderTree

    table, _ = preview_table
    tree = table.folder_tree = FolderTree()
    tree.reveal(Path("."), [Path("docs")])
    sender = table.controls = SimpleNamespace(
        is_deleted=False, props={"folders": tree.rows()}
    )
    table.authorize = AsyncMock(return_value=True)
    table._breadcrumb_generation = object()
    table.goto_func = AsyncMock()
    table.file_manager.iter_directory.return_value = [
        DirMetadata(name="nested", path="docs/nested"),
        FileMetadata(name="file", path="docs/file"),
    ]

    async def send(path, action="toggle"):
        await table.handle_tree(
            SimpleNamespace(sender=sender, args=dict(action=action, path=path))
        )

    async def run():
        for target in ("../escape", "/tmp", "docs/nested", "docs/file", [], None):
            await send(target)
            await send(target, "open")
        table.goto_func.assert_not_awaited()
        table.file_manager.iter_directory.assert_not_called()
        table.authorize.return_value = False
        await send("docs")
        table.file_manager.iter_directory.assert_not_called()
        table.authorize.side_effect = [True, False]
        await send("docs")
        assert "docs/nested" not in tree.visible
        table.authorize.side_effect = None
        table.authorize.return_value = True
        await send("docs")
        assert set(tree.visible) == {".", "docs", "docs/nested"}
        await send("docs", "toggle")
        await send("docs/nested", "open")
        table.goto_func.assert_not_awaited()
        await send("docs")
        await send("docs/nested", "open")
        table.goto_func.assert_awaited_once_with(Path("docs/nested"))
        assert table.file_manager.iter_directory.call_count == 2

    asyncio.run(run())
