import json
import logging
from typing import Any, List, Dict, Optional, Union
from db.connection import execute_query, execute_mutation, get_sqlite_db_path, transaction

logger = logging.getLogger("Database.Attendance")
_ATTENDANCE_INIT_PATHS = set()
_VC_PILOT_INIT_PATHS = set()


def init_attendance_tables(force: bool = False):
    """Initializes attendance and LOA database tables once per database path."""
    db_path = get_sqlite_db_path()
    if not force and db_path in _ATTENDANCE_INIT_PATHS:
        return
    create_table_sql = """
    CREATE TABLE IF NOT EXISTS attendance_loas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        message_id TEXT UNIQUE,
        user_id TEXT,
        ign TEXT,
        status TEXT,
        affected_events TEXT,
        target_date_utc7 TEXT,
        raw_text TEXT,
        notes TEXT,
        is_active INTEGER DEFAULT 1,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """
    execute_query(create_table_sql, commit=True)
    execute_query("CREATE INDEX IF NOT EXISTS idx_loas_user_date ON attendance_loas (user_id, target_date_utc7);", commit=True)
    execute_query("CREATE INDEX IF NOT EXISTS idx_loas_ign_date ON attendance_loas (ign, target_date_utc7);", commit=True)
    
    create_bot_msgs_sql = """
    CREATE TABLE IF NOT EXISTS attendance_bot_messages (
        message_id TEXT PRIMARY KEY,
        channel_id TEXT,
        event_date TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """
    execute_query(create_bot_msgs_sql, commit=True)

    create_panels_sql = """
    CREATE TABLE IF NOT EXISTS attendance_signup_panels (
        event_key TEXT PRIMARY KEY,
        pg_event_id TEXT,
        discord_guild_id TEXT NOT NULL,
        channel_id TEXT,
        message_id TEXT,
        event_title TEXT NOT NULL,
        sheet_tab TEXT NOT NULL,
        event_date_utc7 TEXT,
        start_time TEXT,
        close_time TEXT,
        is_closed INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """
    execute_query(create_panels_sql, commit=True)

    create_signups_sql = """
    CREATE TABLE IF NOT EXISTS attendance_event_signups (
        event_key TEXT NOT NULL,
        discord_guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        ign TEXT NOT NULL,
        status TEXT NOT NULL,
        pg_status TEXT NOT NULL,
        penalty INTEGER NOT NULL DEFAULT 0,
        version_seq INTEGER NOT NULL DEFAULT 1,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (event_key, user_id),
        FOREIGN KEY (event_key) REFERENCES attendance_signup_panels(event_key) ON DELETE CASCADE
    );
    """
    execute_query(create_signups_sql, commit=True)
    execute_query(
        "CREATE INDEX IF NOT EXISTS idx_att_signups_guild_event ON attendance_event_signups (discord_guild_id, event_key);",
        commit=True,
    )
    _ATTENDANCE_INIT_PATHS.add(db_path)
    logger.info("Initialized attendance_loas, attendance_bot_messages, and attendance_signup_panels tables.")


def record_loa(
    message_id: str,
    user_id: str,
    ign: str,
    status: str,
    affected_events: Union[List[str], str],
    target_date_utc7: str,
    raw_text: str,
    notes: str = ""
) -> Dict:
    """Inserts or updates an LOA record for a member."""
    init_attendance_tables()
    events_str = json.dumps(affected_events) if isinstance(affected_events, list) else str(affected_events)
    
    query = """
    INSERT INTO attendance_loas (message_id, user_id, ign, status, affected_events, target_date_utc7, raw_text, notes, is_active)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
    ON CONFLICT(message_id) DO UPDATE SET
        user_id = excluded.user_id,
        ign = excluded.ign,
        status = excluded.status,
        affected_events = excluded.affected_events,
        target_date_utc7 = excluded.target_date_utc7,
        raw_text = excluded.raw_text,
        notes = excluded.notes,
        is_active = 1;
    """
    execute_mutation(query, (message_id, str(user_id), ign, status.upper(), events_str, target_date_utc7, raw_text, notes))
    return {
        "message_id": message_id,
        "user_id": str(user_id),
        "ign": ign,
        "status": status.upper(),
        "affected_events": affected_events,
        "target_date_utc7": target_date_utc7,
        "raw_text": raw_text,
        "notes": notes
    }


