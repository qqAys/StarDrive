import os
from importlib.metadata import PackageNotFoundError
from pathlib import Path
import tomllib
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

os.environ.setdefault("STARDRIVE_APP_SECRET", "test-secret")

from app.config import Config
from app.core.version import app_version


def test_config_version_ignores_environment_override(monkeypatch):
    monkeypatch.setenv("STARDRIVE_APP_VERSION", "not-a-real-release")

    assert Config().APP_VERSION == app_version()
    assert Config().APP_VERSION != "not-a-real-release"


def test_app_version_comes_from_package_metadata(monkeypatch):
    metadata_version = Mock(return_value="2099.1.2")
    monkeypatch.setattr("app.core.version.version", metadata_version)

    assert app_version() == "2099.1.2"
    metadata_version.assert_called_with("stardrive")


def test_app_version_falls_back_to_project_metadata(monkeypatch):
    monkeypatch.setenv("STARDRIVE_APP_VERSION", "not-a-real-release")
    monkeypatch.setattr(
        "app.core.version.version", Mock(side_effect=PackageNotFoundError("stardrive"))
    )
    project_file = Path(__file__).resolve().parents[1] / "pyproject.toml"
    with project_file.open("rb") as file:
        expected = tomllib.load(file)["project"]["version"]

    assert app_version() == expected


def test_app_secret_accepts_legacy_unprefixed_environment_variable(monkeypatch):
    monkeypatch.delenv("STARDRIVE_APP_SECRET", raising=False)
    monkeypatch.setenv("APP_SECRET", "legacy-local-secret")

    assert Config(_env_file=None).APP_SECRET == "legacy-local-secret"


def test_app_secret_is_required_when_no_environment_or_env_file_is_available(
    monkeypatch,
):
    monkeypatch.delenv("STARDRIVE_APP_SECRET", raising=False)
    monkeypatch.delenv("APP_SECRET", raising=False)

    with pytest.raises(ValidationError, match="APP_SECRET"):
        Config(_env_file=None)
