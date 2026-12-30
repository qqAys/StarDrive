"""Exercise providers through real backends, replacing only remote SDK clients."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from nicegui import Client, ui

from app.services import file_service, upload_service
from app.storage.base import StorageError, StoragePermissionError
from app.storage.builtin import registry
from app.storage.drivers.aliyun_oss import backend as oss
from app.storage.drivers.s3 import backend as s3
from app.storage.provider import StorageProfileDraft
from app.ui.components.storage_form import StorageForm
from synthetic import SampleProvider
from test_archive_backends import SyntheticBody
from test_file_operation_feedback import SyntheticOSS
from test_s3_storage import Client as S3Client


class OSSClient(SyntheticOSS):
    def __init__(self):
        super().__init__()
        self.objects = {}
        self.bodies = []

    def put_object(self, request):
        self.objects[request.key] = request.body.read() if request.body else b""

    def get_object(self, request):
        data = self.objects[request.key]
        if request.range_header:
            start, end = request.range_header.removeprefix("bytes=").split("-")
            data = data[int(start) : int(end) + 1 if end else None]
        body = SyntheticBody(data)
        self.bodies.append(body)
        return SimpleNamespace(body=body)


@pytest.fixture(params=[p.id for p in registry.providers()] + [SampleProvider.id])
def driver(request, tmp_path, monkeypatch):
    key = request.param
    provider = SampleProvider() if key == SampleProvider.id else registry.require(key)
    monkeypatch.setattr(
        "app.storage.drivers.local.provider.USER_STORAGE_DIR", tmp_path / "users"
    )
    client = None
    expected = set()
    if key == "AliyunOSS":
        expected = {"direct_upload", "direct_download"}
        client = OSSClient()
        monkeypatch.setattr(oss.oss, "Client", lambda config: client)
    elif key == "S3":
        expected = {"direct_upload", "direct_download"}
        client = S3Client()
        client.meta = SimpleNamespace(events=SimpleNamespace(register=Mock()))
        client.close = Mock()
        monkeypatch.setattr(s3.boto3, "client", lambda *a, **kw: client)
    public = {
        "LocalStorage": {"root_path": "ignored"},
        "AliyunOSS": dict(
            region="region",
            endpoint="https://oss.invalid",
            bucket="sample",
            access_key_id="public-id",
            prefix="old",
        ),
        "S3": dict(
            region="region",
            endpoint="https://s3.invalid",
            bucket="sample",
            prefix="old",
        ),
        "Sample": {"space": "test"},
    }[key]
    secrets = {k: "test-token" for k in provider.secret_fields}
    draft = StorageProfileDraft("Contract", key, public, secrets)
    config = provider.validate(draft)
    provider.check_ready(config)
    owner = provider.build(config, "owner")
    other = provider.build(config, "other")
    try:
        yield SimpleNamespace(
            provider=provider,
            draft=draft,
            config=config,
            owner=owner,
            other=other,
            client=client,
            expected=expected,
        )
    finally:
        owner.close()
        other.close()
        if key == "S3":
            owner.close()
            assert client.close.call_count == 2


async def chunks(*parts):
    for part in parts:
        yield part


def test_configuration_and_form(driver, monkeypatch):
    p, cfg = driver.provider, driver.config
    assert driver.owner.name == p.id
    assert isinstance(cfg, p.model)
    assert not set(p.secret_fields).intersection(p.public_fields)
    assert "test-token" not in repr(cfg) + repr(driver.draft)
    assert p.decode(p.public_config(cfg), driver.draft.secrets) == cfg
    with pytest.raises(ValueError):
        p.validate(StorageProfileDraft(" ", p.id, driver.draft.public_config))
    if p.secret_fields:
        with pytest.raises(ValueError):
            p.check_ready(p.decode(p.public_config(cfg), {}))
    if isinstance(p, SampleProvider):
        register_sample(monkeypatch, p)
    with Client(ui.page("/driver-form")) as page:
        try:
            form = StorageForm(
                p.id, {**p.public_config(cfg), **driver.draft.secrets}, True
            )
            assert set(form.controls) == set(p.public_fields) | set(p.secret_fields)
            for name in p.secret_fields:
                assert not form.controls[name].value
                assert form.controls[name].props["type"] == "password"
            assert not form.draft("Edit", "id").secrets
        finally:
            page.delete()


def test_isolation_stream_range_search_and_mutations(driver):
    async def run():
        a, b = driver.owner, driver.other
        assert a.exists(".")
        a.create_directory("资料")
        a.create_directory("资料/空")
        assert a.list_files("资料/空") == []
        await a.upload_file(chunks(b""), "资料/测试0")
        await a.upload_file(chunks(b"abc", b"def"), "资料/测试1")
        assert not b.exists("资料")
        assert {entry.name for entry in a.list_files("资料")} == {
            "空",
            "测试0",
            "测试1",
        }
        assert b"".join(a.download_file_with_stream("资料/测试0")) == b""
        assert b"".join(a.download_file_with_stream("资料/测试1", 2, 3)) == b"cde"
        assert b"".join(a.download_file_with_stream("资料/测试1", 3)) == b"def"
        assert b"".join(a.download_file_with_stream("资料/测试1", 2, 0)) == b""
        with pytest.raises(ValueError):
            list(a.download_file_with_stream("资料/测试1", -1))
        stream = a.download_file_with_stream("资料/测试1")
        next(stream)
        stream.close()
        if driver.client:
            assert all(body.closed for body in driver.client.bodies)
        empty = await a.search("空", ".", 0, 10)
        assert len(empty) == 1 and empty[0].is_dir
        assert await a.get_directory_size(".") == 6
        pages = [await a.search("测试", ".", offset, 1) for offset in range(3)]
        assert [len(page) for page in pages] == [1, 1, 0]
        assert {page[0].name for page in pages[:2]} == {"测试0", "测试1"}
        a.copy_file("资料/测试1", "copy")
        a.move_file("copy", "moved")
        assert a.get_file_metadata("moved").size == 6
        assert not a.exists("copy")
        a.delete_file("moved")
        a.move_file("资料", "新")
        assert a.exists("新/空") and not a.exists("资料")
        a.delete_directory("新")
        assert not a.list_files(".")
        with pytest.raises(StoragePermissionError):
            a.exists("../other/secret")
        with pytest.raises(StoragePermissionError):
            await a.upload_file(chunks(b"x"), "../other/secret")
        assert b.list_files(".") == []

    asyncio.run(run())


def test_conflict_overwrite_and_abort(driver, monkeypatch):
    from pathlib import Path

    a = driver.owner
    manager = file_service.StorageManager(backend=a)
    manager.user_id = "owner"
    manager.set_current_backend(a.name)
    user = SimpleNamespace(id="owner", quota_bytes=0)
    destination = upload_service.UploadDestination(
        manager, Path("."), upload_service.storage_config.current_profile
    )

    async def broken():
        yield b"new"
        raise OSError("interrupted")

    async def run():
        save = upload_service.save_upload
        await save(destination, user, "file", chunks(b"old"), 3)
        with pytest.raises(upload_service.UploadRejected, match="exists"):
            await save(destination, user, "file", chunks(b"new"), 3)
        with pytest.raises((StorageError, OSError)):
            await save(destination, user, "file", broken(), 4, overwrite=True)
        assert b"".join(manager.download_file_with_stream("file")) == b"old"
        await save(destination, user, "file", chunks(b"new"), 3, overwrite=True)
        assert b"".join(manager.download_file_with_stream("file")) == b"new"
        assert [item.name for item in a.list_files(".")] == ["file"]
        for capability in ("direct_download", "direct_upload"):
            value = getattr(manager.capabilities, capability)
            if capability in driver.expected:
                assert callable(value)
            else:
                assert value is None
        monkeypatch.setattr(file_service.settings, "DIRECT_TRANSFER", False)
        assert (
            manager.capabilities.direct_upload
            is manager.capabilities.direct_download
            is None
        )

    asyncio.run(run())


def register_sample(monkeypatch, provider):
    monkeypatch.setattr(registry, "_providers", registry._providers.copy())
    registry.register(provider)


def test_recursive_search_scope_and_extension_filters(driver):
    from app.ui.components.search_cursor import SearchCursor, SearchFilters

    async def scenario():
        owner = driver.owner
        owner.create_directory("project/docs/archive/empty")
        await owner.upload_file(chunks(b""), "project/docs/archive/SAME.PDF")
        await owner.upload_file(chunks(b"x"), "project/docs/archive/same.pdf.txt")
        await owner.upload_file(chunks(b""), "project/docs/same.pdf")
        await owner.upload_file(chunks(b""), "project/docs-old/same.pdf")
        await driver.other.upload_file(chunks(b""), "project/docs/other.pdf")
        manager = file_service.StorageManager(backend=owner)
        manager.set_current_backend(owner.name)

        async def paths(path, filters):
            cursor = SearchCursor(manager, path, "", filters, None, set())
            try:
                results = []
                while page := await cursor.page(1):
                    results.extend(item.path for item in page)
                assert not cursor.failed and len(set(results)) == len(results)
                return set(results)
            finally:
                cursor.close()

        files = SearchFilters(extensions=frozenset({"pdf"}), sizes=(0, 0))
        assert await paths("project/docs", files) == {
            "project/docs/same.pdf",
            "project/docs/archive/SAME.PDF",
        }
        assert await paths("project/docs", SearchFilters(kind="dir")) == {
            "project/docs/archive",
            "project/docs/archive/empty",
        }
        assert await paths(".", files) == {
            "project/docs/same.pdf",
            "project/docs/archive/SAME.PDF",
            "project/docs-old/same.pdf",
        }
        with pytest.raises(StoragePermissionError):
            list(manager.iter_search_entries("../", lambda: False))

    asyncio.run(scenario())