def replace_event_loa(
    user_id: str,
    ign: str,
    target_date_utc7: str,
    event_key: str,
    status: str,
    raw_text: str = "",
    notes: str = "",
    message_id: Optional[str] = None
) -> Dict[str, Any]:
    """
    Atomically updates, cancels, or replaces an LOA record for a specific member, date, and event (B09-F02, B09-F03).
    Guarantees:
      - Validates member identity, target date, and canonical event key.
      - Restricts updates to that specific event on that specific date.
      - If status == 'CANCEL', deactivates or narrows matching active LOA records for that event.
      - If status != 'CANCEL', narrows/deactivates prior active records for that event and inserts
        the new event-specific record.
      - Cancellation and replacement occur atomically inside a single SQLite transaction.
      - If insertion fails, rollback ensures prior valid records are not left deactivated.
      - Preserves LOAs belonging to other events on the same date.
    """
    init_attendance_tables()
    uid = str(user_id).strip()
    ign_clean = (ign or "").strip()
    date_clean = (target_date_utc7 or "").strip()
    ev_clean = (event_key or "").strip().upper()
    status_upper = (status or "").strip().upper()

    if not uid:
        raise ValueError("replace_event_loa requires a valid non-empty user_id")
    if not ign_clean:
        raise ValueError("replace_event_loa requires a valid non-empty ign")
    if not date_clean:
        raise ValueError("replace_event_loa requires a valid non-empty target_date_utc7")
    if not ev_clean:
        raise ValueError("replace_event_loa requires a valid non-empty event_key")
    if not status_upper:
        raise ValueError("replace_event_loa requires a valid non-empty status")

    with transaction() as cur:
        # 1. Fetch active records for this member on this target date
        if uid == "manual_sheet":
            cur.execute(
                "SELECT id, affected_events FROM attendance_loas WHERE LOWER(ign) = LOWER(?) AND target_date_utc7 = ? AND is_active = 1;",
                (ign_clean, date_clean)
            )
        else:
            cur.execute(
                "SELECT id, affected_events FROM attendance_loas WHERE user_id = ? AND target_date_utc7 = ? AND is_active = 1;",
                (uid, date_clean)
            )
        existing_rows = cur.fetchall() or []

        for row in existing_rows:
            r_dict = dict(row)
            try:
                evs = json.loads(r_dict.get("affected_events") or "[]")
                if not isinstance(evs, list):
                    evs = [str(evs)]
            except Exception:
                evs = [str(r_dict.get("affected_events") or "ALL")]
            ev_upper = [str(e).strip().upper() for e in evs if e]

            # If ev_clean or ALL is in this record
            if ev_clean in ev_upper or "ALL" in ev_upper:
                remaining = [e for e in ev_upper if e != ev_clean and e != "ALL"]
                if not remaining:
                    cur.execute("UPDATE attendance_loas SET is_active = 0 WHERE id = ?;", (r_dict["id"],))
                else:
                    cur.execute(
                        "UPDATE attendance_loas SET affected_events = ? WHERE id = ?;",
                        (json.dumps(remaining), r_dict["id"])
                    )

        # 2. If status is CANCEL, leave is removed for this event
        if status_upper == "CANCEL":
            return {
                "user_id": uid,
                "ign": ign_clean,
                "status": "CANCEL",
                "affected_events": [ev_clean],
                "target_date_utc7": date_clean,
                "cancelled": True,
                "is_active": 0
            }

        # 3. Otherwise, insert/upsert the event-specific record
        msg_id = message_id or f"desk_{uid}_{ign_clean}_{date_clean}_{ev_clean}"
        events_json = json.dumps([ev_clean])
        cur.execute(
            """
            INSERT INTO attendance_loas (
                message_id, user_id, ign, status, affected_events, target_date_utc7, raw_text, notes, is_active
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
            ON CONFLICT(message_id) DO UPDATE SET
                user_id = excluded.user_id,
                ign = excluded.ign,
                status = excluded.status,
                affected_events = excluded.affected_events,
                target_date_utc7 = excluded.target_date_utc7,
                raw_text = excluded.raw_text,
                notes = excluded.notes,
                is_active = 1;
            """,
            (msg_id, uid, ign_clean, status_upper, events_json, date_clean, raw_text, notes)
        )
        return {
            "message_id": msg_id,
            "user_id": uid,
            "ign": ign_clean,
            "status": status_upper,
            "affected_events": [ev_clean],
            "target_date_utc7": date_clean,
            "raw_text": raw_text,
            "notes": notes,
            "is_active": 1
        }


