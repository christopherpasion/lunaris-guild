"""
db/outbox.py
Transactional Outbox Pattern for SQLite ↔ Supabase Synchronization.
Guarantees at-least-once delivery of Discord bot writes to Supabase PostgreSQL,
preventing split-brain data drift during network partitions or database unavailability.
"""

import json
import logging
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from db.connection import get_sqlite_connection, execute_query

logger = logging.getLogger("OutboxDB")

_OUTBOX_INIT_PATHS = set()


def init_outbox_tables(force: bool = False) -> None:
    """Initializes the outbox_events table and performance indexes."""
    from db.connection import get_sqlite_db_path

    db_path = get_sqlite_db_path()
    if not force and db_path in _OUTBOX_INIT_PATHS:
        return

    conn = get_sqlite_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS outbox_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                payload TEXT NOT NULL,
                retry_count INTEGER DEFAULT 0,
                max_retries INTEGER DEFAULT 10,
                status TEXT DEFAULT 'PENDING',
                last_error TEXT,
                next_retry_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_outbox_pending 
            ON outbox_events(status, next_retry_at);
        """)
        conn.commit()
        _OUTBOX_INIT_PATHS.add(db_path)
    finally:
        conn.close()


def enqueue_outbox_event(
    event_type: str,
    payload: Dict[str, Any],
    max_retries: int = 10,
    cursor: Optional[sqlite3.Cursor] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> int:
    """
    Enqueues an event for asynchronous dispatch to Supabase.
    Can accept an existing cursor to participate in an active SQLite transaction.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    payload_json = json.dumps(payload, default=str)

    query = """
        INSERT INTO outbox_events (
            event_type, payload, retry_count, max_retries, status,
            next_retry_at, created_at, updated_at
        ) VALUES (?, ?, 0, ?, 'PENDING', ?, ?, ?)
    """
    params = (event_type, payload_json, max_retries, now_iso, now_iso, now_iso)

    if cursor:
        cursor.execute(query, params)
        return cursor.lastrowid

    close_conn = False
    if not conn:
        conn = get_sqlite_connection()
        close_conn = True

    try:
        cur = conn.cursor()
        cur.execute(query, params)
        conn.commit()
        return cur.lastrowid
    finally:
        if close_conn:
            conn.close()


def fetch_pending_outbox_events(limit: int = 25) -> List[Dict[str, Any]]:
    """Fetches up to `limit` pending outbox events whose next_retry_at is <= now."""
    now_iso = datetime.now(timezone.utc).isoformat()
    conn = get_sqlite_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, event_type, payload, retry_count, max_retries, status, next_retry_at, created_at, updated_at
            FROM outbox_events
            WHERE status = 'PENDING' AND next_retry_at <= ?
            ORDER BY id ASC
            LIMIT ?
        """, (now_iso, limit))
        rows = cursor.fetchall()
        results = []
        for r in rows:
            try:
                parsed_payload = json.loads(r["payload"])
            except Exception:
                parsed_payload = {}
            results.append({
                "id": r["id"],
                "event_type": r["event_type"],
                "payload": parsed_payload,
                "retry_count": r["retry_count"],
                "max_retries": r["max_retries"],
                "status": r["status"],
                "next_retry_at": r["next_retry_at"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            })
        return results
    finally:
        conn.close()


def mark_outbox_event_completed(event_id: int) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    execute_query("""
        UPDATE outbox_events
        SET status = 'COMPLETED', updated_at = ?
        WHERE id = ?
    """, (now_iso, event_id), commit=True)


def mark_outbox_event_retry(event_id: int, error_msg: str, next_retry_iso: str, retry_count: int) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    execute_query("""
        UPDATE outbox_events
        SET status = 'PENDING',
            last_error = ?,
            next_retry_at = ?,
            retry_count = ?,
            updated_at = ?
        WHERE id = ?
    """, (str(error_msg)[:1000], next_retry_iso, retry_count, now_iso, event_id), commit=True)


def mark_outbox_event_failed(event_id: int, error_msg: str) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    execute_query("""
        UPDATE outbox_events
        SET status = 'FAILED',
            last_error = ?,
            updated_at = ?
        WHERE id = ?
    """, (str(error_msg)[:1000], now_iso, event_id), commit=True)


def prune_completed_outbox_events(older_than_hours: int = 48) -> int:
    cutoff = datetime.now(timezone.utc).timestamp() - (older_than_hours * 3600)
    cutoff_iso = datetime.fromtimestamp(cutoff, tz=timezone.utc).isoformat()
    conn = get_sqlite_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            DELETE FROM outbox_events
            WHERE status = 'COMPLETED' AND updated_at < ?
        """, (cutoff_iso,))
        count = cur.rowcount
        conn.commit()
        return count
    finally:
        conn.close()


def get_outbox_stats() -> Dict[str, Any]:
    """Retrieves high-level queue metrics and recent failure diagnostics."""
    conn = get_sqlite_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT status, COUNT(*) as cnt
            FROM outbox_events
            GROUP BY status
        """)
        rows = cur.fetchall()
        counts: Dict[str, Any] = {"PENDING": 0, "COMPLETED": 0, "FAILED": 0}
        total = 0
        for r in rows:
            status = r["status"]
            cnt = r["cnt"]
            counts[status] = cnt
            total += cnt
        counts["TOTAL"] = total

        # Query latest failure info if any
        cur.execute("""
            SELECT id, event_type, last_error, updated_at
            FROM outbox_events
            WHERE status = 'FAILED'
            ORDER BY updated_at DESC
            LIMIT 1
        """)
        last_failed_row = cur.fetchone()
        if last_failed_row:
            counts["latest_failure"] = {
                "id": last_failed_row["id"],
                "event_type": last_failed_row["event_type"],
                "error": last_failed_row["last_error"],
                "updated_at": last_failed_row["updated_at"],
            }
        else:
            counts["latest_failure"] = None

        return counts
    finally:
        conn.close()


def replay_failed_outbox_events(max_age_hours: int = 48, limit: int = 100) -> int:
    """
    Resets failed outbox events within max_age_hours back to PENDING status with retry_count = 0.
    Returns the count of revived events.
    """
    cutoff = datetime.now(timezone.utc).timestamp() - (max_age_hours * 3600)
    cutoff_iso = datetime.fromtimestamp(cutoff, tz=timezone.utc).isoformat()
    now_iso = datetime.now(timezone.utc).isoformat()

    conn = get_sqlite_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            UPDATE outbox_events
            SET status = 'PENDING',
                retry_count = 0,
                next_retry_at = ?,
                updated_at = ?
            WHERE id IN (
                SELECT id FROM outbox_events
                WHERE status = 'FAILED' AND created_at >= ?
                ORDER BY id ASC
                LIMIT ?
            )
        """, (now_iso, now_iso, cutoff_iso, limit))
        count = cur.rowcount
        conn.commit()
        return count
    finally:
        conn.close()

