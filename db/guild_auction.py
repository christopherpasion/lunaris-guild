import json
import logging
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Optional, Tuple, Any
from db.connection import execute_query, transaction, _add_column_if_missing

logger = logging.getLogger("Database.GuildAuction")


def init_auction_tables():
    """Initializes the guild auction requests database table and indexes."""
    create_sql = """
    CREATE TABLE IF NOT EXISTS auction_requests (
        request_id TEXT PRIMARY KEY,
        message_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        ign TEXT NOT NULL,
        team TEXT DEFAULT '',
        category TEXT NOT NULL,
        item TEXT NOT NULL,
        canonical_item TEXT DEFAULT '',
        unit_label TEXT NOT NULL,
        qty_total INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'Pending',
        message_link TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        sheet_synced INTEGER DEFAULT 0
    );
    """
    with transaction() as cursor:
        cursor.execute(create_sql)
        _add_column_if_missing(cursor, "auction_requests", "canonical_item TEXT DEFAULT ''")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_auction_msg ON auction_requests (message_id);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_auction_user_status ON auction_requests (user_id, status);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_auction_synced ON auction_requests (sheet_synced);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_auction_canonical ON auction_requests (canonical_item, status);")
    logger.info("Initialized auction_requests database table.")


def get_pending_units_count(user_id: int, ign: Optional[str] = None) -> int:
    """Returns the count of active pending auction units for a user (abuse guard)."""
    uid = int(user_id or 0)
    clean_ign = (ign or "").strip()
    if uid > 0 and clean_ign:
        row = execute_query(
            """
            SELECT COUNT(1) as cnt
            FROM auction_requests
            WHERE (user_id = ? OR (user_id <= 0 AND LOWER(TRIM(ign)) = LOWER(TRIM(?))))
              AND status = 'Pending'
            """,
            (uid, clean_ign),
            fetch_one=True,
        )
    elif uid > 0:
        row = execute_query(
            "SELECT COUNT(1) as cnt FROM auction_requests WHERE user_id = ? AND status = 'Pending'",
            (uid,),
            fetch_one=True,
        )
    elif clean_ign:
        row = execute_query(
            "SELECT COUNT(1) as cnt FROM auction_requests WHERE LOWER(TRIM(ign)) = LOWER(TRIM(?)) AND status = 'Pending'",
            (clean_ign,),
            fetch_one=True,
        )
    else:
        return 0
    if not row:
        return 0
    return row.get("cnt", 0) if isinstance(row, dict) else row[0]


def get_auction_requests_by_message_id(message_id: int) -> List[Dict[str, Any]]:
    """Retrieves all auction unit records associated with a specific Discord message."""
    rows = execute_query(
        "SELECT * FROM auction_requests WHERE message_id = ? ORDER BY request_id ASC",
        (message_id,),
        fetch_all=True,
    )
    return [dict(r) for r in rows] if rows else []


def get_auction_request_by_id(request_id: str) -> Optional[Dict[str, Any]]:
    """Retrieves a single auction unit by its unique request_id."""
    row = execute_query(
        "SELECT * FROM auction_requests WHERE request_id = ?",
        (request_id,),
        fetch_one=True,
    )
    return dict(row) if row else None


def normalize_utc_timestamp(ts: Any, fallback: Optional[str] = None) -> str:
    """
    Normalizes a datetime object or ISO-8601 / SQLite timestamp string into the
    canonical sortable UTC format '%Y-%m-%d %H:%M:%S'.
    """
    default_val = fallback or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    if ts is None:
        return default_val

    if isinstance(ts, datetime):
        dt_utc = ts.astimezone(timezone.utc) if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
        return dt_utc.strftime("%Y-%m-%d %H:%M:%S")

    raw = str(ts).strip()
    if not raw:
        return default_val

    try:
        iso_candidate = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
        dt_parsed = datetime.fromisoformat(iso_candidate)
        dt_utc = (
            dt_parsed.astimezone(timezone.utc)
            if dt_parsed.tzinfo is not None
            else dt_parsed.replace(tzinfo=timezone.utc)
        )
        return dt_utc.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        pass

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%m/%d/%Y %H:%M:%S"):
        try:
            dt_parsed = datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
            return dt_parsed.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue

    return raw


def _upsert_auction_units_in_cursor(cursor: Any, units: List[Dict[str, Any]], now: str) -> None:
    """
    Inserts or updates auction request units inside an active transaction cursor.
    Protects already-'Awarded' units from ever being overwritten back to 'Pending'.
    """
    if not units:
        return
    params = [
        (
            u["request_id"],
            u["message_id"],
            u["user_id"],
            u["ign"],
            u.get("team", ""),
            u["category"],
            u["item"],
            u.get("canonical_item") or u.get("item", ""),
            u["unit_label"],
            u["qty_total"],
            u.get("status", "Pending"),
            u["message_link"],
            normalize_utc_timestamp(u.get("created_at"), fallback=now),
            normalize_utc_timestamp(u.get("updated_at"), fallback=now),
            u.get("sheet_synced", 0),
        )
        for u in units
    ]
    cursor.executemany(
        """
        INSERT INTO auction_requests (
            request_id, message_id, user_id, ign, team, category, item, canonical_item,
            unit_label, qty_total, status, message_link, created_at, updated_at, sheet_synced
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(request_id) DO UPDATE SET
            message_id = excluded.message_id,
            user_id = excluded.user_id,
            ign = excluded.ign,
            team = excluded.team,
            category = excluded.category,
            item = excluded.item,
            canonical_item = excluded.canonical_item,
            unit_label = excluded.unit_label,
            qty_total = excluded.qty_total,
            status = excluded.status,
            message_link = excluded.message_link,
            created_at = excluded.created_at,
            updated_at = excluded.updated_at,
            sheet_synced = excluded.sheet_synced
        WHERE auction_requests.status != 'Awarded'
        """,
        params,
    )


def save_auction_request_units(units: List[Dict[str, Any]]) -> bool:
    """Inserts or updates a list of auction unit records atomically in a single transaction."""
    if not units:
        return True
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        _upsert_auction_units_in_cursor(cursor, units, now)
    return True


