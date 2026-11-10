import logging
import os
import sqlite3
import tempfile
from datetime import datetime
from typing import Optional

logger = logging.getLogger("DatabaseBackup")

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKUP_DIR = os.path.join(PROJECT_ROOT, "backups")


def _cleanup_temp_files(tmp_path: str) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        path = f"{tmp_path}{suffix}"
        if os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


def resolve_active_sqlite_db_path(source_db: Optional[str] = None) -> str:
    """
    Resolves the active SQLite database path via the authoritative db.connection resolver (B06-F01).
    """
    if source_db is not None:
        return str(source_db).strip()
    try:
        from db.connection import get_sqlite_db_path
        resolved = get_sqlite_db_path()
        if resolved:
            return resolved
    except Exception:
        pass
    try:
        import database
        if hasattr(database, "get_sqlite_db_path"):
            resolved = database.get_sqlite_db_path()
            if resolved:
                return resolved
        if getattr(database, "DB_PATH", None):
            return str(database.DB_PATH)
    except Exception:
        pass
    if os.environ.get("DB_PATH"):
        return os.environ["DB_PATH"]
    return os.path.join(PROJECT_ROOT, "onboarding.db")


def perform_sqlite_backup(
    source_db: Optional[str] = None,
    backup_dir: Optional[str] = None,
) -> str:
    """
    Perform a safe online SQLite database backup using sqlite3.Connection.backup(),
    staged via a temporary file, verified with PRAGMA integrity_check, and atomically
    promoted via os.replace. Gracefully skips on read-only serverless environments.
    """
    resolved_source = resolve_active_sqlite_db_path(source_db)
    resolved_backup_dir = backup_dir or BACKUP_DIR

    if not resolved_source or not os.path.isfile(resolved_source) or not os.access(resolved_source, os.R_OK):
        logger.warning(f"Database backup skipped: source DB '{resolved_source}' does not exist or is not readable.")
        return ""
    try:
        if os.path.getsize(resolved_source) <= 0:
            logger.warning(f"Database backup skipped: source DB {resolved_source} is 0 bytes.")
            return ""
    except OSError:
        return ""

    tmp_path = ""
    try:
        os.makedirs(resolved_backup_dir, exist_ok=True)
        if os.path.exists(resolved_source) and os.path.exists(resolved_backup_dir):
            try:
                if os.path.samefile(resolved_source, resolved_backup_dir):
                    logger.warning("Database backup failed: backup_dir cannot be the source DB file.")
                    return ""
            except OSError:
                pass
        date_str = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        base_name = f"onboarding_backup_{date_str}.db"
        target_backup_path = os.path.join(resolved_backup_dir, base_name)
        counter = 1
        while os.path.exists(target_backup_path) or os.path.abspath(target_backup_path) == os.path.abspath(resolved_source):
            target_backup_path = os.path.join(
                resolved_backup_dir, f"onboarding_backup_{date_str}_{counter}.db"
            )
            counter += 1

        fd, tmp_path = tempfile.mkstemp(
            prefix=f".{os.path.basename(target_backup_path)}.tmp_",
            suffix=".db",
            dir=resolved_backup_dir,
        )
        os.close(fd)

        source_conn: Optional[sqlite3.Connection] = None
        backup_conn: Optional[sqlite3.Connection] = None
        try:
            source_conn = sqlite3.connect(resolved_source, timeout=30.0)
            source_conn.execute("SELECT count(*) FROM sqlite_master;").fetchone()
            backup_conn = sqlite3.connect(tmp_path, timeout=30.0)
            with backup_conn:
                source_conn.backup(backup_conn, pages=100, sleep=0.05)

            rows = backup_conn.execute("PRAGMA integrity_check;").fetchall()
            if not rows or any(r[0] != "ok" for r in rows):
                raise RuntimeError(f"Backup integrity_check failed: {rows}")
            backup_conn.execute("SELECT count(*) FROM sqlite_master;").fetchone()
        finally:
            if backup_conn is not None:
                try:
                    backup_conn.close()
                except Exception:
                    pass
            if source_conn is not None:
                try:
                    source_conn.close()
                except Exception:
                    pass

        if os.path.getsize(tmp_path) <= 0:
            raise RuntimeError("Backup produced a 0-byte file")

        os.replace(tmp_path, target_backup_path)
        logger.info(f"💾 Successfully created SQLite backup: {target_backup_path}")

        # Housekeeping: keep only the last 30 verified backup files
        backups = sorted(
            os.path.join(resolved_backup_dir, f)
            for f in os.listdir(resolved_backup_dir)
            if f.startswith("onboarding_backup_") and f.endswith(".db")
        )
        if len(backups) > 30:
            for old_backup in backups[:-30]:
                if os.path.abspath(old_backup) == os.path.abspath(target_backup_path):
                    continue
                try:
                    os.remove(old_backup)
                except Exception:
                    pass

        return target_backup_path
    except Exception as exc:
        if tmp_path:
            _cleanup_temp_files(tmp_path)
        logger.warning(f"Database backup skipped or failed: {exc}")
        return ""
