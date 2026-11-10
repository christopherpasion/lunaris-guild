"""
services/backup_service.py
Enterprise-grade disaster recovery backup service for LUNARIS.
Captures non-blocking SQLite point-in-time snapshots and Supabase PostgreSQL data,
compresses, encrypts with AES-256-GCM, and streams off-site to Cloudflare R2 ($0 egress).
"""

import os
import sys
import time
import json
import tarfile
import sqlite3
import logging
import secrets
import hashlib
import tempfile
import glob
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List, Tuple

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError, BotoCoreError

import config
import db.connection

logger = logging.getLogger("BackupService")

BACKUP_MAGIC_HEADER = b"LBC1"  # Lunaris Backup Container v1


def derive_key(passphrase: str, salt: bytes) -> bytes:
    """Derives a 256-bit symmetric encryption key using PBKDF2-HMAC-SHA256 with 100,000 iterations."""
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=100_000,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt_backup_bytes(data: bytes, passphrase: str) -> bytes:
    """
    Encrypts backup payload with AES-256-GCM authenticated encryption.
    Format: LBC1 (4 bytes) + salt (16 bytes) + nonce (12 bytes) + ciphertext (includes 16-byte GCM tag).
    """
    if not passphrase:
        raise ValueError("Encryption passphrase must be non-empty.")
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    key = derive_key(passphrase, salt)
    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(nonce, data, None)
    return BACKUP_MAGIC_HEADER + salt + nonce + ciphertext


def decrypt_backup_bytes(encrypted_data: bytes, passphrase: str) -> bytes:
    """
    Decrypts an AES-256-GCM encrypted backup payload.
    Validates magic header and verifies AEAD authentication tag.
    Raises ValueError if passphrase is wrong or payload is corrupted.
    """
    if not passphrase:
        raise ValueError("Decryption passphrase must be non-empty.")
    if len(encrypted_data) < 48:
        raise ValueError("Encrypted payload too short to be a valid Lunaris backup container.")
    magic = encrypted_data[:4]
    if magic != BACKUP_MAGIC_HEADER:
        raise ValueError(f"Invalid backup container magic: expected {BACKUP_MAGIC_HEADER!r}, got {magic!r}")

    salt = encrypted_data[4:20]
    nonce = encrypted_data[20:32]
    ciphertext = encrypted_data[32:]

    key = derive_key(passphrase, salt)
    aesgcm = AESGCM(key)
    try:
        return aesgcm.decrypt(nonce, ciphertext, None)
    except Exception as err:
        raise ValueError("Decryption failed: corrupted data, tampered payload, or invalid passphrase.") from err


def snapshot_sqlite_database(output_path: str) -> bool:
    """
    Takes an online non-blocking point-in-time snapshot of the SQLite database.
    Truncates the WAL journal first, then uses SQLite's native backup API.
    """
    db.connection.checkpoint_sqlite_db()
    src_path = db.connection.get_sqlite_db_path()
    if not os.path.exists(src_path):
        logger.warning(f"SQLite database file not found at {src_path}; creating empty snapshot.")
        conn = sqlite3.connect(output_path)
        conn.close()
        return True

    try:
        src = sqlite3.connect(src_path, timeout=30.0)
        dst = sqlite3.connect(output_path)
        with dst:
            src.backup(dst, pages=100)
        dst.close()
        src.close()
        logger.info(f"SQLite online snapshot saved to {output_path} ({os.path.getsize(output_path)} bytes).")
        return True
    except Exception as err:
        logger.error(f"Failed to create online SQLite snapshot: {err}", exc_info=True)
        return False