def cancel_user_loas(
    user_id: str,
    target_date_utc7: Optional[str] = None,
    event_keys: Optional[List[str]] = None,
) -> int:
    """
    Sets active LOAs to inactive when a member posts disregard or attends.
    When event_keys is provided, only strips/cancels those events and preserves
    any non-matching same-day LOAs (B07-F07).
    """
    init_attendance_tables()
    uid = str(user_id).strip()
    if not event_keys:
        if target_date_utc7:
            query = "UPDATE attendance_loas SET is_active = 0 WHERE user_id = ? AND target_date_utc7 = ? AND is_active = 1;"
            return int(execute_mutation(query, (uid, target_date_utc7), return_rowcount=True))
        else:
            query = "UPDATE attendance_loas SET is_active = 0 WHERE user_id = ? AND is_active = 1;"
            return int(execute_mutation(query, (uid,), return_rowcount=True))

    target_ev_set = {str(e).strip().upper() for e in event_keys if e}
    if target_date_utc7:
        select_q = "SELECT id, affected_events FROM attendance_loas WHERE user_id = ? AND target_date_utc7 = ? AND is_active = 1;"
        rows = execute_query(select_q, (uid, target_date_utc7), fetch_all=True) or []
    else:
        select_q = "SELECT id, affected_events FROM attendance_loas WHERE user_id = ? AND is_active = 1;"
        rows = execute_query(select_q, (uid,), fetch_all=True) or []

    affected_count = 0
    for r in rows:
        try:
            evs = json.loads(r["affected_events"]) if r.get("affected_events") else ["ALL"]
        except Exception:
            evs = ["ALL"]
        ev_upper = [str(e).strip().upper() for e in evs if e]
        # If the LOA is purely within target_ev_set (or is "ALL"), cancel or narrow it
        remaining = [e for e in ev_upper if e not in target_ev_set and e != "ALL"]
        if not remaining and any(e in target_ev_set or e == "ALL" for e in ev_upper):
            execute_query("UPDATE attendance_loas SET is_active = 0 WHERE id = ?;", (r["id"],), commit=True)
            affected_count += 1
        elif len(remaining) < len(ev_upper):
            execute_query(
                "UPDATE attendance_loas SET affected_events = ? WHERE id = ?;",
                (json.dumps(remaining), r["id"]),
                commit=True,
            )
            affected_count += 1
    return affected_count


