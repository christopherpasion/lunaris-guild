import os
import io
import time
import tarfile
import sqlite3
import tempfile
import pytest
from unittest.mock import MagicMock, patch

import services.backup_service as backup_service


def test_derive_key_and_encrypt_decrypt_roundtrip():
    """Verify AES-256-GCM encryption and decryption roundtrip preserves exact bytes."""
    payload = b"Top secret guild data: 12345 \x00\xff\xfe LUNARIS ROSTER"
    passphrase = "SuperSecurePassword987!"

    encrypted = backup_service.encrypt_backup_bytes(payload, passphrase)
    assert encrypted.startswith(backup_service.BACKUP_MAGIC_HEADER)
    assert len(encrypted) > len(payload) + 28  # header + salt + nonce + tag

    decrypted = backup_service.decrypt_backup_bytes(encrypted, passphrase)
    assert decrypted == payload


def test_decrypt_fails_with_wrong_passphrase():
    """Verify decryption fails when supplied with an incorrect passphrase."""
    payload = b"Sensitive guild account credentials"
    passphrase = "CorrectPassword123"
    wrong_passphrase = "WrongPassword456"

    encrypted = backup_service.encrypt_backup_bytes(payload, passphrase)

    with pytest.raises(ValueError, match="Decryption failed"):
        backup_service.decrypt_backup_bytes(encrypted, wrong_passphrase)


def test_decrypt_fails_with_tampered_ciphertext():
    """Verify AEAD integrity tag detects bit flipping and tampering."""
    payload = b"Tamper test payload"
    passphrase = "Password123"

    encrypted = bytearray(backup_service.encrypt_backup_bytes(payload, passphrase))
    # Flip a byte in the ciphertext body
    encrypted[-5] ^= 0xFF

    with pytest.raises(ValueError, match="Decryption failed"):
        backup_service.decrypt_backup_bytes(bytes(encrypted), passphrase)


def test_decrypt_fails_with_invalid_magic_header():
    """Verify decryption rejects files without the LBC1 magic header."""
    fake_data = b"RAND" + os.urandom(64)
    with pytest.raises(ValueError, match="Invalid backup container magic"):
        backup_service.decrypt_backup_bytes(fake_data, "Password123")


def test_snapshot_sqlite_database_creates_valid_file(tmp_path):
    """Verify online SQLite snapshot produces an intact, queryable database."""
    snap_file = tmp_path / "test_snapshot.db"
    ok = backup_service.snapshot_sqlite_database(str(snap_file))
    assert ok is True
    assert snap_file.exists()

    # Query snapshot to confirm SQLite integrity
    conn = sqlite3.connect(str(snap_file))
    cur = conn.cursor()
    cur.execute("PRAGMA integrity_check;")
    row = cur.fetchone()
    conn.close()
    assert row[0] == "ok"


def test_prune_local_backups_cleans_old_files(tmp_path):
    """Verify prune_local_backups removes archives older than retention threshold."""
    old_file = tmp_path / "lunaris_backup_20200101_000000.enc"
    old_file.write_bytes(b"dummy old backup")
    # Set mtime to 10 days ago
    past_time = time.time() - (10 * 86400)
    os.utime(str(old_file), (past_time, past_time))

    fresh_file = tmp_path / "lunaris_backup_20261107_120000.enc"
    fresh_file.write_bytes(b"dummy fresh backup")

    unrelated_file = tmp_path / "other_file.txt"
    unrelated_file.write_bytes(b"do not delete")
    os.utime(str(unrelated_file), (past_time, past_time))

    pruned = backup_service.prune_local_backups(str(tmp_path), keep_days=3)
    assert pruned == 1
    assert not old_file.exists()
    assert fresh_file.exists()
    assert unrelated_file.exists()


def test_execute_full_backup_dry_run():
    """Verify dry-run returns execution metrics without creating permanent archives."""
    res = backup_service.execute_full_backup(dry_run=True)
    assert res["success"] is True
    assert res["dry_run"] is True
    assert "sqlite_size_bytes" in res
    assert "supabase_tables_exported" in res
    assert "duration_seconds" in res


def test_execute_full_backup_real_pipeline(tmp_path):
    """Verify the full backup pipeline snapshots, encrypts, and can be decrypted back to valid tarball."""
    custom_pass = "TestPipelineSecretPassphrase999!"
    res = backup_service.execute_full_backup(
        dry_run=False,
        custom_passphrase=custom_pass,
        custom_backup_dir=str(tmp_path),
    )

    assert res["success"] is True
    assert res["dry_run"] is False
    assert res["archive_size_bytes"] > 0
    assert os.path.exists(res["archive_path"])

    # Read and decrypt the generated archive
    with open(res["archive_path"], "rb") as f:
        enc_bytes = f.read()

    decrypted_tar_bytes = backup_service.decrypt_backup_bytes(enc_bytes, custom_pass)

    # Validate tarball contents
    with tarfile.open(fileobj=io.BytesIO(decrypted_tar_bytes), mode="r:gz") as tar:
        names = tar.getnames()
        assert "onboarding_sqlite.db" in names
