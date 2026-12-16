"""Run with PYTHONPATH=. in a locked app environment, including on the #47 base."""

from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace as NS
import gc
import sys
import psutil
from app.services.file_service import StorageManager
from app.storage.drivers.s3.backend import S3Storage
from app.storage.drivers.aliyun_oss.backend import AliyunOSSStorage
from app.ui.components.directory_page import directory_page

if hasattr(StorageManager, "iter_directory"):
    from app.ui.components.directory_cursor import open_directory
else:
    from app.ui.components.directory_page import list_directory as open_directory


class Pages:
    calls = 0

    def __init__(self, n):
        self.n = n

    def list_objects_v2(self, req=None, **kwargs):
        self.calls += 1
        start = int(
            (req.continuation_token if req else kwargs.get("ContinuationToken")) or 0
        )
        end = min(self.n, start + (req.max_keys if req else kwargs["MaxKeys"]))
        keys = [f"root/file-{i:06}.txt" for i in range(start, end)]
        if req:
            return NS(
                contents=[NS(key=k, size=1, last_modified=None) for k in keys],
                common_prefixes=[],
                is_truncated=end < self.n,
                next_continuation_token=str(end),
            )
        return dict(
            Contents=[dict(Key=k, Size=1) for k in keys],
            IsTruncated=end < self.n,
            NextContinuationToken=str(end),
        )


def measure(manager, client):
    gc.collect()
    proc = psutil.Process()
    rss = proc.memory_info().rss
    t = perf_counter()
    listing = open_directory(manager, Path("."))
    if isinstance(listing, list):
        rows, _ = directory_page(listing, {}, None)
    else:
        rows, _ = listing.page({}, ("", "all", (None, None), (None, None)), None)
    ms = round((perf_counter() - t) * 1000, 2)
    assert len(rows) == 15
    delta = round((proc.memory_info().rss - rss) / 1048576, 2)
    first_calls = client.calls
    if not isinstance(listing, list):
        ordered, state = listing.page(
            {"sortBy": "name"}, ("", "all", (None, None), (None, None)), None
        )
        assert (
            state["rowsNumber"] == client.n
            and ordered[0]["raw_name"] == "file-000000.txt"
        )
        listing.close()
    return ms, delta, first_calls, round((perf_counter() - t) * 1000, 2), client.calls


def verify_pages(manager, client, remote):
    """Check every path independently of the timing and memory measurements."""
    cursor = open_directory(manager, Path("."))
    filters = ("", "all", (None, None), (None, None))
    seen = bytearray(client.n)
    try:
        for page in range(1, client.n // 100 + 1):
            rows, state = cursor.page(dict(page=page, rowsPerPage=100), filters, None)
            assert len(rows) == 100 and state["page"] == page
            for row in rows:
                index = int(row["path"][5:-4])
                assert 0 <= index < client.n
                assert row["path"] == f"file-{index:06}.txt" and not seen[index]
                seen[index] = 1
        assert all(seen) and cursor.complete and state["rowsNumber"] == client.n
        expected_calls = client.n // 1000 if remote else 0
        assert client.calls == expected_calls
        rows, _ = cursor.page(
            dict(page=1, rowsPerPage=100, sortBy="name"), filters, None
        )
        assert rows[0]["path"] == "file-000000.txt" and client.calls == expected_calls
        return sum(seen), client.calls
    finally:
        cursor.close()


if __name__ == "__main__":
    verify = "--verify-pages" in sys.argv
    for n in [1000, 10000, 100000]:
        with TemporaryDirectory() as root:
            for i in range(n):
                (Path(root) / f"file-{i:06}.txt").touch()
            for driver in [None, S3Storage, AliyunOSSStorage]:

                def trial():
                    client = Pages(n)
                    if driver:
                        backend = driver.__new__(driver)
                        backend.config = NS(bucket="sample")
                        backend.root_prefix = "root"
                        backend.client = client
                        manager = StorageManager(backend=backend)
                    else:
                        manager = StorageManager(root_path=root)
                    manager.set_current_backend(
                        (driver.name if driver else "LocalStorage")
                    )
                    return (
                        verify_pages(manager, client, driver is not None)
                        if verify
                        else measure(manager, client)
                    )

                print(
                    n,
                    driver.name if driver else "Local",
                    trial() if verify else [trial() for _ in range(3)],
                    flush=True,
                )