def _resolve_discord_user_id_by_ign_in_cursor(cursor: Any, ign: str) -> int:
    """Attempts to resolve a positive Discord user_id for a web bidder IGN from local tables."""
    clean_ign = (ign or "").strip()
    if not clean_ign:
        return 0
    try:
        cursor.execute(
            """
            SELECT user_id FROM member_profiles
            WHERE (LOWER(TRIM(ign)) = LOWER(TRIM(?)) OR LOWER(TRIM(COALESCE(previous_ign, ''))) = LOWER(TRIM(?)))
              AND user_id > 0
            ORDER BY CASE WHEN LOWER(TRIM(ign)) = LOWER(TRIM(?)) THEN 0 ELSE 1 END,
                     updated_at DESC
            LIMIT 1
            """,
            (clean_ign, clean_ign, clean_ign),
        )
        row = cursor.fetchone()
        if row and row["user_id"] and int(row["user_id"]) > 0:
            return int(row["user_id"])
    except Exception:
        try:
            cursor.execute(
                """
                SELECT user_id FROM member_profiles
                WHERE LOWER(TRIM(ign)) = LOWER(TRIM(?)) AND user_id > 0
                LIMIT 1
                """,
                (clean_ign,),
            )
            row = cursor.fetchone()
            if row and row["user_id"] and int(row["user_id"]) > 0:
                return int(row["user_id"])
        except Exception:
            pass

    try:
        cursor.execute(
            """
            SELECT user_id FROM applications
            WHERE LOWER(TRIM(ign)) = LOWER(TRIM(?)) AND user_id > 0
            ORDER BY CASE WHEN LOWER(status) = 'approved' THEN 0 ELSE 1 END,
                     id DESC
            LIMIT 1
            """,
            (clean_ign,),
        )
        row = cursor.fetchone()
        if row and row["user_id"] and int(row["user_id"]) > 0:
            return int(row["user_id"])
    except Exception:
        pass

    return 0


