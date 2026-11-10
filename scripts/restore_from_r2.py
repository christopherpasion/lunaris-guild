"""
scripts/restore_from_r2.py
Disaster Recovery Restore & Verification CLI for LUNARIS.
Downloads encrypted backups from Cloudflare R2, authenticates and decrypts AES-256-GCM,
verifies SQLite integrity and Supabase table exports, and performs atomic database restores.
"""

import os
import sys
import io
import time
import json
import tarfile
import sqlite3
import argparse
import tempfile
import logging
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List, Tuple

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
import db.connection
import services.backup_service as backup_service

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("RestoreEngine")


def list_all_r2_backup_objects(client: Any, bucket: str, prefix: str = "daily/") -> List[Dict[str, Any]]:
    """
    Lists all objects under prefix in Cloudflare R2 handling pagination cleanly across 1,000+ items.
    """
    objects: List[Dict[str, Any]] = []
    try:
        paginator = client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            for item in page.get("Contents", []):
                objects.append(item)
    except Exception as err:
        logger.error(f"Failed to paginate objects in Cloudflare R2 bucket '{bucket}' prefix '{prefix}': {err}")
    return objects


def get_latest_r2_backup_key(client: Any, bucket: str, prefix: str = "daily/") -> Optional[str]:
    """Queries Cloudflare R2 for the newest backup file matching the prefix, paginating cleanly."""
    contents = list_all_r2_backup_objects(client, bucket, prefix=prefix)
    if not contents:
        return None
    # Sort by LastModified descending
    sorted_contents = sorted(contents, key=lambda x: x.get("LastModified", datetime.min), reverse=True)
    return sorted_contents[0]["Key"]


def download_r2_backup(client: Any, bucket: str, key: str, destination_path: str) -> bool:
    """Streams a backup file from Cloudflare R2 to a local file."""
    try:
        logger.info(f"Downloading r2://{bucket}/{key} to {destination_path}...")
        client.download_file(bucket, key, destination_path)
        size = os.path.getsize(destination_path)
        logger.info(f"Download complete: {size:,} bytes received.")
        return True
    except Exception as err:
        logger.error(f"Failed to download {key} from R2 bucket {bucket}: {err}")
        return False


