"""
tests/test_restore_engine.py
Unit and integration tests for Disaster Recovery Restore Engine (scripts/restore_from_r2.py).
"""

import os
import sys
import json
import sqlite3
import tarfile
import tempfile
import pytest
from unittest.mock import patch, MagicMock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import scripts.restore_from_r2 as restore_engine
import services.backup_service as backup_service


def test_verify_sqlite_snapshot_valid():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test_valid.db")
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT);")
        conn.execute("INSERT INTO users (name) VALUES ('TestUser');")
        conn.commit()
        conn.close()

        is_valid, msg, count, tables = restore_engine.verify_sqlite_snapshot(db_path)
        assert is_valid is True
        assert "ok" in msg
        assert count == 1
        assert "users" in tables


def test_verify_sqlite_snapshot_corrupted():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test_corrupt.db")
        with open(db_path, "wb") as f:
            f.write(b"NOT A VALID SQLITE DATABASE FILE HEADER")

        is_valid, msg, count, tables = restore_engine.verify_sqlite_snapshot(db_path)
        assert is_valid is False
        assert count == 0


def test_verify_supabase_export_valid():
    with tempfile.TemporaryDirectory() as tmpdir:
        json_path = os.path.join(tmpdir, "export.json")
        payload = {
            "members": [{"id": 1, "ign": "Alice"}, {"id": 2, "ign": "Bob"}],
            "audit_logs": [{"action": "LOGIN"}],
        }
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(payload, f)

        is_valid, counts = restore_engine.verify_supabase_export(json_path)
        assert is_valid is True
        assert counts["members"] == 2
        assert counts["audit_logs"] == 1


def test_extract_and_verify_archive_end_to_end():
    with tempfile.TemporaryDirectory() as tmpdir:
        sqlite_src = os.path.join(tmpdir, "onboarding_sqlite.db")
        conn = sqlite3.connect(sqlite_src)
        conn.execute("CREATE TABLE mock_roster (id INT, ign TEXT);")
        conn.execute("INSERT INTO mock_roster VALUES (1, 'Valkyrie');")
        conn.commit()
        conn.close()

        supabase_src = os.path.join(tmpdir, "supabase_export.json")
        with open(supabase_src, "w", encoding="utf-8") as f:
            json.dump({"members": [{"id": "uuid-1", "name": "Valkyrie"}]}, f)

        tar_path = os.path.join(tmpdir, "bundle.tar.gz")
        with tarfile.open(tar_path, "w:gz") as tar:
            tar.add(sqlite_src, arcname="onboarding_sqlite.db")
            tar.add(supabase_src, arcname="supabase_export.json")

        with open(tar_path, "rb") as f:
            tar_bytes = f.read()

        passphrase = "test-super-secret-restore-key-123"
        encrypted_bytes = backup_service.encrypt_backup_bytes(tar_bytes, passphrase)

        enc_file_path = os.path.join(tmpdir, "test_backup.enc")
        with open(enc_file_path, "wb") as f:
            f.write(encrypted_bytes)

        extract_dir = os.path.join(tmpdir, "extracted")
        os.makedirs(extract_dir, exist_ok=True)

        res = restore_engine.extract_and_verify_archive(enc_file_path, passphrase, extract_dir)
        assert res["success"] is True
        assert res["sqlite_valid"] is True
        assert res["sqlite_table_count"] == 1
        assert "mock_roster" in res["sqlite_tables"]
        assert res["supabase_valid"] is True
        assert res["supabase_row_counts"]["members"] == 1


def test_extract_fails_on_wrong_passphrase():
    with tempfile.TemporaryDirectory() as tmpdir:
        enc_file = os.path.join(tmpdir, "dummy.enc")
        raw_data = b"some tarball content"
        enc_data = backup_service.encrypt_backup_bytes(raw_data, "correct-passphrase")
        with open(enc_file, "wb") as f:
            f.write(enc_data)

        with pytest.raises(ValueError, match="Decryption failed"):
            restore_engine.extract_and_verify_archive(enc_file, "wrong-passphrase", tmpdir)


def test_extract_fails_on_tampered_ciphertext():
    with tempfile.TemporaryDirectory() as tmpdir:
        enc_file = os.path.join(tmpdir, "tampered.enc")
        raw_data = b"payload to tamper"
        enc_data = bytearray(backup_service.encrypt_backup_bytes(raw_data, "passphrase"))
        # Tamper last byte
        enc_data[-1] ^= 0xFF
        with open(enc_file, "wb") as f:
            f.write(enc_data)

        with pytest.raises(ValueError, match="Decryption failed"):
            restore_engine.extract_and_verify_archive(enc_file, "passphrase", tmpdir)