def insert_web_auction_requests_if_missing(units: List[Dict[str, Any]]) -> int:
    """
    Inserts web-originated auction requests into local SQLite table if not already present
    (with sheet_synced = 0 by default so they are exported to Google Sheets), and reconciles
    newer remote status/timestamp updates without overwriting newer or unsynced local state.
    """
    if not units:
        return 0
    inserted = 0
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        for u in units:
            req_id = u.get("request_id")
            if not req_id:
                continue
            unit_label = u.get("unit_label", "1/1")
            qty_total = 1
            if "/" in unit_label:
                try:
                    qty_total = int(unit_label.split("/")[1])
                except (ValueError, IndexError):
                    qty_total = 1

            ign_val = (u.get("ign") or "").strip()
            raw_uid = u.get("user_id")
            resolved_uid = 0
            if raw_uid is not None:
                try:
                    if int(raw_uid) > 0:
                        resolved_uid = int(raw_uid)
                except (ValueError, TypeError):
                    resolved_uid = 0
            if resolved_uid <= 0 and ign_val:
                resolved_uid = _resolve_discord_user_id_by_ign_in_cursor(cursor, ign_val)

            raw_msg_id = u.get("message_id")
            try:
                msg_id = int(raw_msg_id) if raw_msg_id is not None else 0
            except (ValueError, TypeError):
                msg_id = 0

            created_utc = normalize_utc_timestamp(u.get("created_at"), fallback=now)
            updated_utc = normalize_utc_timestamp(u.get("updated_at"), fallback=created_utc)
            synced_flag = int(u.get("sheet_synced", 0))
            remote_status = (u.get("status") or "Pending").strip() or "Pending"
            canonical_val = u.get("canonical_item") or u.get("item", "")

            cursor.execute(
                "SELECT * FROM auction_requests WHERE request_id = ?",
                (req_id,),
            )
            existing_row = cursor.fetchone()

            if not existing_row:
                cursor.execute(
                    """
                    INSERT OR IGNORE INTO auction_requests (
                        request_id, message_id, user_id, ign, team, category,
                        item, canonical_item, unit_label, qty_total, status,
                        message_link, created_at, updated_at, sheet_synced
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        req_id,
                        msg_id,
                        resolved_uid,
                        ign_val,
                        u.get("team", ""),
                        u.get("category", "Gear"),
                        u.get("item", ""),
                        canonical_val,
                        unit_label,
                        qty_total,
                        remote_status,
                        u.get("message_link", ""),
                        created_utc,
                        updated_utc,
                        synced_flag,
                    ),
                )
                if cursor.rowcount > 0:
                    inserted += 1
            else:
                existing = dict(existing_row)
                if resolved_uid > 0 and int(existing.get("user_id") or 0) <= 0:
                    cursor.execute(
                        "UPDATE auction_requests SET user_id = ? WHERE request_id = ? AND user_id <= 0",
                        (resolved_uid, req_id),
                    )

                # Reconcile newer remote updates (e.g., web cancellation, web award/rotation, or website IGN rename)
                # only when local SQLite has no unsynced local modification (sheet_synced != 0)
                # and remote updated_at is strictly newer than local updated_at.
                local_updated_utc = normalize_utc_timestamp(existing.get("updated_at"), fallback="")
                local_created_utc = normalize_utc_timestamp(existing.get("created_at"), fallback="")
                local_status = existing.get("status") or "Pending"
                local_ign = (existing.get("ign") or "").strip()

                if (
                    u.get("updated_at")
                    and updated_utc > local_updated_utc
                    and int(existing.get("sheet_synced") or 0) != 0
                ):
                    if local_status == "Awarded" and remote_status != "Awarded":
                        # Never downgrade an already-Awarded local record
                        continue
                    ign_changed = bool(ign_val and ign_val != local_ign)
                    if remote_status != local_status or created_utc != local_created_utc or ign_changed:
                        next_ign = ign_val if ign_val else local_ign
                        cursor.execute(
                            """
                            UPDATE auction_requests
                            SET ign = ?, status = ?, created_at = ?, updated_at = ?, sheet_synced = 0
                            WHERE request_id = ? AND status != 'Awarded'
                            """,
                            (next_ign, remote_status, created_utc, updated_utc, req_id),
                        )
    return inserted


def can_edit_auction_message(message_id: int) -> Tuple[bool, str]:
    """
    Checks whether a message's auction requests can be edited.
    If any unit is already 'Awarded', edits are locked.
    """
    existing = get_auction_requests_by_message_id(message_id)
    if not existing:
        return True, ""
    for r in existing:
        if r.get("status") == "Awarded":
            return False, "This request is locked because one or more units have already been Awarded. Please contact an officer."
    return True, ""


def replace_auction_requests_for_message(message_id: int, new_units: List[Dict[str, Any]]) -> bool:
    """
    Atomically replaces pending units for a message with updated units upon edit.
    Preserves any 'Awarded' units and rolls back the deletion if inserting new_units fails.
    """
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            "DELETE FROM auction_requests WHERE message_id = ? AND status != 'Awarded'",
            (message_id,),
        )
        _upsert_auction_units_in_cursor(cursor, new_units, now)
    return True


def cancel_auction_requests_by_message_id(message_id: int) -> int:
    """
    Cancels pending units for a deleted message.
    Preserves any units that were already marked 'Awarded'.
    Flags cancelled units with sheet_synced = 0 so the sheet reflects cancellation.
    """
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            "UPDATE auction_requests SET status = 'Cancelled', updated_at = ?, sheet_synced = 0 WHERE message_id = ? AND status = 'Pending'",
            (now, message_id),
        )
        return int(cursor.rowcount or 0)


def get_unsynced_auction_requests(limit: int = 50) -> List[Dict[str, Any]]:
    """Returns units that require syncing to Google Sheets."""
    rows = execute_query(
        "SELECT * FROM auction_requests WHERE sheet_synced = 0 ORDER BY created_at ASC LIMIT ?",
        (limit,),
        fetch_all=True,
    )
    return [dict(r) for r in rows] if rows else []


def mark_auction_requests_synced(
    request_ids: List[Any],
    expected_updated_at: Optional[Dict[str, str]] = None,
) -> int:
    """
    Marks specified auction units as synchronized with Google Sheets.
    When an `updated_at` snapshot is supplied (either via dict items in `request_ids`
    or via `expected_updated_at`), only rows whose `updated_at` still matches the
    snapshot are marked `sheet_synced = 1`, preventing stale sync acknowledgments
    from hiding concurrent edits, cancellations, or awards.
    """
    if not request_ids:
        return 0

    updated_count = 0
    with transaction() as cursor:
        for item in request_ids:
            if isinstance(item, dict):
                req_id = item.get("request_id")
                snap_ts = item.get("updated_at")
            else:
                req_id = str(item)
                snap_ts = expected_updated_at.get(req_id) if expected_updated_at else None

            if not req_id:
                continue

            if snap_ts is not None:
                cursor.execute(
                    """
                    UPDATE auction_requests
                    SET sheet_synced = 1
                    WHERE request_id = ? AND updated_at = ? AND sheet_synced = 0
                    """,
                    (req_id, snap_ts),
                )
            else:
                cursor.execute(
                    """
                    UPDATE auction_requests
                    SET sheet_synced = 1
                    WHERE request_id = ? AND sheet_synced = 0
                    """,
                    (req_id,),
                )
            updated_count += int(cursor.rowcount or 0)
    return updated_count


def update_auction_request_status(request_id: str, new_status: str, sheet_synced: Optional[int] = None) -> bool:
    """Updates status for a specific auction request unit (e.g. Awarded, Cancelled, Pending)."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    synced_val = 0 if sheet_synced is None else sheet_synced
    rowcount = execute_query(
        "UPDATE auction_requests SET status = ?, updated_at = ?, sheet_synced = ? WHERE request_id = ?",
        (new_status, now, synced_val, request_id),
        commit=True,
        return_rowcount=True,
    )
    return bool(rowcount and rowcount > 0)


def get_latest_processed_message_id() -> Optional[int]:
    """Returns the highest message ID processed so far for startup catch-up."""
    row = execute_query("SELECT MAX(message_id) as max_id FROM auction_requests", fetch_one=True)
    if not row:
        return None
    val = row.get("max_id") if isinstance(row, dict) else row[0]
    return int(val) if val else None


def normalize_auction_category(category: Optional[str]) -> str:
    """Normalizes category variations (e.g. 'cards' -> 'Card', 'relics' -> 'Relic')."""
    if not category:
        return ""
    cat_lower = category.strip().lower()
    if cat_lower in ("card", "cards"):
        return "Card"
    if cat_lower in ("relic", "relics"):
        return "Relic"
    if cat_lower in ("gear", "gears"):
        return "Gear"
    if cat_lower in ("chest", "chests"):
        return "Chest"
    if cat_lower in ("material", "materials"):
        return "Material"
    return category.strip()


def get_auction_category_priorities() -> Dict[str, List[str]]:
    """Retrieves the dictionary of prioritized IGNs partitioned by category ('Card', 'Relic', 'Gear', 'Chest', 'Material')."""
    row = execute_query(
        "SELECT value FROM guild_settings WHERE key = 'auction_priority_categories'",
        fetch_one=True
    )
    default_res = {"Card": [], "Relic": [], "Gear": [], "Chest": [], "Material": []}
    if not row:
        legacy_list = get_auction_priority_list()
        if legacy_list:
            return {
                "Card": list(legacy_list),
                "Relic": list(legacy_list),
                "Gear": list(legacy_list),
                "Chest": list(legacy_list),
                "Material": list(legacy_list),
            }
        return default_res

    val = row.get("value") if isinstance(row, dict) else row[0]
    try:
        data = json.loads(val)
        if isinstance(data, dict):
            return {
                "Card": [str(x).strip() for x in data.get("Card", []) if str(x).strip()],
                "Relic": [str(x).strip() for x in data.get("Relic", []) if str(x).strip()],
                "Gear": [str(x).strip() for x in data.get("Gear", []) if str(x).strip()],
                "Chest": [str(x).strip() for x in data.get("Chest", []) if str(x).strip()],
                "Material": [str(x).strip() for x in data.get("Material", []) if str(x).strip()],
            }
        return default_res
    except Exception:
        return default_res


def set_auction_category_priorities(priorities: Dict[str, List[str]]):
    """Stores the dictionary of prioritized IGNs partitioned by category in guild_settings."""
    clean = {
        "Card": [str(x).strip() for x in priorities.get("Card", []) if str(x).strip()],
        "Relic": [str(x).strip() for x in priorities.get("Relic", []) if str(x).strip()],
        "Gear": [str(x).strip() for x in priorities.get("Gear", []) if str(x).strip()],
        "Chest": [str(x).strip() for x in priorities.get("Chest", []) if str(x).strip()],
        "Material": [str(x).strip() for x in priorities.get("Material", []) if str(x).strip()],
    }
    val = json.dumps(clean)
    execute_query(
        "INSERT OR REPLACE INTO guild_settings (key, value) VALUES ('auction_priority_categories', ?)",
        (val,),
        commit=True
    )


def _get_priority_map_for_category(category: Optional[str]) -> Dict[str, int]:
    """
    Returns a dict mapping lowercase IGN (and non-colliding previous_ign aliases)
    to priority index (0-based) for a specific category.
    """
    norm_cat = normalize_auction_category(category)
    if not norm_cat:
        return {}
    cat_priorities = get_auction_category_priorities()
    p_list = cat_priorities.get(norm_cat, [])
    prio_map = {ign.lower().strip(): idx for idx, ign in enumerate(p_list) if ign.strip()}
    if not prio_map:
        return prio_map

    try:
        rows = execute_query(
            "SELECT ign, previous_ign FROM member_profiles WHERE ign IS NOT NULL AND TRIM(ign) != ''",
            fetch_all=True,
        ) or []
        active_current_igns = {
            str((r.get("ign") if isinstance(r, dict) else r[0]) or "").strip().lower()
            for r in rows
            if str((r.get("ign") if isinstance(r, dict) else r[0]) or "").strip()
        }
        for r in rows:
            curr = str((r.get("ign") if isinstance(r, dict) else r[0]) or "").strip().lower()
            prev = str((r.get("previous_ign") if isinstance(r, dict) else r[1]) or "").strip().lower()
            if not curr or not prev or curr == prev:
                continue
            # Never propagate priority across a vacated IGN currently held by another member
            if prev in active_current_igns:
                continue
            if curr in prio_map and prev not in prio_map:
                prio_map[prev] = prio_map[curr]
            elif prev in prio_map and curr not in prio_map:
                prio_map[curr] = prio_map[prev]
    except Exception:
        pass

    return prio_map


def get_auction_priority_list() -> List[str]:
    """Retrieves the legacy list of prioritized IGNs for guild auction queues."""
    row = execute_query(
        "SELECT value FROM guild_settings WHERE key = 'auction_priority_list'",
        fetch_one=True
    )
    if not row:
        return []
    val = row.get("value") if isinstance(row, dict) else row[0]
    try:
        data = json.loads(val)
        return [str(x).strip() for x in data if str(x).strip()] if isinstance(data, list) else []
    except Exception:
        return []


def set_auction_priority_list(priority_list: List[str]):
    """Stores the legacy list of prioritized IGNs for guild auction queues."""
    clean = [str(x).strip() for x in priority_list if str(x).strip()]
    val = json.dumps(clean)
    execute_query(
        "INSERT OR REPLACE INTO guild_settings (key, value) VALUES ('auction_priority_list', ?)",
        (val,),
        commit=True
    )
    set_auction_category_priorities({
        "Card": list(clean),
        "Relic": list(clean),
        "Gear": list(clean),
        "Chest": list(clean),
        "Material": list(clean),
    })


def _get_priority_map() -> Dict[str, int]:
    """Returns a dict mapping lowercase IGN to priority index (0-based) across legacy list."""
    p_list = get_auction_priority_list()
    return {ign.lower().strip(): idx for idx, ign in enumerate(p_list) if ign.strip()}


def get_pending_bidding_queue(category: str) -> Dict[str, List[Dict[str, Any]]]:
    """
    Retrieves all pending auction units for a category, grouped by canonical item name,
    ordered with stealth priority first, then chronologically by submission time.
    """
    query = """
    SELECT 
        COALESCE(NULLIF(canonical_item, ''), item) as display_item,
        ign,
        COUNT(request_id) as qty,
        MIN(created_at) as first_requested
    FROM auction_requests
    WHERE status = 'Pending' AND category = ?
    GROUP BY display_item, LOWER(TRIM(ign)), message_id
    ORDER BY display_item COLLATE NOCASE ASC, first_requested ASC
    """
    rows = execute_query(query, (category,), fetch_all=True)
    queue: Dict[str, List[Dict[str, Any]]] = {}
    if not rows:
        return queue

    norm_cat = normalize_auction_category(category)
    priority_map = _get_priority_map_for_category(norm_cat)

    for r in rows:
        row_dict = dict(r)
        item_name = row_dict["display_item"]
        queue.setdefault(item_name, []).append({
            "ign": row_dict["ign"],
            "qty": row_dict["qty"],
            "first_requested": row_dict["first_requested"],
        })

    # Sort bidders within each item by stealth priority (if any), then by first_requested
    if priority_map:
        for item_name, bidders in queue.items():
            bidders.sort(
                key=lambda b: (
                    0 if b["ign"].lower().strip() in priority_map else 1,
                    priority_map.get(b["ign"].lower().strip(), 999999),
                    b["first_requested"]
                )
            )

    return queue


def update_auction_request_canonical_item(request_id: str, canonical_item: str):
    """Updates the canonical_item column for a specific auction request and flags it for re-sync."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    execute_query(
        "UPDATE auction_requests SET canonical_item = ?, updated_at = ?, sheet_synced = 0 WHERE request_id = ?",
        (canonical_item, now, request_id),
        commit=True,
    )


def update_auction_request_item(request_id: str, item: str, canonical_item: str, category: Optional[str] = None):
    """Updates item, canonical_item, and optionally category for an auction request and flags it for re-sync."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    if category:
        execute_query(
            "UPDATE auction_requests SET item = ?, canonical_item = ?, category = ?, updated_at = ?, sheet_synced = 0 WHERE request_id = ?",
            (item, canonical_item, category, now, request_id),
            commit=True,
        )
    else:
        execute_query(
            "UPDATE auction_requests SET item = ?, canonical_item = ?, updated_at = ?, sheet_synced = 0 WHERE request_id = ?",
            (item, canonical_item, now, request_id),
            commit=True,
        )


def get_all_auction_requests() -> List[Dict[str, Any]]:
    """Retrieves all auction request rows for migrations and backfills."""
    rows = execute_query("SELECT * FROM auction_requests ORDER BY rowid ASC", fetch_all=True)
    return [dict(r) for r in rows] if rows else []


def get_user_active_bids(user_id: int, ign: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Retrieves all pending auction units for a user, grouped by message_id and item,
    ordered chronologically by submission time.
    """
    uid = int(user_id or 0)
    clean_ign = (ign or "").strip()
    if uid > 0 and clean_ign:
        query = """
        SELECT 
            MIN(request_id) as request_id,
            message_id,
            user_id,
            ign,
            category,
            COALESCE(NULLIF(canonical_item, ''), item) as display_item,
            COUNT(request_id) as qty,
            message_link,
            MIN(created_at) as created_at
        FROM auction_requests
        WHERE (user_id = ? OR (user_id <= 0 AND LOWER(TRIM(ign)) = LOWER(TRIM(?))))
          AND status = 'Pending'
        GROUP BY message_id, display_item, LOWER(TRIM(ign))
        ORDER BY created_at ASC
        """
        rows = execute_query(query, (uid, clean_ign), fetch_all=True)
    elif uid > 0:
        query = """
        SELECT 
            MIN(request_id) as request_id,
            message_id,
            user_id,
            ign,
            category,
            COALESCE(NULLIF(canonical_item, ''), item) as display_item,
            COUNT(request_id) as qty,
            message_link,
            MIN(created_at) as created_at
        FROM auction_requests
        WHERE user_id = ? AND status = 'Pending'
        GROUP BY message_id, display_item
        ORDER BY created_at ASC
        """
        rows = execute_query(query, (uid,), fetch_all=True)
    elif clean_ign:
        query = """
        SELECT 
            MIN(request_id) as request_id,
            message_id,
            user_id,
            ign,
            category,
            COALESCE(NULLIF(canonical_item, ''), item) as display_item,
            COUNT(request_id) as qty,
            message_link,
            MIN(created_at) as created_at
        FROM auction_requests
        WHERE LOWER(TRIM(ign)) = LOWER(TRIM(?)) AND status = 'Pending'
        GROUP BY message_id, display_item, LOWER(TRIM(ign))
        ORDER BY created_at ASC
        """
        rows = execute_query(query, (clean_ign,), fetch_all=True)
    else:
        return []
    return [dict(r) for r in rows] if rows else []


def get_member_queue_position(canonical_item: str, created_at: str, ign: Optional[str] = None) -> Tuple[int, int]:
    """
    Computes a member's position and total bidders for a canonical item in the pending queue,
    honoring stealth category priority ordering.
    """
    query = """
    SELECT 
        ign,
        category,
        MIN(created_at) as first_requested
    FROM auction_requests
    WHERE COALESCE(NULLIF(canonical_item, ''), item) = ? AND status = 'Pending'
    GROUP BY LOWER(TRIM(ign)), message_id
    ORDER BY first_requested ASC
    """
    rows = execute_query(query, (canonical_item,), fetch_all=True)
    if not rows:
        return (1, 1)

    bidders = [dict(r) for r in rows]
    total = len(bidders)

    item_cat = bidders[0].get("category", "")
    priority_map = _get_priority_map_for_category(item_cat)
    if priority_map:
        bidders.sort(
            key=lambda b: (
                0 if b["ign"].lower().strip() in priority_map else 1,
                priority_map.get(b["ign"].lower().strip(), 999999),
                b["first_requested"]
            )
        )

    target_ign = (ign or "").lower().strip()
    target_pos = None

    for idx, b in enumerate(bidders, start=1):
        if target_ign:
            if b["ign"].lower().strip() == target_ign and b["first_requested"] == created_at:
                target_pos = idx
                break
        else:
            if b["first_requested"] == created_at:
                target_pos = idx
                break

    if target_pos is None:
        for idx, b in enumerate(bidders, start=1):
            if target_ign and b["ign"].lower().strip() == target_ign:
                target_pos = idx
                break

    return (target_pos or 1, total)


def cancel_single_auction_item(
    message_id: int,
    canonical_item: str,
    user_id: int,
    ign: Optional[str] = None,
) -> int:
    """
    Cancels pending units for a specific item in a message for a user.
    Preserves units that were already Awarded.
    When user_id <= 0 (web requests with message_id = 0), requires `ign` so
    cancelling one web bidder's item never cancels another web bidder's item.
    Returns the count of cancelled units.
    """
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    uid = int(user_id or 0)
    clean_ign = (ign or "").strip()

    if uid > 0 and clean_ign:
        query = """
        UPDATE auction_requests
        SET status = 'Cancelled', updated_at = ?, sheet_synced = 0
        WHERE message_id = ?
          AND (user_id = ? OR (user_id <= 0 AND LOWER(TRIM(ign)) = LOWER(TRIM(?))))
          AND COALESCE(NULLIF(canonical_item, ''), item) = ?
          AND status = 'Pending'
        """
        params: Tuple[Any, ...] = (now, message_id, uid, clean_ign, canonical_item)
    elif uid > 0:
        query = """
        UPDATE auction_requests
        SET status = 'Cancelled', updated_at = ?, sheet_synced = 0
        WHERE message_id = ? AND user_id = ?
          AND COALESCE(NULLIF(canonical_item, ''), item) = ?
          AND status = 'Pending'
        """
        params = (now, message_id, uid, canonical_item)
    elif clean_ign:
        query = """
        UPDATE auction_requests
        SET status = 'Cancelled', updated_at = ?, sheet_synced = 0
        WHERE message_id = ? AND LOWER(TRIM(ign)) = LOWER(TRIM(?))
          AND COALESCE(NULLIF(canonical_item, ''), item) = ?
          AND status = 'Pending'
        """
        params = (now, message_id, clean_ign, canonical_item)
    else:
        return 0

    count = execute_query(query, params, commit=True, return_rowcount=True)
    return int(count or 0)


def get_all_pending_synced_auction_requests() -> List[Dict[str, Any]]:
    """Retrieves all pending auction requests that were previously marked as synced to the sheet."""
    query = "SELECT * FROM auction_requests WHERE status = 'Pending' AND sheet_synced = 1"
    rows = execute_query(query, fetch_all=True)
    return [dict(r) for r in rows] if rows else []


def get_next_in_line(
    canonical_item: str,
    exclude_user_id: Optional[int] = None,
    exclude_ign: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Retrieves the next pending member in queue for an item, honoring stealth category priority.
    Excludes exclude_user_id (when > 0) and/or exclude_ign (when provided) so web bidders
    with user_id = 0 are isolated by IGN rather than mass-excluded by `user_id != 0`.
    """
    query = """
    SELECT request_id, user_id, ign, item, canonical_item, category, created_at
    FROM auction_requests
    WHERE status = 'Pending' 
      AND COALESCE(NULLIF(canonical_item, ''), item) = ?
    """
    params: List[Any] = [canonical_item]
    if exclude_user_id is not None and int(exclude_user_id) > 0:
        query += " AND user_id != ?"
        params.append(int(exclude_user_id))
    if exclude_ign and exclude_ign.strip():
        query += " AND LOWER(TRIM(ign)) != LOWER(TRIM(?))"
        params.append(exclude_ign.strip())
    query += " ORDER BY created_at ASC"

    rows = execute_query(query, tuple(params), fetch_all=True)
    if not rows:
        return None

    bidders = [dict(r) for r in rows]
    item_cat = bidders[0].get("category", "")
    priority_map = _get_priority_map_for_category(item_cat)
    if priority_map:
        bidders.sort(
            key=lambda b: (
                0 if b["ign"].lower().strip() in priority_map else 1,
                priority_map.get(b["ign"].lower().strip(), 999999),
                b["created_at"]
            )
        )

    return bidders[0]


def flush_inactive_auction_bids(active_igns: List[str]) -> int:
    """
    Cancels pending auction bids for any members who have truly left the guild.
    If a member was renamed on the active roster, their pending bids are updated to the new IGN instead.
    Resolves only the member's current profile and latest approved application inside a single
    transaction so historical applications with older IGNs never falsely cancel active members' bids.
    """
    if not active_igns:
        return 0
    from services.sheets_engine.formatting import clean_pilot_name
    clean_active = {clean_pilot_name(ign).lower().strip() for ign in active_igns if ign}
    if not clean_active:
        return 0

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            "SELECT request_id, user_id, ign FROM auction_requests WHERE status = 'Pending'"
        )
        pending = cursor.fetchall()
        if not pending:
            return 0

        cancelled_ids: List[str] = []
        renamed_map: Dict[int, str] = {}
        user_active_ign_cache: Dict[int, Optional[str]] = {}

        for row in pending:
            ar_ign = clean_pilot_name(row["ign"] or "").lower().strip()
            uid = int(row["user_id"] or 0)

            # 1. Auction IGN is directly active on the sheet
            if ar_ign in clean_active:
                continue

            # 1b. If user_id is missing/unlinked (e.g. from reverse sync), attempt resolution via profile, applications, or Supabase
            if uid <= 0:
                if ar_ign:
                    try:
                        cursor.execute(
                            """
                            SELECT user_id, 0 AS src FROM member_profiles
                            WHERE LOWER(TRIM(ign)) = ?
                            UNION ALL
                            SELECT user_id, 1 AS src FROM member_profiles
                            WHERE LOWER(TRIM(COALESCE(previous_ign, ''))) = ?
                              AND NOT EXISTS (SELECT 1 FROM member_profiles mp2 WHERE LOWER(TRIM(mp2.ign)) = ?)
                            UNION ALL
                            SELECT user_id, 2 AS src FROM applications
                            WHERE LOWER(TRIM(ign)) = ? OR LOWER(TRIM(COALESCE(previous_ign, ''))) = ?
                            ORDER BY src ASC
                            LIMIT 1
                            """,
                            (ar_ign, ar_ign, ar_ign, ar_ign, ar_ign),
                        )
                    except Exception:
                        cursor.execute(
                            """
                            SELECT user_id FROM member_profiles WHERE LOWER(TRIM(ign)) = ?
                            UNION
                            SELECT user_id FROM applications WHERE LOWER(TRIM(ign)) = ?
                            LIMIT 1
                            """,
                            (ar_ign, ar_ign),
                        )
                    uid_row = cursor.fetchone()
                    if uid_row:
                        resolved_uid = int(uid_row["user_id"] if isinstance(uid_row, dict) or hasattr(uid_row, "keys") else uid_row[0])
                        if resolved_uid > 0:
                            uid = resolved_uid

                    # Fallback to Supabase auction_requests
                if uid <= 0:
                    pg_conn = None
                    try:
                        from services.supabase_service import get_pg_connection
                        pg_conn = get_pg_connection()
                        with pg_conn.cursor() as pg_cur:
                            pg_cur.execute(
                                "SELECT user_id, ign FROM public.auction_requests WHERE request_id = %s LIMIT 1",
                                (row["request_id"],),
                            )
                            sb_row = pg_cur.fetchone()
                            if sb_row and sb_row[0] and str(sb_row[0]).isdigit():
                                uid = int(sb_row[0])
                    except Exception:
                        pass
                    finally:
                        if pg_conn:
                            try:
                                pg_conn.close()
                            except Exception:
                                pass

                if uid > 0:
                    cursor.execute(
                        "UPDATE auction_requests SET user_id = ? WHERE request_id = ?",
                        (uid, row["request_id"]),
                    )

            # 2. For linked Discord members (uid > 0), check authoritative Supabase first, then SQLite fallbacks
            if uid > 0:
                if uid not in user_active_ign_cache:
                    resolved_active_ign: Optional[str] = None

                    # 2a. Check authoritative Supabase SQL members first (Single Source of Truth)
                    try:
                        from services.supabase_service import get_member_by_discord_id
                        sql_mem = get_member_by_discord_id(str(uid))
                        if sql_mem and sql_mem.get("status") == "Active":
                            sql_ign = (sql_mem.get("ign") or "").strip()
                            if sql_ign:
                                resolved_active_ign = sql_ign
                    except Exception as e:
                        logger.error(f"[GhostFlush] Error in get_member_by_discord_id for uid {uid}: {e}", exc_info=True)

                    # 2b. Fallback: check local SQLite member_profiles (offline / isolated SQLite tests)
                    if not resolved_active_ign:
                        prof_prev_ign: Optional[str] = None
                        try:
                            cursor.execute(
                                "SELECT ign, previous_ign FROM member_profiles WHERE user_id = ? LIMIT 1",
                                (uid,),
                            )
                            prof = cursor.fetchone()
                        except Exception:
                            cursor.execute(
                                "SELECT ign FROM member_profiles WHERE user_id = ? LIMIT 1",
                                (uid,),
                            )
                            prof = cursor.fetchone()
                        if prof and prof["ign"]:
                            prof_clean = clean_pilot_name(prof["ign"]).lower().strip()
                            if prof_clean and prof_clean in clean_active:
                                resolved_active_ign = prof["ign"]
                            else:
                                try:
                                    prof_prev_ign = prof["previous_ign"]
                                except (KeyError, IndexError):
                                    prof_prev_ign = None
                                if prof_prev_ign:
                                    prev_clean = clean_pilot_name(prof_prev_ign).lower().strip()
                                    if prev_clean and prev_clean in clean_active:
                                        resolved_active_ign = prof["ign"]

                    # 2c. Fallback: check applications ordered by approved status & newest first
                    if not resolved_active_ign:
                        try:
                            cursor.execute(
                                """
                                SELECT ign, previous_ign FROM applications
                                WHERE user_id = ? AND ign IS NOT NULL AND TRIM(ign) != ''
                                ORDER BY CASE WHEN LOWER(status) = 'approved' THEN 0 ELSE 1 END,
                                         COALESCE(NULLIF(approved_at, ''), NULLIF(updated_at, ''), created_at, '') DESC,
                                         id DESC
                                """,
                                (uid,),
                            )
                            app_rows = cursor.fetchall()
                        except Exception:
                            cursor.execute(
                                """
                                SELECT ign FROM applications
                                WHERE user_id = ? AND ign IS NOT NULL AND TRIM(ign) != ''
                                ORDER BY CASE WHEN LOWER(status) = 'approved' THEN 0 ELSE 1 END,
                                         COALESCE(NULLIF(approved_at, ''), NULLIF(updated_at, ''), created_at, '') DESC,
                                         id DESC
                                """,
                                (uid,),
                            )
                            app_rows = cursor.fetchall()
                        for app_row in app_rows:
                            candidate_ign = app_row["ign"] or ""
                            candidate_clean = clean_pilot_name(candidate_ign).lower().strip()
                            if candidate_clean and candidate_clean in clean_active:
                                resolved_active_ign = candidate_ign
                                break
                            try:
                                app_prev = app_row["previous_ign"] or ""
                            except (KeyError, IndexError):
                                app_prev = ""
                            if app_prev:
                                app_prev_clean = clean_pilot_name(app_prev).lower().strip()
                                if app_prev_clean and app_prev_clean in clean_active:
                                    resolved_active_ign = candidate_ign
                                    break

                    logger.info(f"[GhostFlush] uid={uid}: resolved_active_ign='{resolved_active_ign}'")
                    user_active_ign_cache[uid] = resolved_active_ign

                active_member_ign = user_active_ign_cache[uid]
                if active_member_ign:
                    renamed_map[uid] = active_member_ign
                    continue

            # 2d. Check authoritative Supabase auction_requests -> members FK by request_id
            # (Protects web-submitted bids with uid==0 and members whose discord_id was rebound)
            fk_active_ign: Optional[str] = None
            fk_discord_uid: int = 0
            pg_conn_fk = None
            try:
                from services.supabase_service import get_pg_connection
                pg_conn_fk = get_pg_connection()
                if pg_conn_fk:
                    with pg_conn_fk.cursor() as pg_cur:
                        pg_cur.execute(
                            """
                            SELECT m.ign, m.discord_id
                            FROM public.auction_requests ar
                            JOIN public.members m
                              ON m.id = ar.member_id
                              OR (
                                ar.member_id IS NULL
                                AND ar.user_id IS NOT NULL
                                AND btrim(ar.user_id) <> ''
                                AND btrim(ar.user_id) NOT LIKE '88000%%'
                                AND m.discord_id = btrim(ar.user_id)
                              )
                            WHERE ar.request_id = %s AND m.status = 'Active'
                            ORDER BY (m.id = ar.member_id) DESC NULLS LAST, m.updated_at DESC
                            LIMIT 1
                            """,
                            (row["request_id"],),
                        )
                        fk_row = pg_cur.fetchone()
                        if fk_row and fk_row[0]:
                            fk_active_ign = str(fk_row[0]).strip()
                            if fk_row[1] and str(fk_row[1]).strip().isdigit():
                                fk_discord_uid = int(str(fk_row[1]).strip())
            except Exception as fk_err:
                logger.debug(f"[GhostFlush] FK lookup skipped for {row['request_id']}: {fk_err}")
            finally:
                if pg_conn_fk:
                    try:
                        pg_conn_fk.close()
                    except Exception:
                        pass

            if fk_active_ign:
                if fk_discord_uid > 0:
                    cursor.execute(
                        "UPDATE auction_requests SET ign = ?, user_id = ?, updated_at = ?, sheet_synced = 0 WHERE request_id = ? AND status = 'Pending' AND (COALESCE(ign, '') != ? OR COALESCE(user_id, 0) != ?)",
                        (fk_active_ign, fk_discord_uid, now, row["request_id"], fk_active_ign, fk_discord_uid),
                    )
                else:
                    cursor.execute(
                        "UPDATE auction_requests SET ign = ?, updated_at = ?, sheet_synced = 0 WHERE request_id = ? AND status = 'Pending' AND COALESCE(ign, '') != ?",
                        (fk_active_ign, now, row["request_id"], fk_active_ign),
                    )
                if cursor.rowcount > 0:
                    logger.info(
                        f"[GhostFlush] Preserved & synced active member bid {row['request_id']} -> '{fk_active_ign}' via Supabase member_id FK."
                    )
                continue

            # 3. Neither auction IGN, profile IGN, nor application IGN is active -> member left guild
            logger.warning(
                f"[GhostFlush] Cancelling bid {row['request_id']}: ar_ign='{ar_ign}', uid={uid}, "
                f"ar_in_clean={ar_ign in clean_active}, resolved_active={user_active_ign_cache.get(uid)}"
            )
            cancelled_ids.append(row["request_id"])

        for uid, new_name in renamed_map.items():
            cursor.execute(
                "UPDATE auction_requests SET ign = ?, updated_at = ?, sheet_synced = 0 WHERE user_id = ? AND status = 'Pending' AND COALESCE(ign, '') != ?",
                (new_name, now, uid, new_name),
            )
            if cursor.rowcount > 0:
                logger.info(
                    f"Auto-renamed {cursor.rowcount} pending bid(s) for user_id {uid} to '{new_name}' matching active roster."
                )
            cursor.execute(
                "UPDATE member_profiles SET previous_ign = CASE WHEN COALESCE(ign, '') != '' AND ign != ? THEN ign ELSE previous_ign END, ign = ? WHERE user_id = ? AND COALESCE(ign, '') != ?",
                (new_name, new_name, uid, new_name),
            )

        if cancelled_ids:
            placeholders = ",".join("?" for _ in cancelled_ids)
            cursor.execute(
                f"UPDATE auction_requests SET status = 'Cancelled (Left Guild)', updated_at = ?, sheet_synced = 0 WHERE request_id IN ({placeholders}) AND status = 'Pending'",
                (now, *cancelled_ids),
            )
            logger.info(f"Cancelled {len(cancelled_ids)} pending bids for members missing from the active roster: {cancelled_ids}")

        return len(cancelled_ids)


def get_active_auction_items_dropdown(category: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Returns active items having pending auction requests, optionally filtered by category ('Card', 'Gear', 'Relic').
    Each item contains: 'item', 'category', 'total_units', 'bidder_count'.
    """
    norm_cat = normalize_auction_category(category) if category and category.lower() != "all" else None
    if norm_cat:
        query = """
        SELECT 
            COALESCE(NULLIF(canonical_item, ''), item) as display_item,
            category,
            COUNT(request_id) as total_units,
            COUNT(DISTINCT ign) as bidder_count
        FROM auction_requests
        WHERE status = 'Pending' AND category = ?
        GROUP BY display_item
        ORDER BY display_item COLLATE NOCASE ASC
        """
        rows = execute_query(query, (norm_cat,), fetch_all=True)
    else:
        query = """
        SELECT 
            COALESCE(NULLIF(canonical_item, ''), item) as display_item,
            category,
            COUNT(request_id) as total_units,
            COUNT(DISTINCT ign) as bidder_count
        FROM auction_requests
        WHERE status = 'Pending'
        GROUP BY display_item
        ORDER BY display_item COLLATE NOCASE ASC
        """
        rows = execute_query(query, fetch_all=True)

    if not rows:
        return []

    return [
        {
            "item": r["display_item"],
            "category": r["category"],
            "total_units": r["total_units"],
            "bidder_count": r["bidder_count"],
        }
        for r in rows
    ]


def get_item_bidders_live_queue(canonical_item: str) -> List[Dict[str, Any]]:
    """
    Retrieves all pending units for a specific canonical item, sorted by stealth priority,
    then chronologically by created_at.
    """
    query = """
    SELECT request_id, message_id, user_id, ign, team, category, item, canonical_item,
           unit_label, qty_total, status, message_link, created_at
    FROM auction_requests
    WHERE status = 'Pending' AND COALESCE(NULLIF(canonical_item, ''), item) = ?
    ORDER BY created_at ASC
    """
    rows = execute_query(query, (canonical_item,), fetch_all=True)
    if not rows:
        return []

    bidders = [dict(r) for r in rows]
    item_cat = bidders[0].get("category", "")
    priority_map = _get_priority_map_for_category(item_cat)
    if priority_map:
        bidders.sort(
            key=lambda b: (
                0 if b["ign"].lower().strip() in priority_map else 1,
                priority_map.get(b["ign"].lower().strip(), 999999),
                b["created_at"]
            )
        )

    return bidders


def award_auction_unit_direct(
    request_id: str,
    event_source: str = "",
    officer_id: Optional[int] = None,
    sheet_synced: int = 0,
    allow_on_hold: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Atomically claims a Pending (or On Hold when allow_on_hold=True) unit as Awarded in SQLite
    and rotates the winner's remaining pending units for the same canonical item to the back of the queue.
    Uses a conditional `WHERE request_id = ? AND status = 'Pending'` update inside
    `with transaction()` and checks `cursor.rowcount == 1` so concurrent/duplicate
    award requests cannot double-award or double-rotate.
    Isolates web bidders (`user_id <= 0`) by case-insensitive IGN so unrelated web
    bidders sharing `user_id = 0` are never rotated together.
    """
    if not request_id:
        return None

    allowed_statuses = ("Pending", "On Hold") if allow_on_hold else ("Pending",)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            "SELECT * FROM auction_requests WHERE request_id = ?",
            (request_id,),
        )
        target_row = cursor.fetchone()
        if not target_row or target_row["status"] not in allowed_statuses:
            return None

        target = dict(target_row)

        # 1. Atomically claim this specific unit only if it is still in an allowed status
        status_placeholders = ",".join("?" for _ in allowed_statuses)
        cursor.execute(
            f"""
            UPDATE auction_requests
            SET status = 'Awarded', updated_at = ?, sheet_synced = ?
            WHERE request_id = ? AND status IN ({status_placeholders})
            """,
            (now, int(sheet_synced), request_id, *allowed_statuses),
        )
        if cursor.rowcount != 1:
            return None

        # 2. Fair-Share Queue Rotation inside the same transaction:
        # Rotate any remaining pending units for this member & canonical item to the bottom of the line.
        uid = int(target.get("user_id") or 0)
        ign_val = (target.get("ign") or "").strip()
        canonical_val = target.get("canonical_item") or target.get("item", "")

        if uid > 0 and ign_val:
            cursor.execute(
                """
                UPDATE auction_requests
                SET created_at = ?, updated_at = ?, sheet_synced = 0
                WHERE ((user_id = ? AND user_id > 0) OR (user_id <= 0 AND LOWER(TRIM(ign)) = LOWER(TRIM(?))))
                  AND COALESCE(NULLIF(canonical_item, ''), item) = ?
                  AND status = 'Pending'
                  AND request_id != ?
                """,
                (now, now, uid, ign_val, canonical_val, request_id),
            )
        elif uid > 0:
            cursor.execute(
                """
                UPDATE auction_requests
                SET created_at = ?, updated_at = ?, sheet_synced = 0
                WHERE user_id = ?
                  AND COALESCE(NULLIF(canonical_item, ''), item) = ?
                  AND status = 'Pending'
                  AND request_id != ?
                """,
                (now, now, uid, canonical_val, request_id),
            )
        elif ign_val:
            cursor.execute(
                """
                UPDATE auction_requests
                SET created_at = ?, updated_at = ?, sheet_synced = 0
                WHERE LOWER(TRIM(ign)) = LOWER(TRIM(?))
                  AND COALESCE(NULLIF(canonical_item, ''), item) = ?
                  AND status = 'Pending'
                  AND request_id != ?
                """,
                (now, now, ign_val, canonical_val, request_id),
            )

        cursor.execute(
            "SELECT * FROM auction_requests WHERE request_id = ?",
            (request_id,),
        )
        updated_row = cursor.fetchone()
        return dict(updated_row) if updated_row else None


def pass_auction_unit_direct(request_id: str) -> Optional[Dict[str, Any]]:
    """
    Passes on a drop for a member (e.g. member is absent or passed on drop).
    Atomically moves ALL Pending units of that member for that canonical_item
    to the back of the queue by advancing created_at to NOW() (spaced by 1s)
    without awarding any unit.
    Returns the updated target unit dict (with 'rotated_units' list attached),
    or None if not found / not pending.
    """
    if not request_id:
        return None

    now_dt = datetime.now(timezone.utc)
    now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            "SELECT * FROM auction_requests WHERE request_id = ? AND status = 'Pending'",
            (request_id,),
        )
        target_row = cursor.fetchone()
        if not target_row:
            return None

        target = dict(target_row)
        ign_val = (target.get("ign") or "").strip()
        canonical_val = (target.get("canonical_item") or target.get("item") or "").strip()

        cursor.execute(
            """
            SELECT request_id
            FROM auction_requests
            WHERE (request_id = ? OR LOWER(TRIM(ign)) = LOWER(TRIM(?)))
              AND LOWER(TRIM(COALESCE(canonical_item, item))) = LOWER(TRIM(?))
              AND status = 'Pending'
            ORDER BY created_at ASC, request_id ASC
            """,
            (request_id, ign_val, canonical_val),
        )
        pending_ids = [r["request_id"] for r in cursor.fetchall()]
        if not pending_ids:
            return None

        for idx, rid in enumerate(pending_ids, start=1):
            rot_ts = (now_dt + timedelta(seconds=idx)).strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute(
                """
                UPDATE auction_requests
                SET created_at = ?, updated_at = ?, sheet_synced = 0
                WHERE request_id = ? AND status = 'Pending'
                """,
                (rot_ts, now_str, rid),
            )

        placeholders = ",".join("?" for _ in pending_ids)
        cursor.execute(
            f"SELECT * FROM auction_requests WHERE request_id IN ({placeholders}) ORDER BY created_at ASC",
            tuple(pending_ids),
        )
        rotated_units = [dict(r) for r in cursor.fetchall()]
        updated_target = next((u for u in rotated_units if u["request_id"] == request_id), rotated_units[0])
        result = dict(updated_target)
        result["rotated_units"] = rotated_units
        return result


