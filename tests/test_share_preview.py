"""Admitted share pages can preview one visible file at a time."""

import asyncio
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from test_s3_storage import storage as s3_backend

from app.api import preview
from app.models.file_download_model import FileDownloadInfo
from app.schemas.file_schema import FileSource, FileType
from app.services import share_preview
from app.services.file_service import StorageManager
from app.services.share_preview import SharePreview, storage_config
from app.utils.time import utc_now


@pytest.fixture
def target(tmp_path, monkeypatch):
    manager = StorageManager(tmp_path)
    manager.set_current_backend("LocalStorage")
    manager.user_id = "owner"
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/clip.mp4").write_bytes(b"0123456789")
    record = FileDownloadInfo(
        name="docs",
        type=FileType.DIR,
        path="docs",
        base_path=".",
        source=FileSource.SHARE,
        user_id=manager.user_id,
        anonymous=True,
        max_opens=1,
        open_count=1,
        access_code="synthetic",
    )
    monkeypatch.setattr(
        share_preview, "get_download_info", AsyncMock(return_value=record.model_copy())
    )
    item = SharePreview(
        record, "visitor", storage_config.current_profile, manager, "docs/clip.mp4"
    )
    yield item
    item.revoke()
    manager.close()


def client():
    app = FastAPI()
    app.include_router(preview.router)

    @app.middleware("http")
    async def test_browser(request, call_next):
        request.scope["session"] = {"id": request.headers.get("test-browser")}
        return await call_next(request)

    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"test-browser": "visitor"},
    )


def url(target):
    return f"/api/preview-file/share/{target.register()}"


def test_session_and_last_open_with_ranges(target):
    async def check():
        async with client() as http:
            endpoint = url(target)
            assert target.share.id not in endpoint and target.path not in endpoint
            assert (
                await http.get(endpoint, headers={"test-browser": "other"})
            ).status_code == 403
            assert (await http.get(endpoint + "x")).status_code == 403
            assert (await http.get(endpoint.replace("/share/", "/"))).status_code == 401
            original = await http.get(endpoint)
            assert original.content == b"0123456789"
            assert original.headers["content-type"] == "video/mp4"
            assert "no-store" in original.headers["cache-control"]
            for byte_range, expected in [
                ("2-4", b"234"),
                ("8-", b"89"),
                ("-3", b"789"),
                ("8-100", b"89"),
                ("-50", b"0123456789"),
            ]:
                result = await http.get(
                    endpoint, headers={"range": f"bytes={byte_range}"}
                )
                assert result.status_code == 206
                assert result.content == expected
                assert int(result.headers["content-length"]) == len(expected)
            for invalid in ("-", "-0", "1-0", "0-1,4-5", "10-", "abc"):
                result = await http.get(endpoint, headers={"range": f"bytes={invalid}"})
                assert result.status_code == 416
                assert result.headers["content-range"] == "bytes */10"
            assert target.share.open_count == 1
            target.revoke()
            assert (await http.get(endpoint)).status_code == 403

    asyncio.run(check())


@pytest.mark.parametrize(
    "path",
    [
        "docs",
        "docs/.hidden",
        "docs/.dir/x",
        "docs/../other",
        "docs/alias.mp4",
        "docs/no-file",
        "docs/child",
        "docs2/other",
        "/docs/clip.mp4",
        r"docs/a\.hidden",
    ],
)
def test_outside_hidden_directory_missing_or_symlink_never_stream(
    target, tmp_path, path
):
    (tmp_path / "other").write_bytes(b"private")
    (tmp_path / "docs/alias.mp4").symlink_to(tmp_path / "other")
    (tmp_path / "docs/child").mkdir()
    (tmp_path / "docs/.hidden").touch()
    target.path = path
    target.manager.download_file_with_stream = Mock(side_effect=AssertionError)

    async def check():
        async with client() as http:
            response = await http.get(url(target))
            assert response.status_code == 403
            assert str(tmp_path) not in response.text
            target.manager.download_file_with_stream.assert_not_called()

    asyncio.run(check())


@pytest.mark.parametrize(
    "change", ["disabled", "expired", "deleted", "owner", "scope", "profile", "access"]
)
def test_each_request_revalidates_the_original_share(target, monkeypatch, change):
    async def check():
        async with client() as http:
            endpoint = url(target)
            assert (await http.get(endpoint)).status_code == 200
            latest = share_preview.get_download_info.return_value
            if change == "disabled":
                latest.enabled = False
            elif change == "expired":
                latest.expires_at = utc_now() - timedelta(seconds=1)
            elif change == "deleted":
                share_preview.get_download_info.return_value = None
            elif change == "owner":
                latest.user_id = "other"
            elif change == "scope":
                latest.path = "."
            elif change == "profile":
                monkeypatch.setattr(storage_config, "current_profile", object())
            elif change == "access":
                latest.access_code = "changed"
            assert not await target.authorized()
            assert (
                await http.get(endpoint, headers={"Range": "bytes=0-1"})
            ).status_code == 403

    asyncio.run(check())