def export_supabase_tables(output_path: str) -> Dict[str, int]:
    """
    Exports authoritative guild tables from Supabase PostgreSQL into structured JSON.
    Uses existing transactional pool without requiring external pg_dump CLI binaries.
    """
    row_counts: Dict[str, int] = {}
    tables_to_export = [
        "guilds",
        "members",
        "member_stats",
        "web_accounts",
        "attendance",
        "attendance_logs",
        "attendance_loas",
        "auction_requests",
        "guild_roster_slots",
        "roster_slots",
        "applications",
        "audit_logs",
        "calamity_zone_queue",
        "portal_otps",
        "auth_rate_limits",
    ]

    try:
        import services.supabase_service
        conn = services.supabase_service.get_pg_connection()
        if not conn:
            logger.info("Supabase PostgreSQL connection pool unavailable; skipping remote table export.")
            return row_counts

        export_data: Dict[str, Any] = {
            "metadata": {
                "exported_at": datetime.now(timezone.utc).isoformat(),
                "exporter": "lunaris_disaster_recovery",
            },
            "tables": {},
        }

        with conn.cursor() as cur:
            for table in tables_to_export:
                try:
                    cur.execute(f"SELECT * FROM {table};")
                    colnames = [desc[0] for desc in cur.description] if cur.description else []
                    rows = cur.fetchall()
                    serialized_rows = []
                    for row in rows:
                        row_dict = {}
                        for idx, col in enumerate(colnames):
                            val = row[idx]
                            if isinstance(val, (datetime, time)):
                                val = str(val)
                            row_dict[col] = val
                        serialized_rows.append(row_dict)
                    export_data["tables"][table] = serialized_rows
                    row_counts[table] = len(serialized_rows)
                except Exception as tbl_err:
                    conn.rollback()
                    logger.debug(f"Could not export table '{table}': {tbl_err}")

        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(export_data, f, indent=2, default=str)

        logger.info(f"Exported Supabase tables to {output_path}: {row_counts}")
        return row_counts
    except Exception as err:
        logger.warning(f"Notice during Supabase data export: {err}")
        return row_counts


def get_r2_client() -> Optional[Any]:
    """Returns an authenticated boto3 S3 client targeting Cloudflare R2's endpoint."""
    if not (config.R2_ACCOUNT_ID and config.R2_ACCESS_KEY_ID and config.R2_SECRET_ACCESS_KEY):
        return None
    endpoint_url = f"https://{config.R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
    boto_conf = BotoConfig(
        signature_version="s3v4",
        retries={"max_attempts": 3, "mode": "standard"},
    )
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=config.R2_ACCESS_KEY_ID,
        aws_secret_access_key=config.R2_SECRET_ACCESS_KEY,
        region_name="auto",
        config=boto_conf,
    )


def upload_to_cloudflare_r2(local_file_path: str, destination_key: str) -> bool:
    """Streams a file to Cloudflare R2. Returns True on success, False if unconfigured or failed."""
    client = get_r2_client()
    if not client:
        logger.info("[R2 Backup] Cloudflare R2 credentials unconfigured. Skipping cloud upload.")
        return False

    bucket = config.R2_BUCKET_NAME or "lunaris-backups"
    try:
        logger.info(f"[R2 Backup] Streaming {local_file_path} to R2 bucket '{bucket}' key '{destination_key}'...")
        client.upload_file(local_file_path, bucket, destination_key)
        logger.info(f"[R2 Backup] Successfully uploaded to r2://{bucket}/{destination_key}")
        return True
    except (ClientError, BotoCoreError) as s3_err:
        logger.error(f"[R2 Backup] Failed to upload to Cloudflare R2: {s3_err}", exc_info=True)
        return False
    except Exception as err:
        logger.error(f"[R2 Backup] Unexpected error during R2 upload: {err}", exc_info=True)
        return False


def prune_local_backups(backup_dir: str, keep_days: int = 3) -> int:
    """Prunes local .enc and .tar.gz backup archives older than keep_days to prevent disk filling."""
    if not os.path.exists(backup_dir):
        return 0
    now = time.time()
    cutoff = now - (keep_days * 86400)
    pruned = 0
    for p in glob.glob(os.path.join(backup_dir, "lunaris_backup_*")):
        try:
            if os.path.isfile(p) and os.path.getmtime(p) < cutoff:
                os.remove(p)
                pruned += 1
                logger.info(f"Pruned stale local backup archive: {p}")
        except Exception as e:
            logger.debug(f"Could not prune {p}: {e}")
    return pruned


def prune_r2_backups(keep_count: int = 30, prefix: str = "daily/") -> Dict[str, Any]:
    """
    Prunes remote Cloudflare R2 backup archives older than the newest `keep_count` snapshots.
    Guarantees at least `keep_count` newest archives are preserved for disaster recovery.
    """
    client = get_r2_client()
    bucket = config.R2_BUCKET_NAME or "lunaris-backups"
    if not client:
        return {"success": False, "pruned": 0, "remaining": 0, "error": "R2 client unconfigured"}

    try:
        paginator = client.get_paginator("list_objects_v2")
        all_objects = []
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                key = obj.get("Key", "")
                if key.endswith(".enc") or key.endswith(".tar.gz"):
                    all_objects.append(obj)

        if len(all_objects) <= keep_count:
            return {"success": True, "pruned": 0, "remaining": len(all_objects)}

        # Sort descending by LastModified so newest are at the beginning
        all_objects.sort(key=lambda x: x.get("LastModified", datetime.min), reverse=True)
        to_keep = all_objects[:keep_count]
        to_delete = all_objects[keep_count:]

        deleted_count = 0
        for i in range(0, len(to_delete), 1000):
            batch = to_delete[i:i + 1000]
            delete_payload = {"Objects": [{"Key": obj["Key"]} for obj in batch]}
            client.delete_objects(Bucket=bucket, Delete=delete_payload)
            deleted_count += len(batch)
            logger.info(f"[R2 Prune] Deleted {len(batch)} old backup snapshots from r2://{bucket}/{prefix}")

        return {"success": True, "pruned": deleted_count, "remaining": len(to_keep)}
    except Exception as exc:
        logger.error(f"[R2 Prune] Error pruning Cloudflare R2 snapshots: {exc}", exc_info=True)
        return {"success": False, "pruned": 0, "remaining": 0, "error": str(exc)}