def cancel_member_loa_by_ign(
    ign: str,
    target_date_utc7: Optional[str] = None,
    event_keys: Optional[List[str]] = None,
) -> int:
    """
    Sets active LOAs to inactive by IGN when marked Present on the sheet.
    When event_keys is provided (e.g. Guild League events), only strips/cancels those
    events and preserves any non-matching same-day LOAs (such as SIEGE or MIRROR_WORLD) (B05-F10).
    """
    init_attendance_tables()
    ign_clean = ign.strip()
    if not event_keys:
        if target_date_utc7:
            query = "UPDATE attendance_loas SET is_active = 0 WHERE LOWER(ign) = LOWER(?) AND target_date_utc7 = ? AND is_active = 1;"
            return int(execute_mutation(query, (ign_clean, target_date_utc7), return_rowcount=True))
        else:
            query = "UPDATE attendance_loas SET is_active = 0 WHERE LOWER(ign) = LOWER(?) AND is_active = 1;"
            return int(execute_mutation(query, (ign_clean,), return_rowcount=True))

    target_ev_set = {str(e).strip().upper() for e in event_keys if e}
    if target_date_utc7:
        select_q = "SELECT id, affected_events FROM attendance_loas WHERE LOWER(ign) = LOWER(?) AND target_date_utc7 = ? AND is_active = 1;"
        rows = execute_query(select_q, (ign_clean, target_date_utc7), fetch_all=True) or []
    else:
        select_q = "SELECT id, affected_events FROM attendance_loas WHERE LOWER(ign) = LOWER(?) AND is_active = 1;"
        rows = execute_query(select_q, (ign_clean,), fetch_all=True) or []

    affected_count = 0
    for r in rows:
        try:
            evs = json.loads(r["affected_events"]) if r.get("affected_events") else ["ALL"]
        except Exception:
            evs = ["ALL"]
        ev_upper = [str(e).strip().upper() for e in evs if e]
        # If the LOA is purely within target_ev_set (or is a sheet-originated "ALL" for GL), cancel or narrow it
        remaining = [e for e in ev_upper if e not in target_ev_set and e != "ALL"]
        if not remaining and any(e in target_ev_set or e == "ALL" for e in ev_upper):
            execute_mutation("UPDATE attendance_loas SET is_active = 0 WHERE id = ?;", (r["id"],))
            affected_count += 1
        elif len(remaining) < len(ev_upper):
            execute_mutation(
                "UPDATE attendance_loas SET affected_events = ? WHERE id = ?;",
                (json.dumps(remaining), r["id"]),
            )
            affected_count += 1
    return affected_count


def get_user_active_loas(user_id: str, target_date_utc7: Optional[str] = None) -> List[Dict]:
    """Retrieves active LOAs for a specific user ID, optionally filtered by target date."""
    init_attendance_tables()
    if target_date_utc7:
        query = """
        SELECT id, message_id, user_id, ign, status, affected_events, target_date_utc7, raw_text, notes, created_at
        FROM attendance_loas
        WHERE user_id = ? AND target_date_utc7 = ? AND is_active = 1;
        """
        rows = execute_query(query, (str(user_id), target_date_utc7), fetch_all=True)
    else:
        query = """
        SELECT id, message_id, user_id, ign, status, affected_events, target_date_utc7, raw_text, notes, created_at
        FROM attendance_loas
        WHERE user_id = ? AND is_active = 1;
        """
        rows = execute_query(query, (str(user_id),), fetch_all=True)
    res = []
    for r in rows or []:
        item = dict(r)
        try:
            item["affected_events"] = json.loads(item.get("affected_events") or "[]")
        except Exception:
            item["affected_events"] = [item.get("affected_events")]
        res.append(item)
    return res


def get_active_loas_for_date(target_date_utc7: str) -> List[Dict]:
    """Returns all active LOAs for a given game date (UTC+7)."""
    init_attendance_tables()
    query = """
    SELECT id, message_id, user_id, ign, status, affected_events, target_date_utc7, raw_text, notes, created_at
    FROM attendance_loas
    WHERE target_date_utc7 = ? AND is_active = 1;
    """
    rows = execute_query(query, (target_date_utc7,), fetch_all=True)
    res = []
    for r in rows or []:
        item = dict(r)
        try:
            item["affected_events"] = json.loads(item.get("affected_events") or "[]")
        except Exception:
            item["affected_events"] = [item.get("affected_events")]
        res.append(item)
    return res


