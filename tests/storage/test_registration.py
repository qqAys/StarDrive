import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from nicegui import Client, ui
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

from app.crud.system_crud import AppSettingCRUD, StorageProfileCRUD
from app.models.system_model import AppSetting, StorageProfile
from app.schemas.file_schema import FileSource, FileType
from app.services import file_service, storage_config_service, upload_service
from app.services.download_service import download_plan
from app.services.storage_config_service import StorageConfigService
from app.storage.base import StorageConfigurationError, StoragePermissionError
from app.storage.builtin import registry
from app.storage.registry import StorageRegistry
from app.ui.components.storage_form import StorageForm, driver_options
from synthetic import SampleProvider


def test_registry_duplicate_unknown_and_unavailable(monkeypatch):
    drivers = StorageRegistry()
    sample = SampleProvider()
    drivers.register(sample)
    with pytest.raises(ValueError, match="Duplicate"):
        drivers.register(SampleProvider())
    assert drivers.providers() == (sample,)
    assert drivers.schema(sample.id) == sample.schema()
    assert drivers.available(sample.id)
    assert not drivers.available("unknown")
    with pytest.raises(ValueError, match="Unsupported"):
        drivers.get("unknown")
    monkeypatch.setattr(sample, "unavailable_reason", lambda: "SDK missing")
    assert not drivers.available(sample.id)
    with pytest.raises(ValueError, match="SDK missing"):
        drivers.require(sample.id)


@pytest.mark.parametrize(
    "change",
    [
        {"url": "file:///tmp"},
        {"mode": "c"},
        {"enabled": 1},
        {"limit": 0},
        {"limit": 1.5},
        {"space": "   "},
    ],
)
def test_server_validates_even_without_ui(change):
    with pytest.raises(ValueError):
        SampleProvider().decode({"space": "test", "enabled": True, **change}, {})


@asynccontextmanager
async def database(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.sqlite'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(storage_config_service, "get_db_context", sessions)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(
                lambda c: SQLModel.metadata.create_all(
                    c, tables=[AppSetting.__table__, StorageProfile.__table__]
                )
            )
        yield sessions
    finally:
        await engine.dispose()


def test_registration_to_relay(tmp_path, monkeypatch):
    async def run():
        assert "Sample" not in driver_options()
        monkeypatch.setattr(registry, "_providers", registry._providers.copy())
        sample = SampleProvider()
        registry.register(sample)
        assert driver_options()[sample.id] == "Sample drive"
        with Client(ui.page("/sample-test")) as page:
            try:
                form = StorageForm(sample.id, {}, False)
                controls = form.controls
                assert not controls["limit"].visible
                controls["enabled"].value = True
                assert controls["limit"].visible
                assert not controls["version"].enabled
                controls["space"].value = "  project  "
                controls["limit"].value = 7
                controls["mode"].value = "b"
                controls["token"].value = "test-token"
                draft = form.draft("Example", None)
            finally:
                page.delete()
        draft.public_config.update(version="tampered", token="leak")
        async with database(tmp_path, monkeypatch) as sessions:
            service = StorageConfigService()
            await service.load()
            original = service.current_profile
            profile = await service.create_or_update_profile(draft)
            assert profile.public_config == dict(
                space="project",
                url="https://test.invalid",
                enabled=True,
                limit=7,
                mode="b",
                version="1",
            )
            assert profile.has_secrets and "test-token" not in repr(profile)
            async with sessions() as session:
                saved = await StorageProfileCRUD.get(session, profile.id)
                encrypted = saved.encrypted_secrets
                assert (
                    encrypted["token"] != "test-token"
                    and "token" not in saved.public_config
                )
            draft.profile_id = profile.id
            draft.secrets = {"token": "wrong"}
            failure = await service.test_profile(draft_config=draft)
            assert not failure.success and "wrong" not in failure.message
            draft.secrets = {"token": "   "}
            assert (await service.test_profile(draft_config=draft)).success
            await service.create_or_update_profile(draft)
            async with sessions() as session:
                assert (
                    await StorageProfileCRUD.get(session, profile.id)
                ).encrypted_secrets == encrypted
            assert (await service.test_profile(profile.id)).success
            await service.activate_profile(profile.id)
            restarted = StorageConfigService()
            await restarted.load()
            assert restarted.current_profile.id == profile.id
            assert restarted.current_config.token == "test-token"
            monkeypatch.setattr(file_service, "storage_config", restarted)
            monkeypatch.setattr(upload_service, "storage_config", restarted)
            user = SimpleNamespace(id="owner", quota_bytes=4)
            manager = file_service.create_user_storage_manager(user.id)
            assert manager.list_backends() == ["Sample"]
            destination = upload_service.UploadDestination(
                manager, Path("."), restarted.current_profile
            )
            plan = await upload_service.direct_upload(
                destination,
                user,
                "start",
                "",
                site_host="test.invalid",
                relative="资料",
                size=4,
            )
            assert plan == {"mode": "relay"}

            async def chunks():
                yield b"12"
                yield b"34"

            await upload_service.save_upload(destination, user, "资料", chunks(), 4)
            info = SimpleNamespace(
                share_id=None, source=FileSource.DOWNLOAD, type=FileType.FILE
            )
            assert await download_plan(manager, info, "test.invalid") == {
                "mode": "relay"
            }
            assert b"".join(manager.download_file_with_stream("资料")) == b"1234"
            assert not file_service.create_user_storage_manager("other").exists("资料")
            with pytest.raises(upload_service.UploadRejected, match="quota"):
                await upload_service.save_upload(
                    destination, user, "another", chunks(), 4
                )
            await upload_service.save_upload(
                destination, user, "资料", chunks(), 4, overwrite=True
            )
            manager.close()
            assert manager._get_current_backend().closed
            monkeypatch.setattr(sample, "unavailable_reason", lambda: "Missing SDK")
            assert sample.id not in driver_options()
            await restarted.load()
            assert restarted.current_profile.id == profile.id
            with pytest.raises(StorageConfigurationError):
                file_service.create_user_storage_manager("owner")
            await restarted.activate_profile(original.id)
            with pytest.raises(ValueError, match="Missing SDK"):
                await restarted.activate_profile(profile.id)
            assert restarted.current_profile.id == original.id

    asyncio.run(run())