def execute_full_backup(
    dry_run: bool = False,
    custom_passphrase: Optional[str] = None,
    custom_backup_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Executes the complete disaster recovery pipeline:
    1. Online SQLite snapshot
    2. Supabase table export
    3. Tarball packaging & compression
    4. AES-256-GCM authenticated encryption
    5. Cloudflare R2 upload
    6. Local archive pruning
    """
    start_time = time.time()
    timestamp_str = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_dir = custom_backup_dir or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backups"
    )
    os.makedirs(backup_dir, exist_ok=True)

    passphrase = custom_passphrase or config.BACKUP_ENCRYPTION_KEY or getattr(config, "SESSION_SECRET_KEY", "lunaris-master-key-disaster-recovery")

    with tempfile.TemporaryDirectory() as temp_dir:
        sqlite_snap = os.path.join(temp_dir, "onboarding_sqlite.db")
        postgres_snap = os.path.join(temp_dir, "supabase_export.json")

        # 1. Snapshot SQLite
        sqlite_ok = snapshot_sqlite_database(sqlite_snap)
        sqlite_size = os.path.getsize(sqlite_snap) if os.path.exists(sqlite_snap) else 0

        # 2. Export Supabase
        supabase_rows = export_supabase_tables(postgres_snap)

        if dry_run:
            return {
                "success": True,
                "dry_run": True,
                "timestamp": timestamp_str,
                "sqlite_size_bytes": sqlite_size,
                "supabase_tables_exported": len(supabase_rows),
                "supabase_total_rows": sum(supabase_rows.values()),
                "duration_seconds": round(time.time() - start_time, 2),
            }

        # 3. Create Tarball
        tar_path = os.path.join(temp_dir, f"lunaris_backup_{timestamp_str}.tar.gz")
        with tarfile.open(tar_path, "w:gz") as tar:
            if os.path.exists(sqlite_snap):
                tar.add(sqlite_snap, arcname="onboarding_sqlite.db")
            if os.path.exists(postgres_snap):
                tar.add(postgres_snap, arcname="supabase_export.json")

        with open(tar_path, "rb") as f:
            tar_bytes = f.read()

        # 4. Encrypt with AES-256-GCM
        encrypted_bytes = encrypt_backup_bytes(tar_bytes, passphrase)
        sha256_hash = hashlib.sha256(encrypted_bytes).hexdigest()

        # Save locally
        archive_name = f"lunaris_backup_{timestamp_str}.enc"
        final_local_path = os.path.join(backup_dir, archive_name)
        with open(final_local_path, "wb") as f:
            f.write(encrypted_bytes)

        archive_size = len(encrypted_bytes)

        # 5. Upload to Cloudflare R2
        r2_dest_key = f"daily/{archive_name}"
        r2_success = upload_to_cloudflare_r2(final_local_path, r2_dest_key)

        # 6. Prune old local backups
        pruned_count = prune_local_backups(backup_dir, keep_days=3)

        # 7. Prune stale remote R2 backups
        r2_pruned = prune_r2_backups(keep_count=30, prefix="daily/")
        r2_pruned_count = r2_pruned.get("pruned", 0)

        duration = round(time.time() - start_time, 2)
        logger.info(
            f"✅ Backup pipeline finished in {duration}s: {archive_name} ({archive_size} bytes, R2: {r2_success})"
        )

        return {
            "success": True,
            "dry_run": False,
            "archive_name": archive_name,
            "archive_path": final_local_path,
            "archive_size_bytes": archive_size,
            "sha256": sha256_hash,
            "r2_uploaded": r2_success,
            "sqlite_size_bytes": sqlite_size,
            "supabase_tables_exported": len(supabase_rows),
            "supabase_total_rows": sum(supabase_rows.values()),
            "local_backups_pruned": pruned_count,
            "r2_backups_pruned": r2_pruned_count,
            "duration_seconds": duration,
        }
