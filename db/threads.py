import logging
import uuid
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Tuple, Any

from db.connection import execute_query, transaction, DatabaseError

logger = logging.getLogger("Database.Threads")


def init_submission_threads_table():
    """Initializes the progress_submission_threads table and partial unique indexes."""
    with transaction() as cursor:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS progress_submission_threads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id INTEGER NOT NULL DEFAULT 0,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                applicant_id INTEGER NOT NULL,
                applicant_ign TEXT NOT NULL DEFAULT '',
                submission_mode TEXT NOT NULL DEFAULT 'dps',
                status TEXT NOT NULL DEFAULT 'active',
                reservation_token TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT '',
                closed_at TEXT DEFAULT '',
                closed_by TEXT DEFAULT '',
                notes TEXT DEFAULT ''
            )
        """)
        cursor.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_submission_threads_active
            ON progress_submission_threads(guild_id, channel_id, applicant_id)
            WHERE status IN ('reserved', 'active', 'closing')
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_submission_threads_lookup
            ON progress_submission_threads(guild_id, thread_id)
        """)


def get_current_submission_thread_record(guild_id: int, channel_id: int, applicant_id: int) -> Optional[dict]:
    """Fetches any active, reserved, or closing submission thread record for an applicant."""
    row = execute_query(
        """
        SELECT * FROM progress_submission_threads
        WHERE guild_id = ? AND channel_id = ? AND applicant_id = ? AND status IN ('reserved', 'active', 'closing')
        ORDER BY id DESC LIMIT 1
        """,
        (guild_id, channel_id, applicant_id),
        fetch_one=True
    )
    return dict(row) if row else None


def cleanup_stale_reservations(timeout_seconds: int = 60) -> int:
    """Administrative maintenance tool: Reclaims unfinalized reservations older than timeout_seconds."""
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=timeout_seconds)).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            "DELETE FROM progress_submission_threads WHERE status = 'reserved' AND created_at < ?",
            (cutoff,)
        )
        return cursor.rowcount or 0


def reserve_submission_thread(
    guild_id: int,
    channel_id: int,
    applicant_id: int,
    applicant_ign: str,
    submission_mode: str = "dps"
) -> Tuple[Optional[str], Optional[dict]]:
    """
    Concurrency-safe reservation for a private submission thread.
    Returns (reservation_token, None) on success.
    Returns (None, existing_thread_dict) if an active or reserved thread already exists.
    """
    # Check for active/reserved thread (do not delete reservations blindly)
    existing = execute_query(
        """
        SELECT * FROM progress_submission_threads
        WHERE guild_id = ? AND channel_id = ? AND applicant_id = ? AND status IN ('reserved', 'active', 'closing')
        LIMIT 1
        """,
        (guild_id, channel_id, applicant_id),
        fetch_one=True
    )
    if existing:
        return None, dict(existing)

    # 3. Attempt reservation insert
    reservation_token = str(uuid.uuid4())
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    try:
        with transaction() as cursor:
            cursor.execute(
                """
                INSERT INTO progress_submission_threads (
                    thread_id, guild_id, channel_id, applicant_id, applicant_ign,
                    submission_mode, status, reservation_token, created_at, updated_at
                ) VALUES (0, ?, ?, ?, ?, ?, 'reserved', ?, ?, ?)
                """,
                (guild_id, channel_id, applicant_id, applicant_ign, submission_mode, reservation_token, now, now)
            )
        return reservation_token, None
    except Exception as e:
        logger.debug(f"Reservation conflict caught for applicant {applicant_id}: {e}")
        # Concurrency race collision: re-query existing
        active_row = execute_query(
            """
            SELECT * FROM progress_submission_threads
            WHERE guild_id = ? AND channel_id = ? AND applicant_id = ? AND status IN ('reserved', 'active', 'closing')
            LIMIT 1
            """,
            (guild_id, channel_id, applicant_id),
            fetch_one=True
        )
        return None, dict(active_row) if active_row else None


