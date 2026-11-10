import ast
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import backup_database as backup_mod
from scripts import deploy_to_oracle as deploy_mod
from scripts.backup_database import backup_sqlite, verify_sqlite_backup_integrity
from scripts.deploy_to_oracle import (
     OPTIONAL_CACHE_PATHS,
    PATHS_TO_SYNC,
    DeploymentManifestError,
    build_extract_command,
    build_pre_deploy_backup_command,
    deploy,
    validate_deployment_manifest,
)
from services import backup as service_backup_mod
from services import readiness_engine

REPO_ROOT = Path(__file__).resolve().parents[1]


def _extract_bot_initial_extensions() -> list[str]:
    bot_source = (REPO_ROOT / "bot.py").read_text(encoding="utf-8")
    tree = ast.parse(bot_source, filename="bot.py")
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in (
                    "EXTENSIONS",
                    "INITIAL_EXTENSIONS",
                    "initial_extensions",
                ):
                    return list(ast.literal_eval(node.value))
    raise AssertionError("initial_extensions not found in bot.py")


def test_deployment_manifest_includes_all_active_cogs_services_db_and_scripts():
    sync_set = set(PATHS_TO_SYNC)

    # 1. Every extension in bot.py INITIAL_EXTENSIONS must map to a file in PATHS_TO_SYNC
    extensions = _extract_bot_initial_extensions()
    assert len(extensions) > 0
    for ext in extensions:
        rel_file = f"{ext.replace('.', '/')}.py"
        assert rel_file in sync_set, f"Missing bot extension in PATHS_TO_SYNC: {rel_file}"

    # 2. Every active .py file in cogs/, services/, and db/ must be in PATHS_TO_SYNC
    for package_dir in ("cogs", "services", "db"):
        folder = REPO_ROOT / package_dir
        for py_file in sorted(folder.rglob("*.py")):
            if "__pycache__" in py_file.parts:
                continue
            rel_posix = py_file.relative_to(REPO_ROOT).as_posix()
            assert rel_posix in sync_set, f"Active module missing from PATHS_TO_SYNC: {rel_posix}"

    # 3. Explicitly verify the 8 previously omitted Step 3B modules
    expected_step_3b_additions = (
        "services/__init__.py",
        "services/backup.py",
        "services/image_utils.py",
        "services/storage.py",
        "services/sheets_engine/__init__.py",
        "services/sheets_engine/client.py",
        "services/sheets_engine/formatting.py",
        "scripts/backup_database.py",
    )
    for item in expected_step_3b_additions:
        assert item in sync_set
        assert (REPO_ROOT / item).is_file()

    # 4. Full manifest validation against real repository root must succeed
    verified = validate_deployment_manifest(str(REPO_ROOT), PATHS_TO_SYNC)
    assert len(verified) >= len(PATHS_TO_SYNC) - len(OPTIONAL_CACHE_PATHS)


def test_readiness_cache_path_consistency_and_non_overwriting_remote_extract():
    expected_rel = Path(readiness_engine.CACHE_FILE).resolve().relative_to(REPO_ROOT).as_posix()
    assert expected_rel == "data/readiness_cache.json"
    assert "data/readiness_cache.json" in PATHS_TO_SYNC
    assert "data/readiness_cache.json" in OPTIONAL_CACHE_PATHS
    assert "data/guild_readiness_cache.json" not in PATHS_TO_SYNC

    extract_cmd = build_extract_command("/tmp/ahc_deploy_test.tar.gz", "/home/ubuntu/ahc-bot")
    assert "if [ -f /home/ubuntu/ahc-bot/data/readiness_cache.json ]; then" in extract_cmd
    assert "--exclude=data/readiness_cache.json" in extract_cmd


def test_validate_deployment_manifest_rejects_missing_or_invalid_paths(tmp_path: Path):
    (tmp_path / "config.py").write_text("X = 1\n", encoding="utf-8")

    # Missing optional cache file is allowed
    resolved = validate_deployment_manifest(
        str(tmp_path),
        ["config.py", "data/readiness_cache.json"],
        optional_paths=("data/readiness_cache.json",),
    )
    assert [r[0] for r in resolved] == ["config.py"]

    # Missing required code file raises DeploymentManifestError
    with pytest.raises(DeploymentManifestError, match="Missing required deployment files"):
        validate_deployment_manifest(str(tmp_path), ["config.py", "services/missing_mod.py"])

    # Invalid/unsafe paths raise DeploymentManifestError
    for bad_path in (
        "",
        "/etc/passwd",
        "../secret.py",
        "services\\ai_vision.py",
        "scratch/old_script.py",
        "archive/legacy.py",
    ):
        with pytest.raises(DeploymentManifestError):
            validate_deployment_manifest(str(tmp_path), [bad_path])