def cancel_auction_bid_direct(request_id: str) -> List[Dict[str, Any]]:
    """
    Officer-side cancellation of ALL Pending units of a member for the target
    request's canonical_item. Marks status = 'Cancelled' and sheet_synced = 0.
    Returns the list of cancelled unit dicts.
    """
    if not request_id:
        return []

    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            "SELECT * FROM auction_requests WHERE request_id = ? AND status = 'Pending'",
            (request_id,),
        )
        target_row = cursor.fetchone()
        if not target_row:
            return []

        target = dict(target_row)
        ign_val = (target.get("ign") or "").strip()
        canonical_val = (target.get("canonical_item") or target.get("item") or "").strip()

        cursor.execute(
            """
            SELECT request_id
            FROM auction_requests
            WHERE (request_id = ? OR LOWER(TRIM(ign)) = LOWER(TRIM(?)))
              AND LOWER(TRIM(COALESCE(canonical_item, item))) = LOWER(TRIM(?))
              AND status = 'Pending'
            """,
            (request_id, ign_val, canonical_val),
        )
        pending_ids = [r["request_id"] for r in cursor.fetchall()]
        if not pending_ids:
            return []

        placeholders = ",".join("?" for _ in pending_ids)
        cursor.execute(
            f"""
            UPDATE auction_requests
            SET status = 'Cancelled', updated_at = ?, sheet_synced = 0
            WHERE request_id IN ({placeholders}) AND status = 'Pending'
            """,
            (now_str, *pending_ids),
        )
        cursor.execute(
            f"SELECT * FROM auction_requests WHERE request_id IN ({placeholders})",
            tuple(pending_ids),
        )
        return [dict(r) for r in cursor.fetchall()]
