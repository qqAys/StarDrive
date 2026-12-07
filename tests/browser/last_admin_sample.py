"""Prepare a fresh isolated working directory for the real application."""

from pathlib import Path


def prepare_sample(data: Path, tree: Path) -> None:
    data.mkdir()  # Refuse to reuse earlier samples or deployment configuration.
    # Alembic resolves its script_location from cwd. Keep cwd isolated rather
    # than using the checkout, which could load a deployment .env file.
    (data / "migrations").symlink_to(tree / "migrations", target_is_directory=True)