def test_sqlite_online_backup_and_concurrent_wal_writes(tmp_path: Path):
    src_db = tmp_path / "onboarding.db"
    backup_dir = tmp_path / "backups"

    conn = sqlite3.connect(str(src_db))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("CREATE TABLE members (id INTEGER PRIMARY KEY AUTOINCREMENT, ign TEXT NOT NULL);")
    for idx in range(50):
        conn.execute("INSERT INTO members (ign) VALUES (?);", (f"member_{idx}",))
    conn.commit()
    conn.close()

    stop_event = threading.Event()
    writer_errors: list[Exception] = []

    def concurrent_writer():
        wconn = sqlite3.connect(str(src_db), timeout=30.0)
        try:
            counter = 50
            while not stop_event.is_set():
                wconn.execute("INSERT INTO members (ign) VALUES (?);", (f"live_{counter}",))
                wconn.commit()
                counter += 1
                time.sleep(0.005)
        except Exception as exc:  # pragma: no cover
            writer_errors.append(exc)
        finally:
            wconn.close()

    writer = threading.Thread(target=concurrent_writer, daemon=True)
    writer.start()
    try:
        assert backup_sqlite(str(src_db), str(backup_dir), retention_days=14) is True
    finally:
        stop_event.set()
        writer.join(timeout=5.0)

    assert writer_errors == []
    backups = sorted(backup_dir.glob("onboarding_backup_*.db"))
    assert len(backups) == 1

    ok, reason = verify_sqlite_backup_integrity(str(backups[0]))
    assert ok is True, reason

    bconn = sqlite3.connect(str(backups[0]))
    try:
        count = bconn.execute("SELECT count(*) FROM members;").fetchone()[0]
        assert count >= 50
    finally:
        bconn.close()

    # Verify services/backup.py perform_sqlite_backup() as well
    svc_backup_dir = tmp_path / "svc_backups"
    created_path = service_backup_mod.perform_sqlite_backup(
        source_db=str(src_db),
        backup_dir=str(svc_backup_dir),
    )
    assert created_path and os.path.isfile(created_path)
    ok_svc, reason_svc = verify_sqlite_backup_integrity(created_path)
    assert ok_svc is True, reason_svc


def test_backup_failure_preserves_existing_backups_and_cleans_temp_files(tmp_path: Path):
    src_db = tmp_path / "onboarding.db"
    backup_dir = tmp_path / "backups"

    conn = sqlite3.connect(str(src_db))
    conn.execute("CREATE TABLE t (x INTEGER);")
    conn.execute("INSERT INTO t VALUES (42);")
    conn.commit()
    conn.close()

    # 1. Create an initial valid backup
    assert backup_sqlite(
        str(src_db), str(backup_dir), dest_filename="onboarding_backup_fixed.db"
    ) is True
    existing_backup = backup_dir / "onboarding_backup_fixed.db"
    original_bytes = existing_backup.read_bytes()

    # 2. Second backup with identical dest_filename must NOT overwrite the first backup
    assert backup_sqlite(
        str(src_db), str(backup_dir), dest_filename="onboarding_backup_fixed.db"
    ) is True
    collision_backup = backup_dir / "onboarding_backup_fixed_1.db"
    assert existing_backup.read_bytes() == original_bytes
    assert collision_backup.is_file()

    # 3. Simulated failure during integrity check must clean up temp file and preserve valid backups
    with patch.object(
        backup_mod, "verify_sqlite_backup_integrity", return_value=(False, "simulated corruption")
    ):
        assert (
            backup_sqlite(
                str(src_db), str(backup_dir), dest_filename="onboarding_backup_fixed.db"
            )
            is False
        )

    assert existing_backup.read_bytes() == original_bytes
    temp_leftovers = list(backup_dir.glob(".*tmp*"))
    assert temp_leftovers == []

    # 4. Missing or 0-byte source DB must fail cleanly
    empty_db = tmp_path / "empty.db"
    empty_db.write_bytes(b"")
    assert backup_sqlite(str(empty_db), str(backup_dir)) is False
    assert backup_sqlite(str(tmp_path / "missing.db"), str(backup_dir)) is False


def test_retention_pruning_cleans_both_standard_and_pre_deploy_expired_backups(tmp_path: Path):
    src_db = tmp_path / "onboarding.db"
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(src_db))
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY);")
    conn.commit()
    conn.close()

    old_std = backup_dir / "onboarding_backup_20250101_000000.db"
    old_pre = backup_dir / "onboarding.db.pre_deploy_20250101_000000"
    recent_pre = backup_dir / "onboarding.db.pre_deploy_recent"
    for f in (old_std, old_pre, recent_pre):
        f.write_bytes(src_db.read_bytes())

    old_epoch = time.time() - (30 * 86400)
    os.utime(old_std, (old_epoch, old_epoch))
    os.utime(old_pre, (old_epoch, old_epoch))

    assert backup_sqlite(str(src_db), str(backup_dir), retention_days=14) is True
    assert not old_std.exists()
    assert not old_pre.exists()
    assert recent_pre.exists()


def test_pre_deploy_backup_command_uses_sqlite_online_backup_not_raw_cp(tmp_path: Path):
    remote_dir = tmp_path / "remote_vm"
    remote_dir.mkdir(parents=True, exist_ok=True)
    src_db = remote_dir / "onboarding.db"

    conn = sqlite3.connect(str(src_db))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("CREATE TABLE audit_check (msg TEXT);")
    conn.execute("INSERT INTO audit_check VALUES ('pre_deploy_safe');")
    conn.commit()
    conn.close()

    cmd_str = build_pre_deploy_backup_command(remote_dir.as_posix(), "20261029_040000")
    assert "cp " not in cmd_str
    assert "rm -f" not in cmd_str
    assert "sconn.backup(dconn" in cmd_str
    assert "PRAGMA integrity_check" in cmd_str

    # Extract and execute the embedded python -c script locally against tmp_path
    marker = '"$PY_BIN" -c "'
    start = cmd_str.index(marker) + len(marker)
    end = cmd_str.index('" && ls -lh', start)
    py_code = cmd_str[start:end]

    res = subprocess.run([sys.executable, "-c", py_code], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr

    created_backup = remote_dir / "backups" / "onboarding.db.pre_deploy_20261029_040000"
    assert created_backup.is_file()
    ok, reason = verify_sqlite_backup_integrity(str(created_backup))
    assert ok is True, reason