def test_execute_restore_drill_apply_mode():
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create a mock live database
        live_db = os.path.join(tmpdir, "live_onboarding.db")
        conn = sqlite3.connect(live_db)
        conn.execute("CREATE TABLE live_table (val TEXT);")
        conn.execute("INSERT INTO live_table VALUES ('old_data');")
        conn.commit()
        conn.close()

        # Create a mock backup to restore
        restored_sqlite = os.path.join(tmpdir, "onboarding_sqlite.db")
        conn = sqlite3.connect(restored_sqlite)
        conn.execute("CREATE TABLE new_table (val TEXT);")
        conn.execute("INSERT INTO new_table VALUES ('new_restored_data');")
        conn.commit()
        conn.close()

        supabase_json = os.path.join(tmpdir, "supabase_export.json")
        with open(supabase_json, "w", encoding="utf-8") as f:
            json.dump({"members": []}, f)

        tar_path = os.path.join(tmpdir, "test.tar.gz")
        with tarfile.open(tar_path, "w:gz") as tar:
            tar.add(restored_sqlite, arcname="onboarding_sqlite.db")
            tar.add(supabase_json, arcname="supabase_export.json")

        with open(tar_path, "rb") as f:
            tar_bytes = f.read()

        passphrase = "my-restore-key"
        enc_bytes = backup_service.encrypt_backup_bytes(tar_bytes, passphrase)
        backup_enc_path = os.path.join(tmpdir, "lunaris_backup_test.enc")
        with open(backup_enc_path, "wb") as f:
            f.write(enc_bytes)

        # Run execute_restore_drill with apply_restore=True
        res = restore_engine.execute_restore_drill(
            backup_file_or_key=backup_enc_path,
            verify_only=False,
            apply_restore=True,
            passphrase=passphrase,
            target_live_db=live_db,
        )

        assert res["success"] is True
        assert res["mode"] == "apply"

        # Verify live database now has new_table instead of live_table
        conn = sqlite3.connect(live_db)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = [r[0] for r in cursor.fetchall()]
        assert "new_table" in tables
        conn.close()

        # Verify a safety backup was made
        backups = [f for f in os.listdir(tmpdir) if ".pre_restore_" in f]
        assert len(backups) == 1


def test_verify_supabase_export_wrapped_structure():
    """Verify that export JSON with metadata and nested tables dictionary is correctly verified."""
    with tempfile.TemporaryDirectory() as tmpdir:
        json_path = os.path.join(tmpdir, "export_wrapped.json")
        payload = {
            "metadata": {"exported_at": "2026-11-07T04:00:00Z", "exporter": "lunaris_dr"},
            "tables": {
                "members": [{"id": "uuid-1", "ign": "Valkyrie"}],
                "web_accounts": [{"id": "uuid-2", "username": "admin"}],
                "attendance": [{"id": "uuid-3", "status": "Attended"}],
            },
        }
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(payload, f)

        is_valid, counts = restore_engine.verify_supabase_export(json_path)
        assert is_valid is True
        assert counts["members"] == 1
        assert counts["web_accounts"] == 1
        assert counts["attendance"] == 1
        assert "metadata" not in counts


def test_restore_supabase_tables_dry_run():
    """Verify restore_supabase_tables dry run returns table row counts without mutating DB."""
    with tempfile.TemporaryDirectory() as tmpdir:
        json_path = os.path.join(tmpdir, "export.json")
        payload = {
            "tables": {
                "guilds": [{"id": "g-1", "name": "LUNARIS"}],
                "members": [{"id": "m-1", "ign": "Player1"}],
            }
        }
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(payload, f)

        res = restore_engine.restore_supabase_tables(json_path, dry_run=True)
        assert res["guilds"] == 1
        assert res["members"] == 1


def test_execute_restore_drill_signature_compatibility():
    """Verify execute_restore_drill accepts expected arguments including 'latest'."""
    import inspect
    sig = inspect.signature(restore_engine.execute_restore_drill)
    params = sig.parameters
    assert "backup_file_or_key" in params
    assert "verify_only" in params
    assert "apply_restore" in params
    assert "passphrase" in params
    assert "target_live_db" in params
    assert "latest" in params
    assert params["latest"].default is False


def test_execute_restore_drill_accepts_latest_kwarg():
    """Verify execute_restore_drill can be called with verify_only=True, latest=True."""
    with patch("scripts.restore_from_r2.backup_service.get_r2_client", return_value=None):
        # Should raise RuntimeError regarding missing R2 client, NOT TypeError about unexpected kwarg 'latest'
        with pytest.raises(RuntimeError, match="Cloudflare R2 client unconfigured"):
            restore_engine.execute_restore_drill(
                verify_only=True,
                latest=True,
                passphrase="test-passphrase",
            )

