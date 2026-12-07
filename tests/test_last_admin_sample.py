"""Exercise the browser fixture's migration setup without browser infrastructure."""

from pathlib import Path
import sqlite3

import pytest

from app.services.local_db_service import migrate_database


def test_last_admin_sample_migrates_and_restarts(tmp_path, monkeypatch):
    tree = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(tree / "tests/browser"))
    from last_admin_sample import prepare_sample

    data = tmp_path / "last-admin-sample"
    prepare_sample(data, tree)
    monkeypatch.chdir(data)
    assert not (data / ".env").exists()
    database = data / "synthetic.db"
    for _ in range(2):
        migrate_database(f"sqlite+aiosqlite:///{database}")
        with sqlite3.connect(database) as connection:
            assert connection.execute(
                "SELECT version_num FROM alembic_version"
            ).fetchone()
            assert connection.execute("SELECT count(*) FROM users").fetchone() == (0,)
    with pytest.raises(FileExistsError):
        prepare_sample(data, tree)