def test_single_file_cannot_switch_to_sibling(target):
    for record in (target.share, share_preview.get_download_info.return_value):
        record.path = target.path
        record.type = FileType.FILE
    assert asyncio.run(target.check_file()) == 10
    target.path = "docs/another.mp4"
    assert not asyncio.run(target.authorized())


def test_office_output_is_private_revocable_and_cleaned(target, tmp_path, monkeypatch):
    target.path = "docs/报价单.docx"
    (tmp_path / target.path).write_bytes(b"office")

    def convert(command, **kwargs):
        assert kwargs["timeout"] == 60
        source = Path(command[-1])
        assert source.name == "document.docx" and source.read_bytes() == b"office"
        assert not source.is_relative_to(tmp_path)
        output = Path(command[command.index("--outdir") + 1])
        (output / "document.pdf").write_bytes(b"%PDF-sample")

    monkeypatch.setattr(share_preview.subprocess, "run", convert)
    target.convert_office("synthetic")
    output = target.pdf
    assert list(output.parent.iterdir()) == [output]

    async def check():
        async with client() as http:
            endpoint = url(target)
            pdf = await http.get(endpoint, headers={"range": "bytes=0-3"})
            assert pdf.content == b"%PDF"
            assert pdf.headers["content-type"] == "application/pdf"
            share_preview.get_download_info.return_value.enabled = False
            assert (await http.get(endpoint)).status_code == 403
            with target.reading():
                target.revoke()
                assert output.is_file()
                assert (await http.get(endpoint)).status_code == 403
            assert not output.parent.exists()

    asyncio.run(check())


def test_svg_response_disallows_script_and_external_content(target, tmp_path):
    target.path = "docs/picture.SVG"
    (tmp_path / target.path).write_text("<svg/>")

    async def check():
        async with client() as http:
            response = await http.get(url(target))
            assert response.status_code == 200
            assert "sandbox" in response.headers["content-security-policy"]
            assert "default-src 'none'" in response.headers["content-security-policy"]
            assert response.headers["x-content-type-options"] == "nosniff"

    asyncio.run(check())


def test_office_size_limit_and_conversion_failure_do_not_issue_urls(
    target, tmp_path, monkeypatch
):
    from types import SimpleNamespace
    from app.ui.components import media_preview

    target.path = "docs/sample.docx"
    source = tmp_path / target.path
    with source.open("wb") as file:
        file.truncate(share_preview.MAX_OFFICE_BYTES + 1)
    viewer = SimpleNamespace(
        shared=target,
        media_type=media_preview.MediaType.OFFICE,
        dialog=SimpleNamespace(value=True),
        preview_url=None,
    )
    monkeypatch.setattr(media_preview, "find_libreoffice_command", lambda: "synthetic")
    convert = Mock(side_effect=ValueError("internal details"))
    monkeypatch.setattr(target, "convert_office", convert)
    asyncio.run(media_preview.MediaDialog._prepare_shared(viewer))
    assert "32 MiB" in viewer.preview_error
    convert.assert_not_called()
    source.write_bytes(b"broken")
    asyncio.run(media_preview.MediaDialog._prepare_shared(viewer))
    convert.assert_called_once()
    assert (
        "internal details" not in viewer.preview_error
        and "32 MiB" not in viewer.preview_error
    )
    assert viewer.preview_url is None
    assert share_preview.lookup_preview(target.key, target.session_id) is None


def test_s3_range_contract(target, s3_backend):
    s3_backend._release = None  # The in-memory SDK fixture has no client resources.
    s3_backend.client.objects["prefix/users/owner/docs/clip.mp4"] = b"0123456789"
    target.manager.register_backend(s3_backend.name, s3_backend)
    target.manager.set_current_backend(s3_backend.name)

    async def check():
        async with client() as http:
            response = await http.get(url(target), headers={"range": "bytes=-3"})
            assert response.status_code == 206 and response.content == b"789"
            assert s3_backend.client.bodies[-1].closed

    asyncio.run(check())


def test_oss_range_contract(target, tmp_path):
    from types import SimpleNamespace
    from test_archive_backends import backend_pair, SyntheticBody

    _, manager, oss = backend_pair(tmp_path)
    manager.user_id = "owner"
    target.manager = manager
    oss.objects["synthetic/users/owner/docs/clip.mp4"] = b"0123456789"
    body = SyntheticBody(b"234")

    def get_object(request):
        assert request.key == "synthetic/users/owner/docs/clip.mp4"
        assert request.range_header == "bytes=2-4"
        return SimpleNamespace(body=body)

    oss.get_object = get_object

    async def check():
        async with client() as http:
            response = await http.get(url(target), headers={"range": "bytes=2-4"})
            assert response.status_code == 206 and response.content == b"234"
            assert body.closed

    asyncio.run(check())