def test_legacy_import_and_user_boundary(tmp_path, monkeypatch):
    async def run():
        async with database(tmp_path, monkeypatch) as sessions:
            service = StorageConfigService()
            legacy = dict(
                region="test",
                endpoint="oss.invalid",
                bucket="old",
                access_key_id="public",
                prefix="old",
                **service._encrypt_secrets({"access_key_secret": "test-secret"}),
            )
            async with sessions() as session:
                await AppSettingCRUD.set_value(
                    session, "storage.current_backend", "AliyunOSS"
                )
                await AppSettingCRUD.set_value(
                    session, "storage.oss.config", json.dumps(legacy)
                )
            await service.load()
            assert service.current_backend == "AliyunOSS"
            assert service.current_config.access_key_secret == "test-secret"
            assert service.current_profile.public_config["prefix"] == "old"
            assert len(await service.list_profiles()) == 2
            for user in ("", "..", "a/b", "a\\b"):
                with pytest.raises(StoragePermissionError):
                    service.build_backend(user)

    asyncio.run(run())


def test_bad_credential_on_restart_never_changes_root(tmp_path, monkeypatch):
    async def run():
        async with database(tmp_path, monkeypatch) as sessions:
            async with sessions() as session:
                await StorageProfileCRUD.create(
                    session,
                    name="Existing",
                    backend_type="AliyunOSS",
                    public_config={
                        "bucket": "sample",
                        "region": "region",
                        "endpoint": "oss.invalid",
                        "access_key_id": "public",
                        "access_key_secret": "untrusted",
                    },
                    encrypted_secrets={"access_key_secret": "corrupt"},
                    is_active=True,
                )
            service = StorageConfigService()
            await service.load()
            assert service.current_backend == "AliyunOSS"
            assert "access_key_secret" not in service.current_profile.public_config
            with pytest.raises(StorageConfigurationError):
                service.build_backend("owner")
            assert not (await service.test_profile(service.current_profile.id)).success

    asyncio.run(run())


def test_registry_does_not_load_remote_sdks(tmp_path):
    import os
    import subprocess
    import sys

    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from app.storage.builtin import registry
assert registry.providers()
assert not {"boto3", "alibabacloud_oss_v2"}.intersection(sys.modules)
""",
        ],
        env={**os.environ, "STARDIVE_APP_DATA_DIR": str(tmp_path)},
        check=True,
    )