def get_member_loa(ign: str, target_date_utc7: str, event_name: str = "") -> Optional[Dict]:
    """
    Finds if a member has an active LOA on target_date_utc7 matching the event.
    Filters by event_name in SQL and evaluates all active rows on that date in descending ID order
    so a newer LOA for a different event never hides an older active LOA for `event_name` (B03-F07).
    """
    init_attendance_tables()
    clean_ign = (ign or "").strip()
    norm_ev = (event_name or "").strip().upper().replace(" ", "_")

    if norm_ev:
        query = """
        SELECT id, message_id, user_id, ign, status, affected_events, target_date_utc7, raw_text, notes
        FROM attendance_loas
        WHERE LOWER(TRIM(ign)) = LOWER(TRIM(?))
          AND target_date_utc7 = ?
          AND is_active = 1
          AND (
              UPPER(affected_events) LIKE '%ALL%'
              OR UPPER(REPLACE(affected_events, ' ', '_')) LIKE '%' || ? || '%'
              OR ? LIKE '%' || UPPER(REPLACE(TRIM(affected_events, '[]"'' '), ' ', '_')) || '%'
          )
        ORDER BY id DESC;
        """
        rows = execute_query(query, (clean_ign, target_date_utc7, norm_ev, norm_ev), fetch_all=True) or []
    else:
        query = """
        SELECT id, message_id, user_id, ign, status, affected_events, target_date_utc7, raw_text, notes
        FROM attendance_loas
        WHERE LOWER(TRIM(ign)) = LOWER(TRIM(?)) AND target_date_utc7 = ? AND is_active = 1
        ORDER BY id DESC;
        """
        rows = execute_query(query, (clean_ign, target_date_utc7), fetch_all=True) or []

    for row in rows:
        loa = dict(row)
        try:
            events = json.loads(loa.get("affected_events") or "[]")
            if not isinstance(events, list):
                events = [str(events)]
        except Exception:
            events = [str(loa.get("affected_events") or "")]

        clean_events = [str(e).strip() for e in events if e is not None and str(e).strip()]
        loa["affected_events"] = clean_events

        if not norm_ev or not clean_events:
            return loa

        upper_events = [e.upper().replace(" ", "_") for e in clean_events]
        if "ALL" in upper_events:
            return loa

        if any(ev in norm_ev or norm_ev in ev for ev in upper_events):
            return loa

    return None


def record_loa_bot_message(message_id: str, channel_id: str, event_date: str):
    """Tracks a bot confirmation/prompt message for lifecycle cleanup."""
    init_attendance_tables()
    query = """
    INSERT OR REPLACE INTO attendance_bot_messages (message_id, channel_id, event_date)
    VALUES (?, ?, ?);
    """
    execute_query(query, (str(message_id), str(channel_id), event_date), commit=True)


def get_expired_loa_bot_messages(current_date_utc7: str) -> List[Dict]:
    """Retrieves all bot messages whose event date has passed."""
    init_attendance_tables()
    query = """
    SELECT message_id, channel_id, event_date
    FROM attendance_bot_messages
    WHERE event_date < ?;
    """
    rows = execute_query(query, (current_date_utc7,), fetch_all=True)
    return [dict(r) for r in rows] if rows else []


def delete_loa_bot_message(message_id: str):
    """Deletes a tracked bot message record after channel pruning."""
    init_attendance_tables()
    query = "DELETE FROM attendance_bot_messages WHERE message_id = ?;"
    execute_query(query, (str(message_id),), commit=True)


# --- VC Pilot Attendance Mappings ---

