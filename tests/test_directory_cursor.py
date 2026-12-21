import pytest

from app.schemas.file_schema import FileMetadata, DirMetadata
from app.ui.components.directory_cursor import open_directory, _record
from app.ui.components.directory_page import directory_page
from app.storage.drivers.local.backend import LocalStorage
from app.storage.base import StorageError

FILTERS = ("", "all", (None, None), (None, None))


class Listing:
    def __init__(self, n=1001):
        self.n = n
        self.read = 0
        self.closed = False

    def iter_directory(self, path):
        try:
            for i in range(self.n):
                self.read += 1
                name = f"ß-{self.n-i}.txt"
                cls = DirMetadata if i % 19 == 0 else FileMetadata
                yield cls(path=name, name=name, size=i % 7, custom_updated_at=i % 5)
        finally:
            self.closed = True


@pytest.mark.parametrize("field", [None, "name", "size", "updated_at", "extension"])
def test_cursor_matches_snapshot(field):
    stream = Listing()
    cursor = open_directory(stream, ".")
    assert stream.read == 101
    all_rows = [_record(item) for item in Listing().iter_directory(".")]
    actual = []
    for page in range(1, 12):
        query = dict(rowsPerPage=100, page=page, sortBy=field, descending=True)
        rows, state = cursor.page(query, FILTERS, None)
        if field:
            assert rows == directory_page(all_rows, query, None)[0]
        else:
            assert [r["path"] for r in rows] == [
                r["path"] for r in all_rows[(page - 1) * 100 : page * 100]
            ]
        actual.extend(row["path"] for row in rows)
    assert len(set(actual)) == len(actual) == state["rowsNumber"] == 1001
    assert stream.closed
    rows, _ = cursor.page({}, FILTERS, None, locate="ß-999.txt")
    assert "ß-999.txt" in {r["path"] for r in rows}
    rows, state = cursor.page({}, ("SS-999.", *FILTERS[1:]), None)
    assert state["rowsNumber"] == 1 and rows[0]["raw_name"] == "ß-999.txt"
    cursor.close()


def test_cursor_cancel_and_replay():
    stream = Listing()
    cursor = open_directory(stream, ".")
    first = cursor.page({}, FILTERS, None)
    assert cursor.page({}, FILTERS, None) == first
    assert (
        cursor.page(dict(sortBy="name"), FILTERS, None, obsolete=lambda: True) is None
    )
    cursor.close()
    assert stream.closed and stream.read == 101


def test_local_refuses_changed_listing(tmp_path):
    for i in range(150):
        (tmp_path / str(i)).touch()
    cursor = open_directory(LocalStorage(tmp_path), ".")
    (tmp_path / "extra").touch()
    with pytest.raises(StorageError):
        cursor.page(dict(sortBy="size"), FILTERS, None)
    cursor.close()


def test_local_changed_between_cached_pages(tmp_path):
    for i in range(120):
        (tmp_path / str(i)).touch()
    cursor = open_directory(LocalStorage(tmp_path), ".")
    cursor.page({}, FILTERS, None)
    (tmp_path / "new.txt").touch()
    with pytest.raises(ValueError, match="Directory changed"):
        cursor.page({"page": 2}, FILTERS, None)
    cursor.close()


def test_ambiguous_object_key_rejected():
    class Ambiguous:
        def iter_directory(self, path):
            yield DirMetadata(name="data", path="data")
            yield FileMetadata(name="data", path="data")

    with pytest.raises(ValueError, match="Ambiguous"):
        open_directory(Ambiguous(), ".")


def test_remote_continuation_failure_invalidates_read():
    class Interrupted(Listing):
        def iter_directory(self, path):
            yield from super().iter_directory(path)
            raise TimeoutError()

    cursor = open_directory(Interrupted(110), ".")
    assert len(cursor.page({}, FILTERS, None)[0]) == 15
    with pytest.raises(TimeoutError):
        cursor.page(dict(sortBy="name"), FILTERS, None)
    cursor.close()


def test_batch_checks_replacement_after_confirmation(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    from app.ui.components import table

    (tmp_path / "a.txt").write_bytes(b"first")
    backend = LocalStorage(tmp_path)
    rows = open_directory(backend, ".")
    controller = table.FileBrowserTable.__new__(table.FileBrowserTable)
    controller.browser_table = SimpleNamespace(selected=rows)
    controller.file_manager = backend
    controller.authorize = AsyncMock(return_value=True)
    monkeypatch.setattr(table, "notify", Mock())
    assert asyncio.run(controller.confirm_batch(rows))
    (tmp_path / "a.txt").write_bytes(b"second")
    assert not asyncio.run(controller.confirm_batch(rows))
    table.notify.warning.assert_called_once()


def test_tree_keeps_current_branch_visible_without_reading_ahead():
    from pathlib import Path
    from app.ui.components.folder_tree import FolderTree

    stream = Listing()
    cursor = open_directory(stream, ".")
    try:
        tree = FolderTree()
        tree.reveal(Path("."), map(Path, cursor.initial_folders), partial=True)
        rows = tree.rows()
        assert rows[0]["more"] and stream.read == 101
        assert set(tree.visible) == {".", *cursor.initial_folders}
        tree.reveal(Path("z/z"), [Path("z/z/folder"), Path("z/z"), Path("../escape")])
        tree.load(Path("."), [Path(str(i)) for i in range(250)] + [Path("z")])
        rows = tree.rows()
        assert len(rows) == 104
        assert {"z", "z/z", "z/z/folder"} <= tree.visible.keys()
        assert "150" not in tree.visible
        assert stream.read == 101
    finally:
        cursor.close()
