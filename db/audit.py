from datetime import datetime, timezone
from typing import Optional
from db.connection import execute_query


def log_security_event(event_type: str, user_id: int = 0, username: str = "", details: str = "", ip_address: str = "") -> None:
    """Logs a critical security or authentication event to the audit trail."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    execute_query("""
        INSERT INTO security_audit_logs (event_type, user_id, user_name, details, ip_address, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (event_type, user_id, username, details, ip_address, now))


def record_image_hash(user_id: int, image_hash: str) -> None:
    """Records a screenshot hash for a member to prevent duplicate scanning."""
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    execute_query(
        "INSERT INTO scanned_image_hashes (user_id, image_hash, created_at) VALUES (?, ?, ?)",
        (user_id, image_hash, now_str)
    )


def check_image_hash_exists(user_id: int, image_hash: str, hours: int = 1, days: Optional[int] = None) -> bool:
    """Checks if a user already scanned this exact screenshot within the specified time window (default: 1 hour)."""
    if not image_hash:
        return False
    time_modifier = f"-{days} days" if days is not None else f"-{hours} hours"
    row = execute_query(
        "SELECT id FROM scanned_image_hashes WHERE user_id = ? AND image_hash = ? AND created_at >= datetime('now', ?) LIMIT 1",
        (user_id, image_hash, time_modifier),
        fetch_one=True
    )
    return bool(row)


def record_scan_metric(user_id: int, tokens: int = 500, is_duplicate: bool = False, status: str = "success") -> None:
    """Records an OCR scan execution metric for quota tracking."""
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    execute_query(
        "INSERT INTO scanner_metrics (user_id, tokens_estimated, is_duplicate, status, created_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, tokens, 1 if is_duplicate else 0, status, now_str)
    )


def get_scanner_metrics() -> dict:
    """Retrieves scanner metrics: today's scans, tokens, and blocked duplicates."""
    today_start = datetime.now(timezone.utc).strftime("%Y-%m-%d 00:00:00")

    today_scans_row = execute_query(
        "SELECT COUNT(*) as count, SUM(tokens_estimated) as tokens FROM scanner_metrics WHERE created_at >= ? AND is_duplicate = 0",
        (today_start,),
        fetch_one=True
    ) or {}
    today_scans = int(today_scans_row.get("count") or 0)
    today_tokens = int(today_scans_row.get("tokens") or 0)

    today_dupes_row = execute_query(
        "SELECT COUNT(*) as count FROM scanner_metrics WHERE created_at >= ? AND is_duplicate = 1",
        (today_start,),
        fetch_one=True
    ) or {}
    today_dupes = int(today_dupes_row.get("count") or 0)

    all_time_row = execute_query(
        "SELECT COUNT(*) as count, SUM(tokens_estimated) as tokens FROM scanner_metrics WHERE is_duplicate = 0",
        fetch_one=True
    ) or {}
    total_scans = int(all_time_row.get("count") or 0)
    total_tokens = int(all_time_row.get("tokens") or 0)

    all_dupes_row = execute_query(
        "SELECT COUNT(*) as count FROM scanner_metrics WHERE is_duplicate = 1",
        fetch_one=True
    ) or {}
    total_dupes = int(all_dupes_row.get("count") or 0)

    return {
        "today_scans": today_scans,
        "today_tokens": today_tokens,
        "today_dupes_blocked": today_dupes,
        "total_scans": total_scans,
        "total_tokens": total_tokens,
        "total_dupes_blocked": total_dupes
    }