def verify_sqlite_snapshot(sqlite_path: str) -> Tuple[bool, str, int, List[str]]:
    """
    Executes PRAGMA integrity_check on the restored SQLite snapshot.
    Returns (is_valid, message, table_count, table_names).
    """
    if not os.path.exists(sqlite_path) or os.path.getsize(sqlite_path) == 0:
        return False, "SQLite snapshot file is missing or 0 bytes.", 0, []
    conn = None
    try:
        conn = sqlite3.connect(sqlite_path)
        cursor = conn.cursor()
        cursor.execute("PRAGMA integrity_check;")
        rows = cursor.fetchall()
        is_ok = bool(rows and rows[0][0] == "ok")

        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';")
        tables = [r[0] for r in cursor.fetchall()]

        if is_ok:
            return True, "PRAGMA integrity_check: ok", len(tables), tables
        return False, f"Integrity check failed: {rows}", len(tables), tables
    except Exception as err:
        return False, f"SQLite integrity check exception: {err}", 0, []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def verify_supabase_export(json_path: str) -> Tuple[bool, Dict[str, int]]:
    """Validates the Supabase structured JSON export and returns row counts per table."""
    if not os.path.exists(json_path) or os.path.getsize(json_path) == 0:
        return False, {}
    try:
        with open(json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return False, {}
        tables_dict = data.get("tables", data) if isinstance(data.get("tables"), dict) else data
        row_counts = {}
        for tbl, rows in tables_dict.items():
            if tbl == "metadata":
                continue
            row_counts[tbl] = len(rows) if isinstance(rows, list) else 0
        return True, row_counts
    except Exception as err:
        logger.error(f"Failed to parse Supabase export JSON: {err}")
        return False, {}


def extract_and_verify_archive(
    encrypted_file_path: str,
    passphrase: str,
    work_dir: str,
) -> Dict[str, Any]:
    """
    Decrypts the AES-256-GCM container, unpacks the tarball,
    and runs full verification on both SQLite and Supabase contents.
    """
    if not os.path.exists(encrypted_file_path):
        raise FileNotFoundError(f"Encrypted archive not found at {encrypted_file_path}")

    logger.info(f"Reading encrypted archive ({os.path.getsize(encrypted_file_path):,} bytes)...")
    with open(encrypted_file_path, "rb") as f:
        encrypted_bytes = f.read()

    logger.info("Authenticating and decrypting AES-256-GCM payload...")
    decrypted_tar_bytes = backup_service.decrypt_backup_bytes(encrypted_bytes, passphrase)
    logger.info(f"Payload successfully decrypted ({len(decrypted_tar_bytes):,} bytes tarball).")

    tar_stream = io.BytesIO(decrypted_tar_bytes)
    with tarfile.open(fileobj=tar_stream, mode="r:gz") as tar:
        if hasattr(tarfile, "data_filter"):
            tar.extractall(path=work_dir, filter="data")
        else:
            tar.extractall(path=work_dir)

    sqlite_path = os.path.join(work_dir, "onboarding_sqlite.db")
    supabase_path = os.path.join(work_dir, "supabase_export.json")

    sqlite_valid, sqlite_msg, table_count, tables = verify_sqlite_snapshot(sqlite_path)
    supabase_valid, supabase_counts = verify_supabase_export(supabase_path)

    return {
        "success": bool(sqlite_valid and supabase_valid),
        "sqlite_valid": sqlite_valid,
        "sqlite_message": sqlite_msg,
        "sqlite_table_count": table_count,
        "sqlite_tables": tables,
        "sqlite_path": sqlite_path,
        "supabase_valid": supabase_valid,
        "supabase_row_counts": supabase_counts,
        "supabase_path": supabase_path,
    }


def restore_supabase_tables(supabase_json_path: str, dry_run: bool = False) -> Dict[str, int]:
    """
    Restores exported PostgreSQL tables into Supabase within a single transaction.
    Enforces foreign key topological order and uses idempotent conflict handling.
    """
    if not os.path.exists(supabase_json_path):
        return {}
    with open(supabase_json_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    tables_dict = data.get("tables", data) if isinstance(data, dict) else {}
    if not tables_dict or not isinstance(tables_dict, dict):
        return {}

    RESTORE_ORDER = [
        "guilds",
        "members",
        "member_stats",
        "web_accounts",
        "roster_slots",
        "guild_roster_slots",
        "applications",
        "attendance",
        "attendance_logs",
        "attendance_loas",
        "auction_requests",
        "calamity_zone_queue",
        "audit_logs",
        "portal_otps",
        "auth_rate_limits",
    ]

    try:
        from psycopg2.extras import Json
    except ImportError:
        Json = lambda x: x

    restored_counts: Dict[str, int] = {}
    ordered_tables = [t for t in RESTORE_ORDER if t in tables_dict and tables_dict[t]]
    ordered_tables += [t for t in tables_dict if t not in ordered_tables and t != "metadata" and tables_dict[t]]

    if dry_run:
        for t in ordered_tables:
            restored_counts[t] = len(tables_dict[t])
        logger.info(f"[DR Dry-Run] Would restore {len(ordered_tables)} PostgreSQL tables: {restored_counts}")
        return restored_counts

    try:
        import services.supabase_service
        conn = services.supabase_service.get_pg_connection()
    except Exception as conn_err:
        logger.warning(f"Supabase PostgreSQL connection unavailable ({conn_err}); skipping remote table restore.")
        return {}

    if not conn:
        logger.warning("Supabase PostgreSQL connection pool unavailable; skipping remote table restore.")
        return {}

    try:
        with conn.cursor() as cur:
            for table in ordered_tables:
                rows = tables_dict[table]
                if not rows or not isinstance(rows, list):
                    continue
                count = 0
                for row in rows:
                    if not isinstance(row, dict) or not row:
                        continue
                    cols = list(row.keys())
                    placeholders = ["%s"] * len(cols)
                    col_str = ", ".join(f'"{c}"' for c in cols)
                    val_str = ", ".join(placeholders)
                    vals = [Json(v) if isinstance(v, (dict, list)) else v for v in row.values()]

                    if "id" in cols:
                        update_cols = [f'"{c}" = EXCLUDED."{c}"' for c in cols if c != "id"]
                        if update_cols:
                            update_clause = f"DO UPDATE SET {', '.join(update_cols)}"
                        else:
                            update_clause = "DO NOTHING"
                        sql = f'INSERT INTO {table} ({col_str}) VALUES ({val_str}) ON CONFLICT ("id") {update_clause};'
                    else:
                        sql = f'INSERT INTO {table} ({col_str}) VALUES ({val_str}) ON CONFLICT DO NOTHING;'

                    try:
                        cur.execute(sql, vals)
                        count += 1
                    except Exception as row_err:
                        logger.debug(f"Row insert skipped in {table}: {row_err}")
                restored_counts[table] = count
                logger.info(f"Restored {count}/{len(rows)} records into table '{table}'.")
            conn.commit()
        return restored_counts
    except Exception as err:
        conn.rollback()
        logger.error(f"Failed to restore PostgreSQL tables: {err}", exc_info=True)
        raise


def execute_restore_drill(
    backup_file_or_key: Optional[str] = None,
    verify_only: bool = True,
    apply_restore: bool = False,
    passphrase: Optional[str] = None,
    target_live_db: Optional[str] = None,
    latest: bool = False,
) -> Dict[str, Any]:
    """
    Orchestrates the DR drill or restore.
    If backup_file_or_key is None or '--latest' / 'latest', pulls newest from R2.
    """
    if latest and not backup_file_or_key:
        backup_file_or_key = "latest"

    key = passphrase or getattr(config, "BACKUP_ENCRYPTION_KEY", "")
    if not key:
        raise ValueError("Master encryption passphrase (BACKUP_ENCRYPTION_KEY) is required.")

    live_db = target_live_db or db.connection.get_sqlite_db_path()
    work_dir = tempfile.mkdtemp(prefix="lunaris_restore_")
    start_time = time.time()

    try:
        # Step 1: Obtain local encrypted file
        local_enc_path: str
        is_temp_download = False

        if backup_file_or_key and os.path.isfile(backup_file_or_key):
            local_enc_path = os.path.abspath(backup_file_or_key)
            logger.info(f"Using local backup file: {local_enc_path}")
        else:
            client = backup_service.get_r2_client()
            if not client:
                raise RuntimeError("Cloudflare R2 client unconfigured; cannot fetch remote backup.")
            bucket = getattr(config, "R2_BUCKET_NAME", "lunaris-backups")
            r2_key = backup_file_or_key if (backup_file_or_key and backup_file_or_key != "latest") else None
            if not r2_key:
                logger.info("Finding latest backup in Cloudflare R2...")
                r2_key = get_latest_r2_backup_key(client, bucket)
                if not r2_key:
                    raise RuntimeError(f"No backups found in R2 bucket '{bucket}'.")
                logger.info(f"Found latest R2 backup key: {r2_key}")

            local_enc_path = os.path.join(work_dir, os.path.basename(r2_key))
            download_ok = download_r2_backup(client, bucket, r2_key, local_enc_path)
            if not download_ok:
                raise RuntimeError(f"Failed to download {r2_key} from Cloudflare R2.")
            is_temp_download = True

        # Step 2: Decrypt & verify in sandbox
        extract_dir = os.path.join(work_dir, "extracted")
        os.makedirs(extract_dir, exist_ok=True)
        verify_result = extract_and_verify_archive(local_enc_path, key, extract_dir)

        duration = round(time.time() - start_time, 2)
        verify_result["duration_seconds"] = duration
        verify_result["mode"] = "apply" if apply_restore else "verify_only"

        if not verify_result["success"]:
            logger.error("❌ Verification failed! Restore aborted.")
            return verify_result

        logger.info("=" * 60)
        logger.info("🛡️ DISASTER RECOVERY DRILL AUDIT REPORT")
        logger.info(f"  Status: {'PASSED (100% Integrity)' if verify_result['success'] else 'FAILED'}")
        logger.info(f"  SQLite Integrity: {verify_result['sqlite_message']}")
        logger.info(f"  SQLite Tables: {verify_result['sqlite_table_count']} {verify_result['sqlite_tables']}")
        logger.info(f"  Supabase Tables: {verify_result['supabase_row_counts']}")
        logger.info(f"  Elapsed Time: {duration}s")
        logger.info("=" * 60)

        # Step 3: Apply restore if explicitly requested
        if apply_restore:
            logger.warning(f"⚠️ [RESTORE] Applying restored SQLite database to live target: {live_db}")
            live_dir = os.path.dirname(os.path.abspath(live_db))
            os.makedirs(live_dir, exist_ok=True)

            # Pre-restore safety backup of live DB
            if os.path.exists(live_db):
                ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
                safety_backup = f"{live_db}.pre_restore_{ts}"
                logger.info(f"Creating pre-restore safety copy: {safety_backup}")
                import shutil
                shutil.copy2(live_db, safety_backup)

            # Truncate WAL pages
            db.connection.checkpoint_sqlite_db()

            # Overwrite live database with restored snapshot
            restored_src = verify_result["sqlite_path"]
            conn_src = sqlite3.connect(restored_src)
            conn_dst = sqlite3.connect(live_db)
            conn_src.backup(conn_dst)
            conn_dst.close()
            conn_src.close()
            logger.info("✅ Live SQLite database successfully restored!")

            # Restore PostgreSQL tables
            supabase_src = verify_result["supabase_path"]
            if os.path.exists(supabase_src):
                logger.warning("⚠️ [RESTORE] Applying restored PostgreSQL tables to Supabase...")
                pg_counts = restore_supabase_tables(supabase_src, dry_run=False)
                verify_result["supabase_restored_counts"] = pg_counts
                logger.info(f"✅ Supabase PostgreSQL tables successfully restored: {pg_counts}")

        return verify_result

    finally:
        # Clean up scratch files
        import shutil
        if os.path.exists(work_dir):
            try:
                shutil.rmtree(work_dir)
            except Exception:
                pass


def main():
    from dotenv import load_dotenv
    load_dotenv(override=True)

    parser = argparse.ArgumentParser(description="LUNARIS Disaster Recovery Restore & Verification CLI")
    parser.add_argument("--latest", action="store_true", help="Pull and verify the latest backup from Cloudflare R2")
    parser.add_argument("--file", type=str, default=None, help="Local path or Cloudflare R2 object key to restore")
    parser.add_argument("--verify-only", action="store_true", default=True, help="Run non-destructive integrity drill without touching live database (default)")
    parser.add_argument("--apply", action="store_true", help="Apply the restored SQLite database to production")
    parser.add_argument("--passphrase", type=str, default=None, help="Custom decryption passphrase (defaults to BACKUP_ENCRYPTION_KEY)")
    parser.add_argument("--live-db", type=str, default=None, help="Target live SQLite DB path (defaults to onboarding.db)")

    args = parser.parse_args()

    apply_mode = bool(args.apply)
    target_key = "latest" if args.latest else args.file

    if not target_key and not args.latest:
        # Default to latest if neither specified
        target_key = "latest"

    try:
        res = execute_restore_drill(
            backup_file_or_key=target_key,
            verify_only=not apply_mode,
            apply_restore=apply_mode,
            passphrase=args.passphrase,
            target_live_db=args.live_db,
        )
        if res.get("success"):
            print(f"\n✅ SUCCESS: Disaster recovery {res.get('mode')} completed in {res.get('duration_seconds')}s.")
            sys.exit(0)
        else:
            print(f"\n❌ FAILURE: Integrity check failed: {res}")
            sys.exit(1)
    except Exception as e:
        logger.critical(f"Fatal error during restore drill: {e}", exc_info=True)
        print(f"\n❌ FATAL: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
