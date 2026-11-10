import logging
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Optional, Any
from db.connection import execute_query

logger = logging.getLogger("Database.JobChanges")


def migrate_job_change_revert_columns():
    """Adds revert_remind_at and revert_reminder_sent columns if missing."""
    cols_data = execute_query("PRAGMA table_info(job_change_requests);", fetch_all=True)
    existing_cols = {col["name"] for col in cols_data} if cols_data else set()
    if "revert_remind_at" not in existing_cols:
        execute_query("ALTER TABLE job_change_requests ADD COLUMN revert_remind_at TEXT DEFAULT '';", commit=True)
    if "revert_reminder_sent" not in existing_cols:
        execute_query("ALTER TABLE job_change_requests ADD COLUMN revert_reminder_sent INTEGER DEFAULT 0;", commit=True)


def init_job_change_tables():
    """Initializes the job_change_requests database table and indexes."""
    create_sql = """
    CREATE TABLE IF NOT EXISTS job_change_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        ign TEXT NOT NULL,
        current_class TEXT NOT NULL,
        requested_class TEXT NOT NULL,
        reason TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending', -- 'pending', 'approved', 'closed', 'auto_approved_ult'
        thread_id INTEGER DEFAULT 0,
        reviewed_by TEXT DEFAULT '',
        reviewed_at TEXT DEFAULT '',
        revert_remind_at TEXT DEFAULT '',
        revert_reminder_sent INTEGER DEFAULT 0, -- 0=pending, 1=sent, 2=already_reverted, 3=dm_closed
        created_at TEXT NOT NULL
    );
    """
    execute_query(create_sql, commit=True)
    migrate_job_change_revert_columns()
    execute_query("CREATE INDEX IF NOT EXISTS idx_job_req_user_status ON job_change_requests(user_id, status);", commit=True)
    execute_query("CREATE INDEX IF NOT EXISTS idx_job_req_created ON job_change_requests(user_id, created_at);", commit=True)
    execute_query("CREATE INDEX IF NOT EXISTS idx_job_req_thread ON job_change_requests(thread_id);", commit=True)
    execute_query("CREATE INDEX IF NOT EXISTS idx_job_req_revert ON job_change_requests(status, revert_reminder_sent);", commit=True)
    logger.info("Initialized job_change_requests database table.")


def create_job_change_request(
    user_id: int,
    ign: str,
    current_class: str,
    requested_class: str,
    reason: str,
    status: str = "pending",
    thread_id: int = 0,
    reviewed_by: str = ""
) -> int:
    """Creates a new job change request record and returns its ID."""
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    reviewed_at = now_iso if reviewed_by else ""
    revert_remind_at = (now + timedelta(days=3)).isoformat() if status == "auto_approved_ult" else ""

    sql = """
    INSERT INTO job_change_requests (
        user_id, ign, current_class, requested_class, reason, status, thread_id, reviewed_by, reviewed_at, revert_remind_at, revert_reminder_sent, created_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?);
    """
    new_id = execute_query(
        sql,
        (user_id, ign, current_class, requested_class, reason, status, thread_id, reviewed_by, reviewed_at, revert_remind_at, now_iso),
        commit=True,
        return_lastrowid=True
    )
    return int(new_id or 0)


def get_pending_revert_reminders() -> List[Dict[str, Any]]:
    """
    Returns all auto_approved_ult job changes where 3 days have elapsed and no reminder has been sent yet.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    rows = execute_query(
        """
        SELECT * FROM job_change_requests 
        WHERE status = 'auto_approved_ult' 
          AND revert_reminder_sent = 0 
          AND revert_remind_at != '' 
          AND revert_remind_at <= ?
        ORDER BY id ASC;
        """,
        (now_iso,),
        fetch_all=True
    )
    return rows if rows else []


def update_job_revert_reminder_status(request_id: int, status_code: int) -> bool:
    """
    Updates revert_reminder_sent status:
    0 = pending
    1 = reminder sent via DM
    2 = skipped (already reverted or changed jobs)
    3 = failed / DMs closed
    """
    execute_query(
        "UPDATE job_change_requests SET revert_reminder_sent = ? WHERE id = ?;",
        (status_code, request_id),
        commit=True
    )
    return True


def get_active_job_request(user_id: int) -> Optional[Dict[str, Any]]:
    """Retrieves the active pending job change request for a member, if one exists."""
    row = execute_query(
        "SELECT * FROM job_change_requests WHERE user_id = ? AND status = 'pending' ORDER BY id DESC LIMIT 1;",
        (user_id,),
        fetch_one=True
    )
    return row if row else None


def get_job_change_request(request_id: int) -> Optional[Dict[str, Any]]:
    """Retrieves a job change request by its primary key ID."""
    row = execute_query(
        "SELECT * FROM job_change_requests WHERE id = ?;",
        (request_id,),
        fetch_one=True
    )
    return row if row else None


def get_job_change_request_by_thread_id(thread_id: int) -> Optional[Dict[str, Any]]:
    """Retrieves a job change request by its Discord thread ID."""
    row = execute_query(
        "SELECT * FROM job_change_requests WHERE thread_id = ? ORDER BY id DESC LIMIT 1;",
        (thread_id,),
        fetch_one=True
    )
    return row if row else None


def update_job_change_thread_id(request_id: int, thread_id: int) -> bool:
    """Updates the thread ID associated with a job change request."""
    execute_query(
        "UPDATE job_change_requests SET thread_id = ? WHERE id = ?;",
        (thread_id, request_id),
        commit=True
    )
    return True


def resolve_job_change_request(request_id: int, status: str, reviewed_by: str) -> bool:
    """Marks a pending job change request as approved or closed with reviewer attribution (B08-F05)."""
    now_iso = datetime.now(timezone.utc).isoformat()
    rowcount = execute_query(
        "UPDATE job_change_requests SET status = ?, reviewed_by = ?, reviewed_at = ? WHERE id = ? AND status = 'pending';",
        (status, reviewed_by, now_iso, request_id),
        commit=True,
        return_rowcount=True
    )
    return bool(rowcount == 1)


def get_user_job_history(user_id: int, days: int = 30) -> List[Dict[str, Any]]:
    """
    Returns non-pending job changes for a member within the past N days.
    Used to detect frequent job switching and display recent changes on approval cards.
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = execute_query(
        """
        SELECT * FROM job_change_requests 
        WHERE user_id = ? AND status != 'pending' AND created_at >= ?
        ORDER BY id DESC;
        """,
        (user_id, cutoff),
        fetch_all=True
    )
    return rows if rows else []


def has_newer_job_change_request(user_id: int, request_id: int) -> bool:
    """Checks whether a newer job change request exists for user_id beyond request_id (B08-F06)."""
    row = execute_query(
        "SELECT 1 FROM job_change_requests WHERE user_id = ? AND id > ? LIMIT 1;",
        (user_id, request_id),
        fetch_one=True
    )
    return bool(row)

