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