def init_vc_pilot_tables(force: bool = False):
    """Initializes vc_pilot_mappings cache table once per database path (supports many-to-many)."""
    db_path = get_sqlite_db_path()
    if not force and db_path in _VC_PILOT_INIT_PATHS:
        return
    create_table_sql = """
    CREATE TABLE IF NOT EXISTS vc_pilot_mappings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        pilot_user_id INTEGER NOT NULL,
        pilot_name TEXT NOT NULL,
        member_user_id INTEGER NOT NULL,
        member_name TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(guild_id, pilot_user_id, member_user_id)
    );
    """
    execute_query(create_table_sql, commit=True)

    # Migrate legacy 1:1 UNIQUE(guild_id, pilot_user_id) schema if present
    ddl_row = execute_query(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='vc_pilot_mappings';",
        fetch_one=True,
    )
    ddl_raw = ""
    if ddl_row:
        ddl_raw = ddl_row["sql"] if hasattr(ddl_row, "keys") else ddl_row[0]
    ddl_sql = (ddl_raw or "").lower().replace(" ", "")
    if "unique(guild_id,pilot_user_id)" in ddl_sql and "unique(guild_id,pilot_user_id,member_user_id)" not in ddl_sql:
        execute_query(
            """
            CREATE TABLE IF NOT EXISTS vc_pilot_mappings_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                pilot_user_id INTEGER NOT NULL,
                pilot_name TEXT NOT NULL,
                member_user_id INTEGER NOT NULL,
                member_name TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(guild_id, pilot_user_id, member_user_id)
            );
            """,
            commit=True,
        )
        execute_query(
            """
            INSERT OR IGNORE INTO vc_pilot_mappings_new
                (id, guild_id, pilot_user_id, pilot_name, member_user_id, member_name, created_at)
            SELECT id, guild_id, pilot_user_id, pilot_name, member_user_id, member_name, created_at
            FROM vc_pilot_mappings;
            """,
            commit=True,
        )
        execute_query("DROP TABLE vc_pilot_mappings;", commit=True)
        execute_query("ALTER TABLE vc_pilot_mappings_new RENAME TO vc_pilot_mappings;", commit=True)

    execute_query("CREATE INDEX IF NOT EXISTS idx_vc_pilot_guild ON vc_pilot_mappings (guild_id);", commit=True)
    _VC_PILOT_INIT_PATHS.add(db_path)


def add_pilot_mapping(guild_id: int, pilot_user_id: int, pilot_name: str, member_user_id: int, member_name: str) -> bool:
    """Links a pilot Discord user to a member Discord user in SQLite cache."""
    init_vc_pilot_tables()
    query = """
    INSERT INTO vc_pilot_mappings (guild_id, pilot_user_id, pilot_name, member_user_id, member_name)
    VALUES (?, ?, ?, ?, ?)
    ON CONFLICT(guild_id, pilot_user_id, member_user_id) DO UPDATE SET
        pilot_name = excluded.pilot_name,
        member_name = excluded.member_name;
    """
    execute_query(query, (guild_id, pilot_user_id, pilot_name, member_user_id, member_name), commit=True)
    return True


def remove_pilot_mapping(guild_id: int, pilot_user_id: int, member_user_id: Optional[int] = None) -> bool:
    """Removes a pilot mapping (or all mappings for pilot_user_id if member_user_id is None)."""
    init_vc_pilot_tables()
    if member_user_id is not None:
        query = "DELETE FROM vc_pilot_mappings WHERE guild_id = ? AND pilot_user_id = ? AND member_user_id = ?;"
        execute_query(query, (guild_id, pilot_user_id, member_user_id), commit=True)
    else:
        query = "DELETE FROM vc_pilot_mappings WHERE guild_id = ? AND pilot_user_id = ?;"
        execute_query(query, (guild_id, pilot_user_id), commit=True)
    return True


def replace_pilot_mappings_cache(guild_id: int, mappings: List[Dict[str, Any]]) -> bool:
    """Refreshes the local SQLite vc_pilot_mappings cache for a guild from Supabase SSOT."""
    init_vc_pilot_tables()
    execute_query("DELETE FROM vc_pilot_mappings WHERE guild_id = ?;", (guild_id,), commit=True)
    for m in mappings:
        execute_query(
            """
            INSERT INTO vc_pilot_mappings (guild_id, pilot_user_id, pilot_name, member_user_id, member_name)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, pilot_user_id, member_user_id) DO UPDATE SET
                pilot_name = excluded.pilot_name,
                member_name = excluded.member_name;
            """,
            (
                guild_id,
                int(m["pilot_user_id"]),
                str(m.get("pilot_name") or m["pilot_user_id"]),
                int(m["member_user_id"]),
                str(m.get("member_name") or m["member_user_id"]),
            ),
            commit=True,
        )
    return True


def get_pilot_mappings(guild_id: int) -> List[Dict]:
    """Retrieves all pilot mappings for a guild from SQLite cache."""
    init_vc_pilot_tables()
    query = "SELECT * FROM vc_pilot_mappings WHERE guild_id = ? ORDER BY member_name ASC;"
    rows = execute_query(query, (guild_id,), fetch_all=True)
    return [dict(r) for r in rows] if rows else []


