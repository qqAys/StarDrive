import sqlite3

import pytest
from sqlalchemy import create_engine, inspect
from sqlmodel import SQLModel

from app.services.local_db_service import DatabaseMigrationError, migrate_database


def database_url(path):
    return f"sqlite+aiosqlite:///{path}"


def test_empty_database_is_migrated_to_head(tmp_path):
    path = tmp_path / "local.db"

    migrate_database(database_url(path))

    engine = create_engine(f"sqlite:///{path}")
    assert "alembic_version" in inspect(engine).get_table_names()
    assert set(SQLModel.metadata.tables).issubset(inspect(engine).get_table_names())
    engine.dispose()


def test_complete_legacy_database_is_backed_up_and_stamped(tmp_path):
    path = tmp_path / "local.db"
    engine = create_engine(f"sqlite:///{path}")
    SQLModel.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE upload_links")
    engine.dispose()

    migrate_database(database_url(path))

    engine = create_engine(f"sqlite:///{path}")
    assert "alembic_version" in inspect(engine).get_table_names()
    engine.dispose()
    assert list(tmp_path.glob("local.db.bak.*"))


def test_partial_legacy_database_is_rejected_without_backup(tmp_path):
    path = tmp_path / "local.db"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE users (id TEXT PRIMARY KEY)")

    with pytest.raises(DatabaseMigrationError, match="incomplete legacy schema"):
        migrate_database(database_url(path))

    assert not list(tmp_path.glob("local.db.bak.*"))


def test_share_controls_upgrade_and_restore_0003(tmp_path):
    # Snapshot of the two affected tables from 2026.12.21.1, independent of current metadata.
    path = tmp_path / "local.db"
    backup = tmp_path / "before.db"
    with sqlite3.connect(path) as db, sqlite3.connect(backup) as saved:
        db.executescript(
            """
            CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY);
            INSERT INTO alembic_version VALUES ('0003_initial_admin_password');
            CREATE TABLE file_downloads (
                id VARCHAR(26) PRIMARY KEY, name VARCHAR(256) NOT NULL,
                type VARCHAR(5) NOT NULL, path VARCHAR(512) NOT NULL, base_path VARCHAR(512) NOT NULL,
                user_id VARCHAR(26) REFERENCES users(id), share_id VARCHAR(26) REFERENCES file_downloads(id),
                access_code VARCHAR(16), source VARCHAR(8) NOT NULL, url VARCHAR(256),
                expires_at DATETIME, created_at DATETIME);
            INSERT INTO file_downloads VALUES
              ('old','a','FILE','a','.','owner',NULL,'code','SHARE','old-url','2030-01-01','2026-01-01');
        """
        )
        db.backup(saved)
        original = db.execute("SELECT * FROM file_downloads").fetchone()
    migrate_database(database_url(path))
    migrate_database(database_url(path))
    with sqlite3.connect(path) as db, sqlite3.connect(backup) as saved:
        assert db.execute("SELECT * FROM file_downloads").fetchone() == (
            *original,
            1,
            0,
            0,
            None,
        )
        saved.backup(db)
        assert db.execute("SELECT * FROM file_downloads").fetchone() == original
        assert (
            db.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            == "0003_initial_admin_password"
        )
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_upload_links_upgrade_and_restore_0004(tmp_path):
    path = tmp_path / "local.db"
    backup = tmp_path / "before.db"
    with sqlite3.connect(path) as db, sqlite3.connect(backup) as saved:
        db.executescript(
            """
            CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY);
            INSERT INTO alembic_version VALUES ('0004_share_controls');
            CREATE TABLE users (id VARCHAR(26) PRIMARY KEY);
            INSERT INTO users VALUES ('owner');
            CREATE TABLE file_downloads (
                id VARCHAR(26) PRIMARY KEY, name VARCHAR(256) NOT NULL,
                type VARCHAR(5) NOT NULL, path VARCHAR(512) NOT NULL, base_path VARCHAR(512) NOT NULL,
                user_id VARCHAR(26) REFERENCES users(id), share_id VARCHAR(26) REFERENCES file_downloads(id),
                access_code VARCHAR(16), source VARCHAR(8) NOT NULL, url VARCHAR(256),
                expires_at DATETIME, created_at DATETIME, enabled BOOLEAN NOT NULL DEFAULT 1,
                anonymous BOOLEAN NOT NULL DEFAULT 0, open_count INTEGER NOT NULL DEFAULT 0, max_opens INTEGER);
            INSERT INTO file_downloads VALUES
              ('old','a','DIR','a','.','owner',NULL,'code','SHARE','old-url',NULL,'2026-01-01',0,1,2,3);
        """
        )
        db.backup(saved)
        original = db.execute("SELECT * FROM file_downloads").fetchone()
    migrate_database(database_url(path))
    migrate_database(database_url(path))
    with sqlite3.connect(path) as db, sqlite3.connect(backup) as saved:
        assert db.execute("SELECT * FROM file_downloads").fetchone() == original
        assert db.execute("SELECT COUNT(*) FROM upload_links").fetchone() == (0,)
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0005_upload_links",
        )
        saved.backup(db)
        assert db.execute("SELECT * FROM file_downloads").fetchone() == original
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0004_share_controls",
        )
        assert not db.execute("PRAGMA table_info(upload_links)").fetchall()
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
