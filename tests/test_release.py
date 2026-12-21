import json
from unittest.mock import Mock

import pytest

from scripts import release

SHA = "a" * 40
VERSION = "2026.12.9.2"
TAG = "v" + VERSION
DIGEST = "sha256:" + "c" * 64
IMAGES = {"amd64": "sha256:" + "a" * 64, "arm64": "sha256:" + "b" * 64}


def index():
    return {
        "digest": DIGEST,
        "manifests": [
            {"platform": {"os": "linux", "architecture": arch}, "digest": digest}
            for arch, digest in IMAGES.items()
        ],
    }


@pytest.mark.parametrize(
    "version", ["2026.2.29", "2026.12.0", "2026.12.01", "1.2.3", "2026.12.9-rc1"]
)
def test_invalid_calver(version):
    with pytest.raises(ValueError):
        release.version_key(version)


def test_tag_requires_main_first_parent_exact_version_and_notes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text(f'[project]\nversion = "{VERSION}"')
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        f"## 未发布\n\n## {VERSION}\n\n- change\n\n## 2026.12.8\n- old"
    )
    refs = {
        ("rev-list", "--first-parent", "refs/remotes/origin/main"): "newer\n" + SHA,
        ("rev-parse", "HEAD"): SHA,
        ("rev-parse", f"refs/tags/{TAG}^{{commit}}"): SHA,
    }
    monkeypatch.setattr(release, "output", lambda git, *args: refs[args])
    assert release.check_tag(TAG, SHA) == (VERSION, "- change")
    with pytest.raises(ValueError, match="pyproject"):
        release.check_tag("v2026.12.9", SHA)
    changelog.write_text(f"## {VERSION}\n\n## 2026.12.8\n- old")
    with pytest.raises(ValueError, match="CHANGELOG"):
        release.check_tag(TAG, SHA)
    refs["rev-list", "--first-parent", "refs/remotes/origin/main"] = "unrelated"
    with pytest.raises(ValueError, match="first-parent"):
        release.check_tag(TAG, SHA)


def test_remote_tag_may_be_annotated_but_cannot_move_or_disappear(monkeypatch):
    ref = f"refs/tags/{TAG}"
    remote = Mock(
        side_effect=[
            f"object\t{ref}\n{SHA}\t{ref}^{{}}",
            f"{SHA}\t{ref}",
            "",
            f"other\t{ref}",
        ]
    )
    monkeypatch.setattr(release, "output", remote)
    release.confirm_remote(TAG, SHA)
    release.confirm_remote(TAG, SHA)
    for _ in range(2):
        with pytest.raises(ValueError, match="deleted or moved"):
            release.confirm_remote(TAG, SHA)


def test_resume_copies_only_missing_mirror_and_checks_digest(monkeypatch):
    calls = Mock()
    monkeypatch.setattr(release, "output", calls)
    monkeypatch.setattr(
        release,
        "manifest",
        Mock(side_effect=[index(), None, index(), index(), index()]),
    )
    for _ in range(2):
        assert release.publish_images(VERSION, IMAGES) == DIGEST
    calls.assert_called_once_with(
        "skopeo",
        "copy",
        "--all",
        "--preserve-digests",
        f"docker://{release.GHCR}@{DIGEST}",
        f"docker://{release.HUB}:{VERSION}",
    )


def test_conflicting_version_or_missing_architecture_never_gets_replaced(monkeypatch):
    calls = Mock()
    monkeypatch.setattr(release, "output", calls)
    for conflict in (
        None,
        {**index(), "manifests": index()["manifests"][:1]},
        {**index(), "digest": "sha256:" + "d" * 64},
    ):
        monkeypatch.setattr(release, "manifest", Mock(side_effect=[conflict, index()]))
        with pytest.raises(ValueError):
            release.publish_images(VERSION, IMAGES)
    with pytest.raises(ValueError):
        release.publish_images(VERSION, {**IMAGES, "arm64": ""})
    calls.assert_not_called()


def test_existing_release_cannot_rebuild_missing_version_image(monkeypatch):
    calls = Mock()
    monkeypatch.setattr(release, "output", calls)
    monkeypatch.setattr(release, "manifest", Mock(side_effect=[index(), None]))
    with pytest.raises(ValueError, match="missing a version image"):
        release.publish_images(VERSION, IMAGES, f"{SHA} {DIGEST}")
    calls.assert_not_called()


def test_newer_release_and_latest_prevent_downgrade(monkeypatch):
    newer = {"tag_name": "v2026.12.10", "draft": False, "prerelease": False}
    config = {
        "config": {"Labels": {"org.opencontainers.image.version": "2026.12.9.10"}}
    }
    monkeypatch.setattr(
        release,
        "output",
        Mock(side_effect=[json.dumps([[newer]]), json.dumps({"linux/amd64": config})]),
    )
    monkeypatch.setattr(release, "manifest", lambda ref: index())
    with pytest.raises(ValueError, match="newer"):
        release.release_status(TAG)
    with pytest.raises(ValueError, match="Refusing"):
        release.needs_latest(release.HUB, VERSION, "another")


@pytest.mark.parametrize("receipt", ["wrong", f"{SHA} {DIGEST}"])
def test_latest_requires_confirmed_github_release(monkeypatch, receipt):
    for arch, digest in IMAGES.items():
        monkeypatch.setenv(f"{arch.upper()}_DIGEST", digest)
    calls = Mock()
    monkeypatch.setattr(release, "output", calls)
    monkeypatch.setattr(release, "confirm_remote", Mock())
    monkeypatch.setattr(release, "release_status", Mock(side_effect=[None, receipt]))
    monkeypatch.setattr(release, "publish_images", Mock(return_value=DIGEST))
    monkeypatch.setattr(
        release, "manifest", Mock(side_effect=[None, None, index(), index()])
    )
    if receipt == "wrong":
        with pytest.raises(ValueError, match="receipt"):
            release.publish(TAG, SHA, VERSION, "- change")
        assert calls.call_count == 1
    else:
        release.publish(TAG, SHA, VERSION, "- change")
        assert calls.call_count == 3
        for call, repo in zip(calls.call_args_list[1:], (release.GHCR, release.HUB)):
            assert call.args[-2:] == (f"{repo}:latest", f"{repo}@{DIGEST}")
    assert calls.call_args_list[0].args[:5] == (
        "gh",
        "release",
        "create",
        TAG,
        "--verify-tag",
    )
