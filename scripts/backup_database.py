import glob
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


def verify_sqlite_backup_integrity(db_path: str) -> Tuple[bool, str]:
    """Verify that a SQLite backup file is non-empty and passes PRAGMA integrity_check."""
    if not os.path.isfile(db_path):
        return False, f"Backup file does not exist: {db_path}"
    try:
        if os.path.getsize(db_path) <= 0:
            return False, f"Backup file is empty (0 bytes): {db_path}"
    except OSError as exc:
        return False, f"Could not stat backup file {db_path}: {exc}"

    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(db_path, timeout=30.0)
        cur = conn.cursor()
        rows = cur.execute("PRAGMA integrity_check;").fetchall()
        if not rows or any(r[0] != "ok" for r in rows):
            details = "; ".join(str(r[0]) for r in rows) if rows else "no output"
            return False, f"PRAGMA integrity_check failed: {details}"
        cur.execute("SELECT count(*) FROM sqlite_master;").fetchone()
        return True, "ok"
    except Exception as exc:
        return False, f"SQLite verification error: {exc}"
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _next_available_dest_path(backup_dir: str, filename: str) -> str:
    """Return a non-existing path in backup_dir so valid backups are never overwritten."""
    candidate = os.path.join(backup_dir, filename)
    if not os.path.exists(candidate):
        return candidate

    stem, ext = os.path.splitext(filename)
    counter = 1
    while True:
        alt = os.path.join(backup_dir, f"{stem}_{counter}{ext}")
        if not os.path.exists(alt):
            return alt
        counter += 1


def _cleanup_temp_sqlite_files(tmp_path: str) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = f"{tmp_path}{suffix}"
        if os.path.exists(candidate):
            try:
                os.remove(candidate)
            except OSError:
                pass


def backup_sqlite(
    source_path: str,
    backup_dir: str,
    retention_days: int = 14,
    dest_filename: Optional[str] = None,
) -> bool:
    """
    Create a verified, consistent online SQLite backup using sqlite3.Connection.backup().
    Writes to a temporary file in backup_dir, runs PRAGMA integrity_check, and atomically
    promotes the backup only after verification succeeds.
    """
    if not source_path or not os.path.isfile(source_path):
        print(f"❌ Source database {source_path} not found!")
        return False

    try:
        if os.path.getsize(source_path) <= 0:
            print(f"❌ Source database {source_path} is empty (0 bytes)!")
            return False
    except OSError as exc:
        print(f"❌ Unable to inspect source database {source_path}: {exc}")
        return False

    try:
        os.makedirs(backup_dir, exist_ok=True)
    except OSError as exc:
        print(f"❌ Could not create backup directory {backup_dir}: {exc}")
        return False

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    target_name = dest_filename if dest_filename else f"onboarding_backup_{timestamp}.db"
    dest_path = _next_available_dest_path(backup_dir, target_name)

    fd, tmp_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(dest_path)}.tmp_",
        suffix=".db",
        dir=backup_dir,
    )
    os.close(fd)

    print(f"Starting online backup: {source_path} -> {dest_path}")
    source_conn: Optional[sqlite3.Connection] = None
    dest_conn: Optional[sqlite3.Connection] = None

    try:
        source_conn = sqlite3.connect(source_path, timeout=30.0)
        dest_conn = sqlite3.connect(tmp_path, timeout=30.0)
        with dest_conn:
            # Non-blocking online backup API — safe during active WAL writes
            source_conn.backup(dest_conn, pages=100, sleep=0.05)

        dest_conn.close()
        dest_conn = None
        source_conn.close()
        source_conn = None

        ok, reason = verify_sqlite_backup_integrity(tmp_path)
        if not ok:
            raise RuntimeError(f"Post-backup integrity verification failed ({reason})")

        if os.path.exists(dest_path):
            dest_path = _next_available_dest_path(backup_dir, os.path.basename(dest_path))

        os.replace(tmp_path, dest_path)
        try:
            os.chmod(dest_path, 0o600)
        except OSError:
            pass
        print(f"✅ Backup completed and verified successfully: {dest_path}")
    except Exception as exc:
        print(f"❌ Backup failed: {exc}")
        _cleanup_temp_sqlite_files(tmp_path)
        return False
    finally:
        if dest_conn is not None:
            try:
                dest_conn.close()
            except Exception:
                pass
        if source_conn is not None:
            try:
                source_conn.close()
            except Exception:
                pass

    # Retention pruning: remove expired backups only after a new backup is safely finalized
    if retention_days is not None and retention_days >= 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
        patterns = (
            os.path.join(backup_dir, "onboarding_backup_*.db"),
            os.path.join(backup_dir, "onboarding.db.pre_deploy_*"),
        )
        for pattern in patterns:
            for fpath in glob.glob(pattern):
                if os.path.abspath(fpath) == os.path.abspath(dest_path):
                    continue
                try:
                    mtime = datetime.fromtimestamp(os.path.getmtime(fpath), tz=timezone.utc)
                    if mtime < cutoff:
                        os.remove(fpath)
                        print(f"🗑️ Pruned expired backup: {fpath}")
                except Exception as exc:
                    print(f"Warning: could not prune {fpath}: {exc}")

    return True


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1]:
        src = sys.argv[1]
    else:
        from services.backup import resolve_active_sqlite_db_path
        src = os.getenv("SQLITE_DB_PATH") or resolve_active_sqlite_db_path()
    b_dir = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.abspath(src)), "backups")
    custom_name = sys.argv[3] if len(sys.argv) > 3 else None
    success = backup_sqlite(src, b_dir, dest_filename=custom_name)
    sys.exit(0 if success else 1)