# --- Event-Bound Interactive Attendance Signup Panels & Registrations (B07-F01, B07-F02, B07-F03) ---

def register_attendance_signup_panel(
    event_key: str,
    discord_guild_id: Union[int, str],
    event_title: str,
    sheet_tab: str,
    pg_event_id: Optional[str] = None,
    channel_id: Optional[Union[int, str]] = None,
    message_id: Optional[Union[int, str]] = None,
    event_date_utc7: Optional[str] = None,
    start_time: str = "",
    close_time: str = "",
) -> Dict[str, Any]:
    """Registers or updates a concrete event-bound signup panel inside an atomic SQLite transaction."""
    init_attendance_tables()
    ek = str(event_key or "").strip()
    gid = str(discord_guild_id if discord_guild_id is not None else "").strip()
    if not ek or not gid:
        raise ValueError("event_key and discord_guild_id are required to register an attendance panel.")

    with transaction() as cur:
        cur.execute(
            """
            INSERT INTO attendance_signup_panels (
                event_key, pg_event_id, discord_guild_id, channel_id, message_id,
                event_title, sheet_tab, event_date_utc7, start_time, close_time, is_closed
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            ON CONFLICT(event_key) DO UPDATE SET
                pg_event_id = COALESCE(excluded.pg_event_id, attendance_signup_panels.pg_event_id),
                channel_id = COALESCE(excluded.channel_id, attendance_signup_panels.channel_id),
                message_id = COALESCE(excluded.message_id, attendance_signup_panels.message_id),
                event_date_utc7 = COALESCE(excluded.event_date_utc7, attendance_signup_panels.event_date_utc7),
                start_time = excluded.start_time,
                close_time = excluded.close_time;
            """,
            (
                ek,
                str(pg_event_id).strip() if pg_event_id else None,
                gid,
                str(channel_id) if channel_id is not None else None,
                str(message_id) if message_id is not None else None,
                str(event_title or "").strip(),
                str(sheet_tab or "").strip(),
                str(event_date_utc7).strip() if event_date_utc7 else None,
                str(start_time or ""),
                str(close_time or ""),
            ),
        )
    return get_attendance_signup_panel(ek) or {}


def get_attendance_signup_panel(event_key: str) -> Optional[Dict[str, Any]]:
    """Fetches a registered attendance signup panel by its bound event_key."""
    init_attendance_tables()
    row = execute_query(
        "SELECT * FROM attendance_signup_panels WHERE event_key = ?;",
        (str(event_key or "").strip(),),
        fetch_one=True,
    )
    return dict(row) if row else None


def get_open_attendance_signup_panels() -> List[Dict[str, Any]]:
    """Fetches all open attendance signup panels from SQLite (B07-F21)."""
    init_attendance_tables()
    rows = execute_query(
        "SELECT * FROM attendance_signup_panels WHERE is_closed = 0 ORDER BY created_at DESC;",
        fetch_all=True,
    ) or []
    return [dict(r) for r in rows]


def close_attendance_signup_panel(
    event_key: str,
    discord_guild_id: Optional[Union[int, str]] = None,
) -> bool:
    """Marks a bound attendance signup panel as closed inside an atomic transaction."""
    init_attendance_tables()
    ek = str(event_key or "").strip()
    if not ek:
        return False
    with transaction() as cur:
        if discord_guild_id is not None:
            cur.execute(
                "UPDATE attendance_signup_panels SET is_closed = 1 WHERE event_key = ? AND discord_guild_id = ?;",
                (ek, str(discord_guild_id).strip()),
            )
        else:
            cur.execute(
                "UPDATE attendance_signup_panels SET is_closed = 1 WHERE event_key = ?;",
                (ek,),
            )
        return (cur.rowcount or 0) > 0


