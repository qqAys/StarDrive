from pathlib import Path
from types import SimpleNamespace

import pytest
from alibabacloud_oss_v2.exceptions import OperationError
from alibabacloud_oss_v2.models import (
    CommonPrefix,
    DeletedInfo,
    DeleteMultipleObjectsResult,
)

from app.storage.drivers.aliyun_oss.backend import AliyunOSSStorage
from app.storage.base import StorageConnectionError, StorageError
from app.ui.components.folder_tree import list_folders


def test_folder_tree_uses_only_immediate_oss_prefixes():
    storage = AliyunOSSStorage.__new__(AliyunOSSStorage)
    storage.root_prefix = "stardrive/users/user-1"
    storage._is_dir = lambda _: True

    def pages(prefix, delimiter):
        assert prefix == "stardrive/users/user-1/资料/" and delimiter == "/"
        for name in ["books", ".hidden", "Archive"]:
            yield SimpleNamespace(
                common_prefixes=[CommonPrefix(prefix=f"{prefix}{name}/")],
                contents=[
                    SimpleNamespace(key=f"{prefix}one.txt", size=1, last_modified=None)
                ],
            )

    storage._list_pages = pages
    assert list_folders(storage, Path("资料")) == [
        Path("资料/.hidden"),
        Path("资料/Archive"),
        Path("资料/books"),
    ]


def test_list_files_uses_the_prefix_from_oss_v2_common_prefix():
    """Delimited OSS listings expose directories as CommonPrefix models."""
    storage = AliyunOSSStorage.__new__(AliyunOSSStorage)
    storage.root_prefix = "stardrive/users/user-1"
    storage._is_dir = lambda _: True
    storage._list_pages = lambda *_args, **_kwargs: iter(
        (
            SimpleNamespace(
                common_prefixes=[
                    CommonPrefix(prefix="stardrive/users/user-1/documents/")
                ],
                contents=[],
            ),
        )
    )

    assert storage.list_files("") == [
        storage._directory_metadata("stardrive/users/user-1/documents/")
    ]


@pytest.mark.parametrize("count", [0, 1, 1000, 1001, 2001])
def test_delete_keys_requires_verbose_confirmation(count):
    storage = AliyunOSSStorage.__new__(AliyunOSSStorage)
    storage.config = SimpleNamespace(bucket="synthetic")
    batches = []

    def delete(request):
        assert request.delete.quiet is False
        keys = [item.key for item in request.delete.objects]
        batches.append(keys)
        return DeleteMultipleObjectsResult(
            deleted_objects=[DeletedInfo(key=key) for key in keys]
        )

    storage.client = SimpleNamespace(delete_multiple_objects=delete)
    keys = [f"users/synthetic/{index}" for index in range(count)]
    storage._delete_keys(keys)
    assert batches == [keys[index : index + 1000] for index in range(0, count, 1000)]


@pytest.mark.parametrize(
    "confirmed",
    [None, [], [DeletedInfo(key="other")], [DeletedInfo(key="private-prefix/0")]],
)
def test_delete_keys_stops_on_missing_confirmation(confirmed):
    storage = AliyunOSSStorage.__new__(AliyunOSSStorage)
    storage.config = SimpleNamespace(bucket="synthetic")
    calls = []

    def delete(request):
        calls.append(request)
        return DeleteMultipleObjectsResult(deleted_objects=confirmed)

    storage.client = SimpleNamespace(delete_multiple_objects=delete)
    with pytest.raises(StorageError) as error:
        storage._delete_keys([f"private-prefix/{index}" for index in range(1001)])
    assert len(calls) == 1
    assert "private-prefix" not in str(error.value)


def test_delete_directory_maps_batch_request_failure():
    storage = AliyunOSSStorage.__new__(AliyunOSSStorage)
    storage.config = SimpleNamespace(bucket="synthetic")
    storage.root_prefix = "stardrive/users/user-1"
    private_key = "stardrive/users/user-1/documents/report.txt"

    def list_objects(request):
        assert request.prefix == "stardrive/users/user-1/documents/"
        return SimpleNamespace(
            contents=[SimpleNamespace(key=private_key)], is_truncated=False
        )

    def delete(request):
        assert [item.key for item in request.delete.objects] == [private_key]
        raise OperationError(name="DeleteMultipleObjects", error=TimeoutError())

    storage.client = SimpleNamespace(
        list_objects_v2=list_objects, delete_multiple_objects=delete
    )
    with pytest.raises(StorageConnectionError) as error:
        storage.delete_directory("documents")
    assert private_key not in str(error.value)


