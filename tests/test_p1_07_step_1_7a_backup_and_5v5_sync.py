"""
Focused regression tests for TASK-P1-07 Step 1.7A:
Backup Path & 5v5 PvP Form Sync Integrity (Findings B06-F01 through B06-F04).
"""

import os
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

import database
from services import backup as backup_svc


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    import db
    import db.connection as db_conn

    active_db = tmp_path / "active_subdir" / "custom_onboarding.db"
    active_db.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DB_PATH", str(active_db))
    monkeypatch.setattr(database, "DB_PATH", str(active_db))
    monkeypatch.setattr(db_conn, "DB_PATH", str(active_db))
    monkeypatch.setattr(db_conn, "IS_POSTGRES", False)
    db.initialize_all_databases(raise_on_error=True)
    database.init_pvp5v5_tables()
    return active_db


# ---------------------------------------------------------------------------
# 1. B06-F01: Active DB path resolution, WAL safety, and failure handling
# ---------------------------------------------------------------------------

def test_b06_f01_backup_uses_configured_active_db_not_stale_root(tmp_path, monkeypatch):
    import db.connection as db_conn

    # Create a stale root DB and a separate active configured DB with a unique marker
    stale_root_db = tmp_path / "root" / "onboarding.db"
    stale_root_db.parent.mkdir(parents=True, exist_ok=True)
    c_stale = sqlite3.connect(str(stale_root_db))
    c_stale.execute("CREATE TABLE marker (val TEXT);")
    c_stale.execute("INSERT INTO marker VALUES ('STALE_ROOT');")
    c_stale.commit()
    c_stale.close()

    active_db = tmp_path / "configured" / "active_onboarding.db"
    active_db.parent.mkdir(parents=True, exist_ok=True)
    c_active = sqlite3.connect(str(active_db))
    c_active.execute("PRAGMA journal_mode=WAL;")
    c_active.execute("CREATE TABLE marker (val TEXT);")
    c_active.execute("INSERT INTO marker VALUES ('ACTIVE_CONFIGURED_MARKER');")
    c_active.commit()
    c_active.close()

    monkeypatch.setenv("DB_PATH", str(active_db))
    monkeypatch.setattr(backup_svc, "PROJECT_ROOT", str(stale_root_db.parent))
    monkeypatch.setattr(db_conn, "DB_PATH", str(active_db))

    backup_dir = tmp_path / "backups"
    created_backup = backup_svc.perform_sqlite_backup(backup_dir=str(backup_dir))
    assert created_backup != ""
    assert os.path.isfile(created_backup)

    # Verify the backup contains ACTIVE_CONFIGURED_MARKER, not STALE_ROOT
    c_verify = sqlite3.connect(created_backup)
    try:
        rows = c_verify.execute("SELECT val FROM marker;").fetchall()
        assert rows == [("ACTIVE_CONFIGURED_MARKER",)]
    finally:
        c_verify.close()

    # Missing or 0-byte active DB must return "" without falling back to stale_root_db
    missing_db = tmp_path / "configured" / "does_not_exist.db"
    monkeypatch.setenv("DB_PATH", str(missing_db))
    assert backup_svc.perform_sqlite_backup(backup_dir=str(backup_dir)) == ""