def record_attendance_event_signup(
    event_key: str,
    discord_guild_id: Union[int, str],
    user_id: Union[int, str],
    ign: str,
    status: str,
    pg_status: str,
    penalty: int,
    expected_seq: Optional[int] = None,
    version_seq: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Atomically records an event-scoped signup inside a SQLite transaction.
    Enforces:
    - Bound event_key existence (rejects deleted/unbound events)
    - Strict discord_guild_id match (prevents cross-guild mutations)
    - Open panel state (rejects transitions on closed panels)
    - Monotonic version_seq conditional updates (prevents stale out-of-order overwrites)
    - Idempotent duplicate suppression (prevents redundant writes for identical active status)
    """
    if expected_seq is None and version_seq is not None:
        expected_seq = version_seq
    init_attendance_tables()
    ek = str(event_key or "").strip()
    gid = str(discord_guild_id if discord_guild_id is not None else "").strip()
    uid = str(user_id if user_id is not None else "").strip()
    clean_ign = str(ign or "").strip()
    clean_status = str(status or "").strip().upper()
    clean_pg_status = str(pg_status or "").strip()

    if not ek or not gid or not uid or not clean_ign or not clean_status or not clean_pg_status:
        raise ValueError("Missing required event signup binding parameters.")

    with transaction() as cur:
        cur.execute(
            "SELECT discord_guild_id, is_closed FROM attendance_signup_panels WHERE event_key = ?;",
            (ek,),
        )
        panel_row = cur.fetchone()
        if not panel_row:
            raise LookupError(f"Bound attendance event panel '{ek}' does not exist.")
        if str(panel_row["discord_guild_id"]) != gid:
            raise PermissionError(
                f"Cross-guild signup rejected for panel '{ek}': expected guild {panel_row['discord_guild_id']}, got {gid}."
            )
        if int(panel_row["is_closed"] or 0) != 0:
            raise RuntimeError(f"Attendance event panel '{ek}' is already closed.")

        cur.execute(
            "SELECT status, ign, version_seq FROM attendance_event_signups WHERE event_key = ? AND user_id = ?;",
            (ek, uid),
        )
        existing = cur.fetchone()
        if existing:
            cur_seq = int(existing["version_seq"] or 0)
            if expected_seq is not None and int(expected_seq) <= cur_seq:
                return {
                    "applied": False,
                    "stale": True,
                    "duplicate": False,
                    "seq": cur_seq,
                    "status": str(existing["status"]),
                }
            if str(existing["status"]) == clean_status and str(existing["ign"]) == clean_ign:
                return {
                    "applied": False,
                    "stale": False,
                    "duplicate": True,
                    "seq": cur_seq,
                    "status": clean_status,
                }
            next_seq = int(expected_seq) if expected_seq is not None else (cur_seq + 1)
        else:
            if expected_seq is not None and int(expected_seq) <= 0:
                raise ValueError("expected_seq must be a positive integer.")
            next_seq = int(expected_seq) if expected_seq is not None else 1

        cur.execute(
            """
            INSERT INTO attendance_event_signups (
                event_key, discord_guild_id, user_id, ign, status, pg_status, penalty, version_seq, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(event_key, user_id) DO UPDATE SET
                ign = excluded.ign,
                status = excluded.status,
                pg_status = excluded.pg_status,
                penalty = excluded.penalty,
                version_seq = excluded.version_seq,
                updated_at = CURRENT_TIMESTAMP
            WHERE attendance_event_signups.version_seq < excluded.version_seq
              AND attendance_event_signups.discord_guild_id = excluded.discord_guild_id;
            """,
            (ek, gid, uid, clean_ign, clean_status, clean_pg_status, int(penalty), next_seq),
        )
        if (cur.rowcount or 0) == 0:
            return {
                "applied": False,
                "stale": True,
                "duplicate": False,
                "seq": next_seq,
                "status": clean_status,
            }

        return {
            "applied": True,
            "stale": False,
            "duplicate": False,
            "seq": next_seq,
            "status": clean_status,
        }


def get_attendance_event_signups(event_key: str) -> List[Dict[str, Any]]:
    """Returns all recorded signups strictly scoped to the specified event_key."""
    init_attendance_tables()
    rows = execute_query(
        "SELECT * FROM attendance_event_signups WHERE event_key = ? ORDER BY ign ASC;",
        (str(event_key or "").strip(),),
        fetch_all=True,
    )
    return [dict(r) for r in rows] if rows else []