def activate_submission_thread(
    guild_id: int,
    thread_id: int,
    reservation_token: str,
    applicant_ign: str = ""
) -> Optional[dict]:
    """Transitions a reserved thread to active with its real Discord thread ID."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            """
            UPDATE progress_submission_threads
            SET thread_id = ?, status = 'active', applicant_ign = COALESCE(NULLIF(?, ''), applicant_ign), updated_at = ?
            WHERE guild_id = ? AND reservation_token = ? AND status = 'reserved'
            """,
            (thread_id, applicant_ign, now, guild_id, reservation_token)
        )
        if cursor.rowcount == 0:
            return None
        cursor.execute(
            "SELECT * FROM progress_submission_threads WHERE guild_id = ? AND thread_id = ?",
            (guild_id, thread_id)
        )
        row = cursor.fetchone()
        return dict(row) if row else None


def cancel_submission_thread_reservation(guild_id: int, reservation_token: str) -> bool:
    """Cancels a pending reservation when Discord thread creation or post-creation setup fails."""
    with transaction() as cursor:
        cursor.execute(
            "DELETE FROM progress_submission_threads WHERE guild_id = ? AND reservation_token = ? AND status = 'reserved'",
            (guild_id, reservation_token)
        )
        return cursor.rowcount > 0


def get_submission_thread(guild_id: int, thread_id: int) -> Optional[dict]:
    """Fetches a thread record by exact Discord thread ID and guild ID."""
    row = execute_query(
        "SELECT * FROM progress_submission_threads WHERE guild_id = ? AND thread_id = ?",
        (guild_id, thread_id),
        fetch_one=True
    )
    return dict(row) if row else None


def get_active_submission_thread(guild_id: int, channel_id: int, applicant_id: int) -> Optional[dict]:
    """Fetches the active submission thread record for a specific applicant in a category channel."""
    row = execute_query(
        """
        SELECT * FROM progress_submission_threads
        WHERE guild_id = ? AND channel_id = ? AND applicant_id = ? AND status = 'active'
        ORDER BY id DESC LIMIT 1
        """,
        (guild_id, channel_id, applicant_id),
        fetch_one=True
    )
    return dict(row) if row else None


def begin_close_submission_thread(guild_id: int, thread_id: int) -> Tuple[bool, str]:
    """
    Transitions an active thread into 'closing' state to serialize close clicks
    and prevent concurrent archiving races.
    """
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            "SELECT status FROM progress_submission_threads WHERE guild_id = ? AND thread_id = ?",
            (guild_id, thread_id)
        )
        row = cursor.fetchone()
        if not row:
            return False, "Thread record not found."
        current_status = row[0]
        if current_status == "closed":
            return False, "Thread is already closed."
        if current_status == "closing":
            return False, "Thread closure is already in progress."

        cursor.execute(
            """
            UPDATE progress_submission_threads
            SET status = 'closing', updated_at = ?
            WHERE guild_id = ? AND thread_id = ? AND status = 'active'
            """,
            (now, guild_id, thread_id)
        )
        return (cursor.rowcount > 0), "Closing initiated"


def complete_close_submission_thread(guild_id: int, thread_id: int, closed_by: str = "") -> bool:
    """Marks a thread definitively closed after Discord archiving/locking succeeds."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            """
            UPDATE progress_submission_threads
            SET status = 'closed', closed_at = ?, closed_by = ?, updated_at = ?
            WHERE guild_id = ? AND thread_id = ? AND status IN ('active', 'closing')
            """,
            (now, closed_by, now, guild_id, thread_id)
        )
        return cursor.rowcount > 0


def revert_close_submission_thread(guild_id: int, thread_id: int) -> bool:
    """Reverts 'closing' state back to 'active' if Discord thread archiving throws an error."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            """
            UPDATE progress_submission_threads
            SET status = 'active', updated_at = ?
            WHERE guild_id = ? AND thread_id = ? AND status = 'closing'
            """,
            (now, guild_id, thread_id)
        )
        return cursor.rowcount > 0