@pytest.mark.parametrize("request_times_out", [False, True])
def test_delete_directory_stops_after_later_batch_fails(request_times_out):
    storage = AliyunOSSStorage.__new__(AliyunOSSStorage)
    storage.config = SimpleNamespace(bucket="synthetic")
    storage.root_prefix = "stardrive/users/user-1"
    prefix = f"{storage.root_prefix}/documents/"
    keys = [f"{prefix}{index}" for index in range(2001)]
    sibling = "stardrive/users/user-2/documents/report.txt"
    remaining = dict.fromkeys([*keys, sibling])
    batches = []

    def list_objects(request):
        return SimpleNamespace(
            contents=[
                SimpleNamespace(key=key)
                for key in remaining
                if key.startswith(request.prefix)
            ],
            is_truncated=False,
        )

    def delete(request):
        batch = [item.key for item in request.delete.objects]
        batches.append(batch)
        if len(batches) == 2:
            if request_times_out:
                raise OperationError(name="DeleteMultipleObjects", error=TimeoutError())
            batch = batch[:1]
        for key in batch:
            del remaining[key]
        return DeleteMultipleObjectsResult(
            deleted_objects=[DeletedInfo(key=key) for key in batch]
        )

    storage.client = SimpleNamespace(
        list_objects_v2=list_objects, delete_multiple_objects=delete
    )
    expected_error = StorageConnectionError if request_times_out else StorageError
    with pytest.raises(expected_error) as error:
        storage.delete_directory("documents")

    assert prefix not in str(error.value)
    assert batches == [keys[:1000], keys[1000:2000]]
    retained_start = 1000 if request_times_out else 1001
    assert set(remaining) == {*keys[retained_start:], sibling}


def test_move_directory_retains_copies_when_delete_is_incomplete():
    storage = AliyunOSSStorage.__new__(AliyunOSSStorage)
    storage.config = SimpleNamespace(bucket="synthetic")
    storage.root_prefix = "stardrive/users/user-1"
    src_prefix = f"{storage.root_prefix}/source/"
    dst_prefix = f"{storage.root_prefix}/target/"
    source_files = {
        f"{src_prefix}报告 %.txt": b"report",
        f"{src_prefix}sub/file": b"data",
    }
    objects = source_files.copy()
    expected_copies = {
        dst_prefix + key.removeprefix(src_prefix): data
        for key, data in source_files.items()
    }

    def list_objects(request):
        return SimpleNamespace(
            contents=[
                SimpleNamespace(key=key)
                for key in objects
                if key.startswith(request.prefix)
            ],
            is_truncated=False,
        )

    def copy(request):
        objects[request.key] = objects[request.source_key]

    def delete(request):
        assert [item.key for item in request.delete.objects] == list(source_files)
        assert all(objects[key] == data for key, data in expected_copies.items())
        key = request.delete.objects[0].key
        del objects[key]
        return DeleteMultipleObjectsResult(deleted_objects=[DeletedInfo(key=key)])

    storage.client = SimpleNamespace(
        list_objects_v2=list_objects,
        copy_object=copy,
        delete_multiple_objects=delete,
    )
    with pytest.raises(StorageError):
        storage.move_file("source", "target")

    retained_key = f"{src_prefix}sub/file"
    assert objects == {retained_key: source_files[retained_key], **expected_copies}


def test_cancel_relay_waits_for_staging_file_reader(tmp_path, monkeypatch):
    import asyncio
    import threading
    from pathlib import Path

    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    entered, release = threading.Event(), threading.Event()
    observed = []

    def put(request):
        entered.set()
        assert release.wait(5)
        assert Path(request.body.name).exists()
        observed.append(request.body.read())

    storage = AliyunOSSStorage.__new__(AliyunOSSStorage)
    storage.config = SimpleNamespace(bucket="sample")
    storage.root_prefix = "users/owner"
    storage.client = SimpleNamespace(put_object=put)

    async def data():
        yield b"synthetic"

    async def run():
        task = asyncio.create_task(storage.upload_file(data(), "file"))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert observed == [b"synthetic"]
    assert not list(tmp_path.glob("stardrive-oss-upload-*"))
