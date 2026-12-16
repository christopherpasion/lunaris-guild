"""
services/roster_reconciliation.py
Authoritative SQL -> Google Sheets Master Roster Reconciliation & Synchronization Service.

Architecture:
- SUPABASE POSTGRESQL = SINGLE SOURCE OF TRUTH (public.members, public.member_stats).
- GOOGLE SHEETS = AUTOMATICALLY SYNCHRONIZED MIRROR (DB!A2:AH151, ARCHIVE tab).
- DISCORD BOT = MEMBERSHIP OPERATIONS USING SQL AUTHORITY.

Strict Invariants:
1. Direction is SQL -> SHEETS only. Spreadsheets never overwrite authoritative SQL membership.
2. Inactive members do not consume guild capacity (Max 150).
3. Member screenshot submissions with source = 'member_proof' are pending review and NEVER overwrite approved roster statistics.
4. Historical fixtures are strictly preserved:
   - FishTea吉: Row 92
   - SayMyName: Row 147
   - Kzhy: Row 148
   - Bellingham: Row 149
5. Non-destructive dry-run by default.
6. Full idempotency: Running twice with identical SQL data produces ZERO spreadsheet changes.
7. Overlapping execution prevented via thread & async locks.
"""

import asyncio
import hashlib
import json
import re
import logging
import os
import socket
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Set, Tuple

import config
from services import sheets, supabase_service
from services.sheets_queue import pace_sheets_api_call, lease_fencing_context

logger = logging.getLogger("lunaris.reconciliation")


def _hydrate_sqlite_ign_cache(active_sql_members: List[Dict[str, Any]]) -> int:
    """
    Hydrates local SQLite `user_ign_map_{discord_id}` entries and existing
    `member_profiles` rows from active Supabase members so all cogs reading local
    SQLite stay aligned with authoritative website/Discord renames.
    Skips synthetic `880000...` placeholder IDs and non-numeric IDs.
    """
    desired_by_did: Dict[str, Tuple[str, str]] = {}
    for m in active_sql_members or []:
        did = str(m.get("discord_id") or "").strip()
        ign = str(m.get("ign") or "").strip()
        m_cls = str(m.get("class") or m.get("main_class") or "").strip()
        if not did or not ign or not did.isdigit() or did.startswith("880000"):
            continue
        desired_by_did[did] = (ign, m_cls)

    if not desired_by_did:
        return 0

    import database

    updated_dids: Set[str] = set()
    with database.transaction() as cur:
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='guild_settings'")
        if cur.fetchone():
            cur.execute("SELECT key, value FROM guild_settings WHERE key LIKE 'user_ign_map_%'")
            existing = {row[0]: (row[1] or "") for row in cur.fetchall() if row and row[0]}
            to_upsert = []
            for did, (ign, _) in desired_by_did.items():
                key = f"user_ign_map_{did}"
                if existing.get(key, "").strip() != ign:
                    to_upsert.append((key, ign))
                    updated_dids.add(did)
            if to_upsert:
                cur.executemany(
                    "INSERT INTO guild_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    to_upsert,
                )

        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='member_profiles'")
        if cur.fetchone():
            cur.execute("SELECT user_id, ign, game_class FROM member_profiles")
            existing_profs = {
                str(r[0]): ((r[1] or "").strip(), (r[2] or "").strip())
                for r in cur.fetchall()
                if r and r[0] is not None
            }
            for did, (ign, m_cls) in desired_by_did.items():
                if did not in existing_profs:
                    continue
                cur_ign, cur_cls = existing_profs[did]
                if cur_ign != ign or (m_cls and cur_cls != m_cls):
                    cur.execute(
                        """
                        UPDATE member_profiles
                        SET previous_ign = CASE WHEN COALESCE(ign, '') != '' AND ign != ? THEN ign ELSE previous_ign END,
                            ign = ?,
                            game_class = CASE WHEN ? != '' THEN ? ELSE game_class END
                        WHERE user_id = ?
                        """,
                        (ign, ign, m_cls, m_cls, int(did)),
                    )
                    updated_dids.add(did)
    return len(updated_dids)

_RECONCILIATION_LOCK = threading.Lock()
_ASYNC_RECONCILIATION_LOCK = asyncio.Lock()

# Historical fixture row invariants (1-based sheet row numbers)
HISTORICAL_FIXTURES = getattr(config, "DEFAULT_HISTORICAL_FIXTURES", {
    92: "FishTea吉",
    147: "SayMyName",
    148: "Kzhy",
    149: "Bellingham",
})


def get_historical_fixtures() -> Dict[int, str]:
    if hasattr(config, "get_historical_fixtures"):
        return config.get_historical_fixtures()
    return HISTORICAL_FIXTURES


def are_gear_scores_equal(sheet_val: Any, sql_val: Any) -> bool:
    """
    Exact numeric comparison for gear scores using Decimal.
    Returns True only if both values can be parsed as valid finite Decimals
    and evaluate to exact numeric equality (e.g. '124712' == '124712.0').
    If either value is missing, empty, invalid, non-numeric, NaN, or infinite,
    returns False so that invalid or missing values fail closed and are never
    silently treated as matching.
    """
    if sheet_val is None or sql_val is None:
        return False
    s_str = str(sheet_val).strip()
    q_str = str(sql_val).strip()
    if not s_str or not q_str:
        return False
    try:
        d_sheet = Decimal(s_str)
        d_sql = Decimal(q_str)
        if not d_sheet.is_finite() or not d_sql.is_finite():
            return False
        return d_sheet == d_sql
    except (InvalidOperation, TypeError, ValueError):
        return False


def _parse_sheet_bool(cell_val: Any) -> bool:
    if isinstance(cell_val, bool):
        return cell_val
    return str(cell_val or "").strip().upper() in ("TRUE", "YES", "1")


_TRAILBLAZER_UP_RE = re.compile(r"^(trailblazer|pioneer|dawnbringer)(\s|$)", re.IGNORECASE)


def _is_trailblazer_or_higher_title(title: Any) -> bool:
    """
    Returns True if the in-game title is Trailblazer I-V, Pioneer I-V, or Dawnbringer I-V,
    which automatically unlocks Ultimate Skills (matching src/lib/title-utils.ts & Migration 22).
    """
    if not title or not isinstance(title, str):
        return False
    return bool(_TRAILBLAZER_UP_RE.match(title.strip()))


def _resolve_effective_has_ultimate(
    sql_m: Optional[Dict[str, Any]],
    st_dict: Optional[Dict[str, Any]] = None,
) -> Optional[bool]:
    """
    Computes authoritative has_ultimate state matching src/lib/members.ts:
    True if public.members.has_ultimate is True, OR member_stats.stats.has_ultimate is True,
    OR member_stats.stats.title is Trailblazer I+ / Pioneer I+ / Dawnbringer I+.
    Returns None only if neither sql_m nor st_dict defines any ultimate/title metadata.
    """
    st = st_dict or {}
    if _is_trailblazer_or_higher_title(st.get("title")):
        return True
    if bool(st.get("has_ultimate")):
        return True
    if isinstance(sql_m, dict) and "has_ultimate" in sql_m and sql_m.get("has_ultimate") is not None:
        return bool(sql_m.get("has_ultimate"))
    if "has_ultimate" in st and st.get("has_ultimate") is not None:
        return bool(st.get("has_ultimate"))
    return None


def _build_card_census_checkboxes(has_hydra: bool, has_skel_worker: bool) -> List[bool]:
    """
    Canonical Option B boolean checkbox mapping for DB columns AE:AH
    ('Hydra', 'Skel Worker', 'Both', 'None') matching services/sheets.py.
    """
    if has_hydra and has_skel_worker:
        return [True, True, True, False]
    if has_hydra:
        return [True, False, False, False]
    if has_skel_worker:
        return [False, True, False, False]
    return [False, False, False, True]


_CLASS_NAME_BUILD_BLACKLIST = {
    "lord knight", "knight", "swordsman",
    "paladin", "crusader",
    "high wizard", "wizard", "mage",
    "professor", "prof", "scholar", "sage", "sorcerer",
    "druid", "alithea",
    "sniper", "hunter", "archer",
    "bard", "clown",
    "dancer", "gypsy",
    "high priest", "priest", "acolyte",
    "champion", "monk",
    "assassin x", "assassin cross", "assassin", "thief",
    "stalker", "rogue",
    "whitesmith", "blacksmith", "merchant",
    "creator", "alchemist", "biochemist",
    "rebel", "night watch", "gunslinger",
    "general",
}

# Builds that belong exclusively to specific classes (used to detect stale builds left over after a job change)
_EXCLUSIVE_BUILD_ALLOWED_CLASSES: Dict[str, set] = {
    "double dagger": {"assassin x", "stalker"},
    "soul destroyer": {"assassin x"},
    "rolling cutter": {"assassin x"},
    "arcanist": {"druid"},
    "werewolf": {"druid"},
    "wereaptor": {"druid"},
    "lov / sg": {"high wizard"},
    "lov / sg / quagmire": {"high wizard"},
    "lov / jt / ms / se": {"high wizard"},
    "aoe magic nuker": {"high wizard"},
    "falcon (adl)": {"sniper"},
    "fas (adl)": {"sniper"},
    "fas(adl)": {"sniper"},
    "falconer": {"sniper"},
    "faw": {"sniper"},
    "trapper": {"sniper"},
    "asura": {"champion"},
    "combo": {"champion"},
    "spirit sphere tank": {"champion"},
    "axe blade build": {"whitesmith"},
    "axe boom": {"whitesmith"},
    "axe crit": {"whitesmith"},
    "cart termination": {"whitesmith"},
    "breaker utility": {"whitesmith"},
    "acid bomb": {"creator"},
    "acid bomb (throw)": {"creator"},
    "acid bomb creator": {"creator"},
    "acid demonstration (ad)": {"creator"},
    "creator (throw)": {"creator"},
    "throwing": {"creator"},
    "throw": {"creator"},
    "bomb": {"creator"},
    "cart build": {"creator", "whitesmith"},
    "fs": {"high priest"},
    "fs / dps": {"high priest"},
    "fs/dps": {"high priest"},
    "fs / me": {"high priest"},
    "me build": {"high priest"},
    "magnus exorcismus (me)": {"high priest"},
    "full support healer": {"high priest"},
    "support healer": {"high priest"},
    "support/healing": {"high priest"},
    "rider insignia/highpriest/fs/me": {"high priest"},
    "agi knight": {"lord knight"},
    "dps paladin": {"paladin"},
    "sacrifice defender": {"paladin"},
    "tank": {"paladin", "lord knight", "champion"},
    "gattling": {"rebel"},
    "gatling": {"rebel"},
    "ms/quag": {"professor"},
    "bolter/diamond dust": {"professor"},
    "crit / double attack": {"professor"},
    "magic support": {"professor"},
    "lov / ms": {"professor", "high wizard"},
    "remix": {"bard", "dancer"},
    "remix (dps)": {"bard", "dancer"},
    "song": {"bard", "dancer"},
    "song / support": {"bard", "dancer"},
    "arrow vulcan dps": {"bard", "dancer"},
    "ensemble": {"bard", "dancer"},
}


def _sanitize_build_for_class(build_val: Any, class_name: Any = "") -> str:
    """
    Validates that `build_val` is not a class name, 'General', or a stale build
    from a different class after a job change. Returns "" when invalid.
    """
    val = str(build_val or "").strip()
    if not val:
        return ""
    low = val.lower()
    if low in _CLASS_NAME_BUILD_BLACKLIST:
        return ""
    cls_low = str(class_name or "").strip().lower()
    if cls_low and low == cls_low:
        return ""
    allowed_classes = _EXCLUSIVE_BUILD_ALLOWED_CLASSES.get(low)
    if allowed_classes and cls_low and cls_low not in allowed_classes:
        return ""
    return val


def _build_member_extra_stat_updates(
    mem_id: Optional[str],
    target_row: int,
    approved_stats_map: Optional[Dict[str, Dict[str, Any]]],
    active_sql_members: List[Dict[str, Any]],
    sheet_rows: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Build full approved stat, build_type, ultimate, and card cell updates for a DB row."""
    if not mem_id:
        return []
    st_record = (
        approved_stats_map.get(mem_id)
        if approved_stats_map is not None
        else (
            supabase_service.get_approved_member_stats(mem_id)
            if hasattr(supabase_service, "get_approved_member_stats")
            else None
        )
    )
    st_dict = (st_record or {}).get("stats") or {}
    extra_updates = (
        [
            u
            for u in sheets._build_member_stats_cell_updates(st_dict, target_row)
            if u.get("range") not in {f"B{target_row}", f"C{target_row}"}
        ]
        if hasattr(sheets, "_build_member_stats_cell_updates")
        else []
    )
    sql_m = next((m for m in (active_sql_members or []) if m.get("id") == mem_id), None)
    if isinstance(sql_m, dict):
        sql_cls = str(sql_m.get("class") or sql_m.get("main_class") or "").strip()
        raw_build = str(sql_m.get("build_type") or "").strip()
        build_val = _sanitize_build_for_class(raw_build, sql_cls)
        if not any(u.get("range") == f"D{target_row}" for u in extra_updates):
            if build_val:
                extra_updates.append({
                    "range": f"D{target_row}",
                    "values": [[sheets.sanitize_sheet_cell_text(build_val)]],
                })
            elif sheet_rows and 0 <= target_row - 2 < len(sheet_rows):
                full_r = sheet_rows[target_row - 2].get("full_row") or []
                sheet_bld = str(full_r[3] or "").strip() if len(full_r) > 3 else ""
                if sheet_bld and not _sanitize_build_for_class(sheet_bld, sql_cls):
                    extra_updates.append({
                        "range": f"D{target_row}",
                        "values": [[""]],
                    })
        effective_ult = _resolve_effective_has_ultimate(sql_m, st_dict)
        if effective_ult is not None:
            has_ult = bool(effective_ult)
            extra_updates = [
                u
                for u in extra_updates
                if u.get("range") not in {f"AC{target_row}", f"AD{target_row}", f"AC{target_row}:AD{target_row}"}
            ]
            extra_updates.append({
                "range": f"AC{target_row}:AD{target_row}",
                "values": [[has_ult, "YES" if has_ult else "NO"]],
            })
        if "has_hydra" in sql_m or "has_skel_worker" in sql_m:
            card_checkboxes = _build_card_census_checkboxes(
                bool(sql_m.get("has_hydra")),
                bool(sql_m.get("has_skel_worker")),
            )
            extra_updates = [
                u
                for u in extra_updates
                if u.get("range") not in {f"AE{target_row}:AH{target_row}"}
            ]
            extra_updates.append({
                "range": f"AE{target_row}:AH{target_row}",
                "values": [card_checkboxes],
            })
    return extra_updates


# In-memory telemetry cache
_LAST_RECONCILIATION_TELEMETRY: Dict[str, Any] = {
    "timestamp": None,
    "status": "uninitialized",
    "dry_run": True,
    "active_sql_count": 0,
    "sheet_occupied_count": 0,
    "discrepancies_found": 0,
    "ghost_rows": [],
    "changes_applied": 0,
    "errors": [],
}


def resolve_sheet_row_by_ign(ws, ign: str, aliases: Optional[List[str]] = None) -> Optional[int]:
    """
    Locates the 1-based row index for an IGN on any auxiliary worksheet (e.g. Attendance, Guidelines).
    Fails closed if ambiguous (multiple matches). Returns None if not found.
    """
    if not ws or not ign:
        return None
    col_a = pace_sheets_api_call(ws.col_values, 1) or []
    target_clean = sheets.clean_pilot_name(ign).strip().lower()
    candidates = {target_clean}
    if aliases:
        for a in aliases:
            if a:
                candidates.add(sheets.clean_pilot_name(str(a)).strip().lower())

    matching_rows = []
    for idx, raw_val in enumerate(col_a, start=1):
        if idx == 1:
            continue  # Header row
        if not raw_val or not raw_val.strip():
            continue
        cell_clean = sheets.clean_pilot_name(raw_val).strip().lower()
        if cell_clean in candidates:
            matching_rows.append(idx)

    if len(matching_rows) == 1:
        return matching_rows[0]
    elif len(matching_rows) > 1:
        raise RuntimeError(
            f"Ambiguous match for '{ign}' on worksheet '{ws.title}': "
            f"found on multiple rows {matching_rows}. Failing closed."
        )
    return None


def update_auxiliary_sheet_member_ign(
    ws, old_ign: str, new_ign: str, aliases: Optional[List[str]] = None, required: bool = True
) -> Optional[int]:
    """
    Safely updates Col A of an auxiliary worksheet (e.g. Attendance, Guidelines) for a renamed member
    at their uniquely resolved row. Never touches columns B:Z or formula cells.
    Fails closed if the member identity is missing or ambiguous when required=True.
    Supports idempotent retries if the member was already renamed in an earlier attempt.
    """
    if not ws or not old_ign:
        raise ValueError(f"Worksheet and old_ign required for auxiliary rename (got ws={ws}, old_ign={old_ign})")

    row = resolve_sheet_row_by_ign(ws, old_ign, aliases)
    if not row:
        # Check if already renamed in a prior attempt (idempotency check)
        already_renamed_row = resolve_sheet_row_by_ign(ws, new_ign)
        if already_renamed_row:
            logger.info(f"Member '{new_ign}' already updated on worksheet '{ws.title}' at row {already_renamed_row}.")
            return already_renamed_row
        if required:
            raise RuntimeError(
                f"Identity missing: Member '{old_ign}' (new_ign='{new_ign}', aliases={aliases}) "
                f"not found on worksheet '{ws.title}'. Failing closed."
            )
        logger.info(f"Member '{old_ign}' not found on worksheet '{ws.title}'; skipping non-required auxiliary rename.")
        return None

    safe_new = sheets.sanitize_sheet_cell_text(new_ign)
    pace_sheets_api_call(ws.update_acell, f"A{row}", safe_new)
    logger.info(f"Updated worksheet '{ws.title}' row {row}: '{old_ign}' -> '{safe_new}' (Cols B:Z untouched)")
    return row


def insert_new_member_attendance_row(spreadsheet, ign: str) -> int:
    """
    Inserts a new recruit into a confirmed free row on the Attendance tab without
    displacing any existing member. Never overwrites historical attendance participation (K..ZZ).
    Populates Col A and exact standard formulas B..J.
    Fails closed if the insertion fails or verification fails.
    """
    if not spreadsheet or not ign:
        raise ValueError(f"Spreadsheet and IGN required (got spreadsheet={spreadsheet}, ign={ign})")

    safe_ign = sheets.sanitize_sheet_cell_text(ign)
    att_ws = pace_sheets_api_call(spreadsheet.worksheet, "Attendance")

    # 1. Idempotency Check: if member already exists on Attendance tab, return existing row
    existing = resolve_sheet_row_by_ign(att_ws, safe_ign)
    if existing:
        logger.info(f"Member '{safe_ign}' already exists on Attendance tab at row {existing}.")
        return existing

    # 2. Safe Free-Row Detection:
    # A row is ONLY considered safely free if:
    # - Col A is completely blank
    # - The entire row has NO historical attendance participation data (K..ZZ is empty)
    # - The row has no existing non-formula data
    # When safety is uncertain, prefer appending a brand-new row.
    total_rows = att_ws.row_count
    col_a = pace_sheets_api_call(att_ws.col_values, 1) or []

    target_row = None
    for idx in range(2, total_rows + 1):
        val_a = col_a[idx - 1] if idx - 1 < len(col_a) else ""
        if not val_a or not val_a.strip():
            row_vals = pace_sheets_api_call(att_ws.row_values, idx) or []
            has_data = any(str(c).strip() for c in row_vals if c is not None)
            if not has_data:
                target_row = idx
                logger.info(f"Found completely empty, unused row {target_row} on Attendance worksheet.")
                break
            else:
                logger.warning(
                    f"Row {idx} on Attendance has blank Col A but contains other values/formulas: {row_vals[:12]}. "
                    f"Preserving row to protect potential historical data."
                )

    if not target_row:
        pace_sheets_api_call(att_ws.add_rows, 1)
        total_rows = att_ws.row_count
        target_row = total_rows
        logger.info(f"Appended brand-new row {target_row} to Attendance worksheet for recruit '{safe_ign}'.")

    # 3. Pre-write assertion: Verify columns K:ZZ are 100% empty to ensure historical participation data is never overwritten
    k_check = pace_sheets_api_call(att_ws.get, f"K{target_row}:ZZ{target_row}") or [[]]
    if k_check and any(str(c).strip() for c in k_check[0] if c is not None):
        raise RuntimeError(
            f"SAFETY VIOLATION: Row {target_row} on Attendance contains data in columns K:ZZ. "
            f"Refusing to write to prevent overwriting historical participation."
        )

    # 4. Populate Col A and exact standard formulas B..J matching Attendance worksheet structure
    r = target_row
    formulas = [
        safe_ign,
        f'=IFERROR(VLOOKUP($A{r}, DB!$A:$S, 2, FALSE), "—")',
        f'=IFERROR(VLOOKUP($A{r}, Guidelines!$A:$D, 4, FALSE), "—")',
        f'=COUNTA($K{r}:$ZZ{r})',
        f'=COUNTIF($K{r}:$ZZ{r}, "Absent") + COUNTIF($K{r}:$ZZ{r}, "*❌*")',
        f'=COUNTIF($K{r}:$ZZ{r}, "Excused") + COUNTIF($K{r}:$ZZ{r}, "*⚠️*")',
        f'=COUNTIF($K{r}:$ZZ{r}, "Late") + COUNTIF($K{r}:$ZZ{r}, "*⏰*")',
        f'=COUNTIF($K{r}:$ZZ{r}, "Incomplete") + COUNTIF($K{r}:$ZZ{r}, "*⏳*")',
        f'=COUNTIF($K{r}:$ZZ{r}, "AFK") + COUNTIF($K{r}:$ZZ{r}, "*💤*")',
        f'=IF(D{r}=0, 1, (D{r}-E{r}-I{r})/D{r})',
    ]
    pace_sheets_api_call(att_ws.update, f"A{r}:J{r}", [formulas], value_input_option="USER_ENTERED")

    # 5. Post-write verification: Verify Col A equals safe_ign
    v_cell = pace_sheets_api_call(att_ws.acell, f"A{r}")
    v_val = v_cell.value if v_cell else ""
    if v_val != safe_ign:
        raise RuntimeError(
            f"Verification failed on Attendance worksheet: Expected '{safe_ign}' at A{r}, found '{v_val}'"
        )

    logger.info(f"Successfully placed new recruit '{safe_ign}' on Attendance row {r} with standard formulas B..J.")
    return r


def update_auction_sheet_member_ign(
    spreadsheet,
    old_ign: str,
    new_ign: str,
    member_id: Optional[str] = None,
) -> int:
    """
    Cascades a member's IGN rename onto the `Guild Auction` worksheet (Col B) for active
    `Pending` bids belonging to that member (authoritatively scoped by `member_id`'s
    `request_id`s in `public.auction_requests` when available, falling back to exact
    `old_ign` match on `Pending` rows). Also restores `'Pending'` if a `Pending` SQL
    request was prematurely stamped `'Cancelled (Left Guild)'` on the sheet.
    Gracefully returns 0 if `Guild Auction` tab is absent (e.g. in unit-test mocks).
    """
    if not spreadsheet or not old_ign or not new_ign or old_ign.strip() == new_ign.strip():
        return 0

    auction_tab_name = getattr(config, "GUILD_AUCTION_SHEET_TAB", "Guild Auction")
    auc_ws = None
    try:
        for ws in (pace_sheets_api_call(spreadsheet.worksheets) or []):
            if str(getattr(ws, "title", "")).strip().lower() == auction_tab_name.strip().lower():
                auc_ws = ws
                break
    except Exception:
        auc_ws = None

    if not auc_ws:
        return 0

    member_pending_rids: Optional[Set[str]] = None
    if member_id:
        conn = None
        try:
            conn = supabase_service.get_pg_connection()
            if conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT request_id
                        FROM public.auction_requests
                        WHERE member_id = %s
                          AND LOWER(TRIM(COALESCE(status, ''))) = 'pending'
                        """,
                        (member_id,),
                    )
                    member_pending_rids = {
                        str(r[0]).strip() for r in (cur.fetchall() or []) if r and r[0]
                    }
        except Exception as db_err:
            logger.debug(f"Auction sheet rename SQL request_id lookup skipped for {member_id}: {db_err}")
            member_pending_rids = None
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass

    all_rows = pace_sheets_api_call(auc_ws.get_all_values) or []
    if len(all_rows) < 2:
        return 0

    safe_new_ign = sheets.sanitize_sheet_cell_text(new_ign.strip())
    old_clean = sheets.clean_pilot_name(old_ign).strip().lower()
    batch_updates: List[Dict[str, Any]] = []
    updated_rows = 0

    for idx, r in enumerate(all_rows[1:], start=2):
        r_ign = str(r[1] if len(r) > 1 else "").strip()
        r_status = str(r[5] if len(r) > 5 else "").strip()
        r_rid = str(r[6] if len(r) > 6 else "").strip()

        if member_pending_rids is not None:
            if not r_rid or r_rid not in member_pending_rids:
                continue
            row_changed = False
            if r_ign != safe_new_ign:
                batch_updates.append({"range": f"B{idx}", "values": [[safe_new_ign]]})
                row_changed = True
            if r_status.lower() == "cancelled (left guild)":
                batch_updates.append({"range": f"F{idx}", "values": [["Pending"]]})
                row_changed = True
            if row_changed:
                updated_rows += 1
        else:
            if (
                r_status.lower() == "pending"
                and r_ign
                and sheets.clean_pilot_name(r_ign).strip().lower() == old_clean
                and r_ign != safe_new_ign
            ):
                batch_updates.append({"range": f"B{idx}", "values": [[safe_new_ign]]})
                updated_rows += 1

    if batch_updates:
        pace_sheets_api_call(auc_ws.batch_update, batch_updates, value_input_option="USER_ENTERED")
        logger.info(
            f"Cascaded member rename '{old_ign}' -> '{new_ign}' across {updated_rows} Guild Auction row(s)."
        )
    return updated_rows


def _order_rename_actions_topologically(
    rename_actions: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Orders `rename_sheet_member` actions so that any rename vacating `old_ign`
    (e.g. `Androstane -> AndrostaneFS`) executes BEFORE a rename claiming that name
    (e.g. `Jujubee -> Androstane`), preventing temporary duplicate-IGN collisions on
    auxiliary worksheets (`Attendance`, `Guidelines`).
    """
    if len(rename_actions) <= 1:
        return list(rename_actions)

    n = len(rename_actions)
    by_old_clean: Dict[str, int] = {}
    for idx, act in enumerate(rename_actions):
        old_clean = sheets.clean_pilot_name(act.get("old_ign", "")).strip().lower()
        if old_clean and old_clean not in by_old_clean:
            by_old_clean[old_clean] = idx

    # Edge u -> v means u must execute BEFORE v (u vacates old_ign that v claims as new_ign)
    adj: Dict[int, List[int]] = {i: [] for i in range(n)}
    in_degree: Dict[int, int] = {i: 0 for i in range(n)}
    for idx, act in enumerate(rename_actions):
        new_clean = sheets.clean_pilot_name(act.get("new_ign", "")).strip().lower()
        vacating_idx = by_old_clean.get(new_clean)
        if vacating_idx is not None and vacating_idx != idx:
            adj[vacating_idx].append(idx)
            in_degree[idx] += 1

    ready = [i for i in range(n) if in_degree[i] == 0]
    ordered_indices: List[int] = []
    visited: Set[int] = set()

    while ready:
        curr = ready.pop(0)
        if curr in visited:
            continue
        visited.add(curr)
        ordered_indices.append(curr)
        for nxt in adj[curr]:
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                ready.append(nxt)
        ready.sort()

    # Fallback for direct swap cycles (A <-> B): preserve deterministic index order for remaining
    for i in range(n):
        if i not in visited:
            ordered_indices.append(i)

    return [rename_actions[i] for i in ordered_indices]


MANILA_TZ = timezone(timedelta(hours=8))
# War nights in Asia/Manila (GMT+8): Tuesday (1), Thursday (3), Sunday (6)
WAR_LINEUP_MIRROR_WEEKDAYS = frozenset({1, 3, 6})
# Active war-prep & match window: 8:45 PM (20:45) through 10:15 PM (22:15) GMT+8 inclusive
WAR_LINEUP_MIRROR_START_MINUTE = 20 * 60 + 45
WAR_LINEUP_MIRROR_END_MINUTE = 22 * 60 + 15

_ELITE_COLS = (1, 3, 5, 7)  # Cols B, D, F, H (0-indexed)
_ELITE_ROW_BLOCKS = ((5, 10), (13, 18), (21, 26))  # Sheet rows 6:10, 14:18, 22:26
_SUB_COLS = (12, 14, 16, 18, 20, 22)  # Cols M, O, Q, S, U, W (0-indexed)
_SUB_ROW_BLOCKS = ((5, 10), (12, 17), (19, 24))  # Sheet rows 6:10, 13:17, 20:24

_DEFAULT_ELITE_PARTY_NAMES: Dict[str, str] = {
    "1": "TOP 1",
    "2": "MID 1",
    "3": "BOT 1",
    "4": "TOP 2",
    "5": "MID 2",
    "6": "BOT 2",
    "7": "TOP MVP- PORTAL DEF",
    "8": "FLEX 3",
    "9": "BOT MVP - PORTAL DEF",
    "10": "TOP MVP - MVP PRIORITY",
    "11": "FLEX 4",
    "12": "BOT MVP - MVP PRIORITY",
}

_DEFAULT_SUB_PARTY_NAMES: Dict[str, str] = {
    "1": "TOP 1",
    "2": "MID 1",
    "3": "BOT 1",
    "4": "TOP 2",
    "5": "MID 2",
    "6": "BOT 2",
    "7": "TOP 3",
    "8": "MID 3",
    "9": "BOT 3",
    "10": "TOP 4",
    "11": "MID 4",
    "12": "BOT 4",
    "13": "TOP MVP",
    "14": "MID 5",
    "15": "BOT MVP",
    "16": "FLEX TOP",
    "17": "FLEX MID",
    "18": "FLEX BOT",
}


def is_war_lineup_mirror_window(now_utc: Optional[datetime] = None) -> bool:
    """
    Returns True when `now_utc` falls inside the active War-Night Window in Asia/Manila (GMT+8):
    Tuesday, Thursday, or Sunday between 20:45 (8:45 PM) and 22:15 (10:15 PM) inclusive.
    """
    dt = now_utc or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    manila_dt = dt.astimezone(MANILA_TZ)
    if manila_dt.weekday() not in WAR_LINEUP_MIRROR_WEEKDAYS:
        return False
    minute_of_day = manila_dt.hour * 60 + manila_dt.minute
    return WAR_LINEUP_MIRROR_START_MINUTE <= minute_of_day <= WAR_LINEUP_MIRROR_END_MINUTE


def seconds_until_next_war_mirror_tick(
    now_utc: Optional[datetime] = None, step_minutes: int = 5
) -> float:
    """
    Computes seconds until the next `step_minutes` clock boundary in Asia/Manila (GMT+8)
    so 21:30:00 (9:30 PM) and 22:00:00 (10:00 PM) are hit accurately on the boundary.
    """
    dt = now_utc or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    manila_dt = dt.astimezone(MANILA_TZ)
    step_sec = max(60, int(step_minutes) * 60)
    elapsed_in_hour = manila_dt.minute * 60 + manila_dt.second + (manila_dt.microsecond / 1_000_000.0)
    rem = step_sec - (elapsed_in_hour % step_sec)
    if rem < 1.0:
        rem += step_sec
    return rem


def parse_lineup_sheet_grid(vals: List[List[str]]) -> Dict[str, Any]:
    """
    Parses Google Sheet `LINEUP!A1:AB30` in column-major order matching website `tactical-helpers.ts`:
    - Elite parties 1..12: [1,4,7,10] Top row, [2,5,8,11] Mid row, [3,6,9,12] Bot row.
    - Sub parties 1..18: [1,4,7,10,13,16] Top row, [2,5,8,11,14,17] Mid row, [3,6,9,12,15,18] Bot row.
    Extracts live party headers, GL & WOE raid leaders, and inline/card party leaders.
    """
    def _cell(r: int, c: int) -> str:
        if 0 <= r < len(vals) and 0 <= c < len(vals[r]):
            return str(vals[r][c] or "").strip()
        return ""

    elite_slots: Dict[int, List[str]] = {}
    sub_slots: Dict[int, List[str]] = {}
    inline_party_leaders: Dict[str, str] = {}
    card_party_leaders: Dict[str, str] = {}
    party_names: Dict[str, Dict[str, str]] = {
        "Elite Team": dict(_DEFAULT_ELITE_PARTY_NAMES),
        "Sub Team": dict(_DEFAULT_SUB_PARTY_NAMES),
    }

    for col_i, c_idx in enumerate(_ELITE_COLS):
        for row_i, (r_start, r_end) in enumerate(_ELITE_ROW_BLOCKS):
            p_num = col_i * 3 + row_i + 1
            p_key = f"elite-party-{p_num}"
            hdr = _cell(r_start - 1, c_idx)
            if hdr:
                party_names["Elite Team"][str(p_num)] = hdr
            slots_for_party: List[str] = []
            for r in range(r_start, r_end):
                raw = _cell(r, c_idx)
                if raw and ("👑" in raw or "⭐" in raw):
                    if p_key not in inline_party_leaders or "👑" in raw:
                        inline_party_leaders[p_key] = raw
                slots_for_party.append(raw)
            elite_slots[p_num] = slots_for_party

    for col_i, c_idx in enumerate(_SUB_COLS):
        for row_i, (r_start, r_end) in enumerate(_SUB_ROW_BLOCKS):
            p_num = col_i * 3 + row_i + 1
            p_key = f"sub-party-{p_num}"
            hdr = _cell(r_start - 1, c_idx)
            if hdr:
                party_names["Sub Team"][str(p_num)] = hdr
            slots_for_party = []
            for r in range(r_start, r_end):
                raw = _cell(r, c_idx)
                if raw and ("👑" in raw or "⭐" in raw):
                    if p_key not in inline_party_leaders or "👑" in raw:
                        inline_party_leaders[p_key] = raw
                slots_for_party.append(raw)
            sub_slots[p_num] = slots_for_party

    # Leader dropdown cards in K11:K22 (row-major Elite) and Z8:Z25 (row-major Sub)
    elite_row_major_pnums = (1, 4, 7, 10, 2, 5, 8, 11, 3, 6, 9, 12)
    for idx, p_num in enumerate(elite_row_major_pnums):
        k_val = _cell(10 + idx, 10)
        if k_val:
            card_party_leaders[f"elite-party-{p_num}"] = k_val

    sub_row_major_pnums = (1, 4, 7, 10, 13, 16, 2, 5, 8, 11, 14, 17, 3, 6, 9, 12, 15, 18)
    for idx, p_num in enumerate(sub_row_major_pnums):
        z_val = _cell(7 + idx, 25)
        if z_val:
            card_party_leaders[f"sub-party-{p_num}"] = z_val

    raid_leaders: Dict[str, str] = {}
    # Elite GL Raid Leaders (J6:K8 -> rows 5, 6, 7 cols 9 & 10)
    for r in (5, 6, 7):
        lane = _cell(r, 9).upper()
        lead = _cell(r, 10)
        if not lead:
            continue
        if lane == "TOP":
            raid_leaders["gl-elite-top"] = lead
            raid_leaders.setdefault("woe-raid-elite-1", lead)
        elif lane == "MID":
            raid_leaders["gl-elite-mid"] = lead
            raid_leaders.setdefault("woe-raid-elite-2", lead)
        elif lane == "BOT":
            raid_leaders["gl-elite-bot"] = lead

    # Sub GL Raid Leaders (AA3:AB5 -> rows 2, 3, 4 cols 26 & 27)
    for r in (2, 3, 4):
        lane = _cell(r, 26).upper()
        lead = _cell(r, 27)
        if not lead:
            continue
        if lane == "TOP":
            raid_leaders["gl-sub-top"] = lead
        elif lane == "MID":
            raid_leaders["gl-sub-mid"] = lead
        elif lane == "BOT":
            raid_leaders["gl-sub-bot"] = lead

    # Sub WOE Raid Leaders (Y3:Z5 -> rows 2, 3, 4 cols 24 & 25)
    z3_lead = _cell(2, 25)
    z4_lead = _cell(3, 25)
    z5_lead = _cell(4, 25)
    if z3_lead:
        raid_leaders["woe-sub-raid-1"] = z3_lead
        raid_leaders["woe-sub-1f"] = z3_lead
    if z4_lead:
        raid_leaders["woe-sub-2f"] = z4_lead
    if z5_lead:
        raid_leaders["woe-sub-raid-2"] = z5_lead
        raid_leaders["woe-sub-emp"] = z5_lead

    return {
        "elite_slots": elite_slots,
        "sub_slots": sub_slots,
        "party_names": party_names,
        "raid_leaders": raid_leaders,
        "inline_party_leaders": inline_party_leaders,
        "card_party_leaders": card_party_leaders,
    }


class RosterReconciler:
    """
    Core reconciliation engine comparing authoritative Supabase PostgreSQL membership
    with Google Sheets Master Roster (DB!A2:AH151).
    """

    def __init__(self, guild_id: Optional[str] = None, sheet_id: Optional[str] = None):
        self.guild_id = guild_id
        self.sheet_id = sheet_id or getattr(
            config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE"
        )

    def reconcile_sql_to_sheets(
        self, dry_run: bool = True, max_retries: int = 3
    ) -> Dict[str, Any]:
        """
        Executes reconciliation between Supabase SQL and Google Sheets.
        If dry_run=True, generates a full diff and planned operations without writing to Sheets.
        If dry_run=False, executes required changes (archive ghost members, clear slots, sync stats).

        SAFE FIRST-DEPLOYMENT GATE:
        If config.ENABLE_SHEETS_SYNC_WRITES is False, live writes are strictly blocked and
        dry_run is forcefully coerced to True.
        """
        # Server-Side Reconciliation Write Gate
        writes_enabled = getattr(config, "ENABLE_SHEETS_SYNC_WRITES", False)
        if not dry_run and not writes_enabled:
            logger.warning(
                "🚨 SAFETY WRITE GATE ACTIVE (Safe First-Deployment Mode): "
                "config.ENABLE_SHEETS_SYNC_WRITES is False. Forcing dry_run=True. "
                "Zero Google Sheets mutations or outbox sync actions permitted."
            )
            dry_run = True

        acquire_timeout = 5.0
        acquired = _RECONCILIATION_LOCK.acquire(timeout=acquire_timeout)
        if not acquired:
            logger.warning("Reconciliation skipped: another run is already in progress.")
            return {
                "success": False,
                "status": "locked",
                "error": "Reconciliation lock held by another process.",
            }

        lease_acquired = False
        worker_id = ""
        resolved_gid = self.guild_id
        start_time = time.time()
        try:
            # Cross-Process Database Worker Lease Coordination
            worker_id = f"{socket.gethostname()}:{os.getpid()}:{threading.get_ident()}:{uuid.uuid4().hex[:6]}"
            if not resolved_gid and hasattr(supabase_service, "get_primary_guild_id"):
                try:
                    resolved_gid = supabase_service.get_primary_guild_id()
                except Exception:
                    pass

            if not dry_run and resolved_gid and hasattr(supabase_service, "acquire_worker_lease"):
                try:
                    lease_acquired = supabase_service.acquire_worker_lease(
                        resolved_gid, "roster_reconciliation", worker_id, duration_seconds=90
                    )
                    if not lease_acquired:
                        logger.warning(
                            f"Cross-process worker lease 'roster_reconciliation' for guild {resolved_gid} "
                            f"is currently held by another worker instance. Rejecting concurrent reconciliation."
                        )
                        return {
                            "success": False,
                            "status": "locked",
                            "error": f"Reconciliation lease held by another worker instance for guild {resolved_gid}.",
                        }
                except Exception as e_lease:
                    logger.warning(f"Worker lease acquisition error: {e_lease}")

            return self._execute_reconciliation(dry_run=dry_run, max_retries=max_retries, worker_id=worker_id, lease_acquired=lease_acquired)
        finally:
            if lease_acquired and resolved_gid and hasattr(supabase_service, "release_worker_lease"):
                try:
                    supabase_service.release_worker_lease(resolved_gid, "roster_reconciliation", worker_id)
                except Exception as e_rel:
                    logger.warning(f"Worker lease release error: {e_rel}")
            _RECONCILIATION_LOCK.release()
            duration = time.time() - start_time
            logger.info(f"Reconciliation run finished in {duration:.2f}s (dry_run={dry_run}).")

    def _execute_reconciliation(self, dry_run: bool, max_retries: int, worker_id: str = '', lease_acquired: bool = False) -> Dict[str, Any]:
        # 1. Authoritative SQL Capacity & Active Members
        sql_cap = supabase_service.get_sql_roster_capacity(self.guild_id)
        if not sql_cap.get("success"):
            logger.error(f"Authoritative SQL capacity check failed: {sql_cap.get('error')}")
            return {
                "success": False,
                "status": "sql_error",
                "error": f"SQL capacity check failed: {sql_cap.get('error')}",
            }

        active_sql_members = supabase_service.get_all_active_members_sql(self.guild_id)
        active_count = len(active_sql_members)
        resolved_guild_id = sql_cap.get("guild_id")

        # Setup active lease watchdog / heartbeat
        lease_lost_event = threading.Event()
        stop_heartbeat = threading.Event()

        def heartbeat_worker():
            while not stop_heartbeat.wait(timeout=25.0):
                if stop_heartbeat.is_set():
                    break
                if lease_acquired and resolved_guild_id and worker_id and hasattr(supabase_service, "renew_worker_lease"):
                    try:
                        ok = supabase_service.renew_worker_lease(
                            resolved_guild_id, "roster_reconciliation", worker_id, duration_seconds=90
                        )
                        if not ok:
                            logger.critical(f"Heartbeat detected lost worker lease for {worker_id} (guild {resolved_guild_id}).")
                            lease_lost_event.set()
                            break
                    except Exception as e_hb:
                        logger.warning(f"Heartbeat renewal error: {e_hb}")

        heartbeat_thread = None
        if lease_acquired and resolved_guild_id and worker_id:
            heartbeat_thread = threading.Thread(target=heartbeat_worker, daemon=True, name="ReconcileLeaseHeartbeat")
            heartbeat_thread.start()

        def assert_lease_active(action_desc: str = "") -> bool:
            if dry_run or not lease_acquired or not resolved_guild_id or not worker_id:
                return True
            if lease_lost_event.is_set():
                logger.critical(f"FENCING FAULT: Action '{action_desc}' blocked because heartbeat reported lost lease.")
                return False
            if hasattr(supabase_service, "renew_worker_lease"):
                try:
                    ok = supabase_service.renew_worker_lease(
                        resolved_guild_id, "roster_reconciliation", worker_id, duration_seconds=90
                    )
                    if not ok:
                        logger.critical(
                            f"FENCING FAULT: Worker lease 'roster_reconciliation' lost or expired before action: '{action_desc}'. "
                            f"Aborting all further mutations immediately."
                        )
                        lease_lost_event.set()
                        return False
                except Exception as e_chk:
                    logger.warning(f"Error checking lease renewal for '{action_desc}': {e_chk}")
                    return False
            return True

        # Map active members by ID, normalized IGN, previous IGNs (multi-member safe), and Discord ID
        sql_by_id: Dict[str, Dict[str, Any]] = {}
        sql_by_norm_ign: Dict[str, Dict[str, Any]] = {}
        sql_by_prev_ign: Dict[str, List[Dict[str, Any]]] = {}
        sql_by_discord_id: Dict[str, Dict[str, Any]] = {}
        sql_identity_names_by_id: Dict[str, Set[str]] = {}
        for m in active_sql_members:
            mid = str(m.get("id") or "").strip()
            ign_clean = sheets.clean_pilot_name(m["ign"]).strip().lower()
            if mid:
                sql_by_id[mid] = m
            sql_by_norm_ign[ign_clean] = m
            id_names: Set[str] = {ign_clean} if ign_clean else set()
            prev_igns = m.get("previous_igns") or []
            if isinstance(prev_igns, list):
                for prev in prev_igns:
                    if prev:
                        prev_clean = sheets.clean_pilot_name(str(prev)).strip().lower()
                        if prev_clean:
                            id_names.add(prev_clean)
                            bucket = sql_by_prev_ign.setdefault(prev_clean, [])
                            if not any(str(x.get("id")) == mid for x in bucket):
                                bucket.append(m)
            if mid:
                sql_identity_names_by_id[mid] = id_names
            if m.get("discord_id"):
                sql_by_discord_id[str(m["discord_id"]).strip()] = m

        # 2. Read Master Roster DB!A2:AH151 from Google Sheets with retry
        client = sheets.get_gspread_client()
        if not client:
            return {
                "success": False,
                "status": "sheets_unavailable",
                "error": "Google Sheets client unavailable.",
            }

        spreadsheet = None
        db_ws = None
        for attempt in range(max_retries):
            try:
                spreadsheet = pace_sheets_api_call(client.open_by_key, self.sheet_id)
                for ws in pace_sheets_api_call(spreadsheet.worksheets):
                    if ws.title.strip().upper() == "DB":
                        db_ws = ws
                        break
                if db_ws:
                    break
            except Exception as e_sheet:
                logger.warning(
                    f"Sheets API attempt {attempt+1}/{max_retries} failed: {e_sheet}. Retrying..."
                )
                retry_delay = 15 if ("429" in str(e_sheet) or "Quota exceeded" in str(e_sheet)) else 2**attempt
                time.sleep(retry_delay)

        if not db_ws:
            return {
                "success": False,
                "status": "db_worksheet_missing",
                "error": "Could not access DB worksheet in Master Roster spreadsheet.",
            }

        raw_rows = None
        last_read_err = None
        for attempt in range(max_retries):
            try:
                raw_rows = pace_sheets_api_call(db_ws.get_values, "A2:AH151") or []
                last_read_err = None
                break
            except Exception as e_read:
                last_read_err = e_read
                logger.warning(
                    f"DB!A2:AH151 read attempt {attempt+1}/{max_retries} failed: {e_read}. Retrying..."
                )
                if attempt < max_retries - 1:
                    retry_delay = 15 if ("429" in str(e_read) or "Quota exceeded" in str(e_read)) else 2**attempt
                    time.sleep(retry_delay)

        if raw_rows is None or last_read_err is not None:
            err_text = f"Failed to read DB!A2:AH151 from Google Sheets after {max_retries} attempts: {last_read_err}"
            logger.warning(err_text)
            return {
                "success": False,
                "status": "sheets_read_error",
                "error": err_text,
            }

        # 3. Pre-load Authoritative SQL Roster Slots & Analyze Sheet Rows with 1-to-1 Member Claim Exclusivity
        roster_slots_map = {}
        contested_rows: Set[int] = set()
        pending_archive_slots: List[Dict[str, Any]] = []
        waiting_slot_members: List[Dict[str, Any]] = []
        slot_member_by_sheet_row: Dict[int, str] = {}

        if hasattr(supabase_service, "get_roster_slots_map"):
            try:
                roster_slots_map = supabase_service.get_roster_slots_map(resolved_guild_id) or {}
            except Exception as e_slots_map:
                logger.warning(f"Could not pre-load roster_slots_map: {e_slots_map}")
                roster_slots_map = {}
            if isinstance(roster_slots_map, dict):
                for slot_num, slot_info in roster_slots_map.items():
                    if not isinstance(slot_info, dict):
                        continue
                    s_state = slot_info.get("slot_state")
                    s_row = slot_info.get("sheet_row")
                    s_mid = str(slot_info.get("member_id") or "").strip()
                    if s_state == "CONTESTED" and s_row:
                        contested_rows.add(s_row)
                    elif s_state == "PENDING_ARCHIVE":
                        pending_archive_slots.append(slot_info)
                    elif s_state == "OCCUPIED" and s_row and s_mid:
                        slot_member_by_sheet_row[s_row] = s_mid

        sheet_rows: List[Dict[str, Any]] = []
        occupied_rows: List[Dict[str, Any]] = []
        ghost_inactive_rows: List[Dict[str, Any]] = []
        duplicate_active_rows: List[Dict[str, Any]] = []
        active_sheet_members: List[Dict[str, Any]] = []
        vacant_sheet_rows: List[int] = []

        for idx in range(150):
            row_num = idx + 2
            row_data = raw_rows[idx] if idx < len(raw_rows) else []
            ign_val = str(row_data[0]).strip() if len(row_data) > 0 and row_data[0] else ""
            class_val = str(row_data[1]).strip() if len(row_data) > 1 and row_data[1] else ""
            gear_rating = str(row_data[2]).strip() if len(row_data) > 2 and row_data[2] else ""
            role_val = str(row_data[6]).strip() if len(row_data) > 6 and row_data[6] else ""

            row_info = {
                "row": row_num,
                "ign": ign_val,
                "class": class_val,
                "gear_rating": gear_rating,
                "role": role_val,
                "full_row": row_data,
            }
            sheet_rows.append(row_info)

            if not ign_val:
                vacant_sheet_rows.append(row_num)
                continue

            row_info["clean_ign"] = sheets.clean_pilot_name(ign_val).strip().lower()
            occupied_rows.append(row_info)

        claimed_member_ids: Set[str] = set()
        matched_row_by_num: Dict[int, Dict[str, Any]] = {}

        # Pass 1: Slot-pinned active member ownership (disambiguates Discord ID / IGN swaps cleanly)
        for row_info in occupied_rows:
            slot_mid = slot_member_by_sheet_row.get(row_info["row"])
            if slot_mid and slot_mid in sql_by_id and slot_mid not in claimed_member_ids:
                if row_info["clean_ign"] in sql_identity_names_by_id.get(slot_mid, set()):
                    matched_row_by_num[row_info["row"]] = sql_by_id[slot_mid]
                    claimed_member_ids.add(slot_mid)

        # Pass 2: Chain-swap-aware exact current IGN match
        for row_info in occupied_rows:
            if row_info["row"] in matched_row_by_num:
                continue
            clean_ign = row_info["clean_ign"]
            cand = sql_by_norm_ign.get(clean_ign)
            if not cand:
                continue
            cand_id = str(cand.get("id") or "").strip()
            if not cand_id or cand_id in claimed_member_ids:
                continue

            # Detect chain-rename collision (e.g. M1: A -> A_new, M2: B -> A) when slot metadata wasn't pinned:
            # If another unclaimed active member M1 previously owned `clean_ign` (A) and M1's new IGN (A_new)
            # is not yet on the sheet, while `cand` (M2) has its own prior IGN (B) sitting on another unmatched row,
            # defer this row so M1 renames A -> A_new here and M2 renames B -> A in Pass 3.
            unmatched_other_igns = {
                r["clean_ign"]
                for r in occupied_rows
                if r["row"] not in matched_row_by_num and r["row"] != row_info["row"]
            }
            former_owners = [
                m_prev
                for m_prev in sql_by_prev_ign.get(clean_ign, [])
                if str(m_prev.get("id") or "").strip() not in claimed_member_ids
                and str(m_prev.get("id") or "").strip() != cand_id
            ]
            cand_other_prev_on_sheet = any(
                p_name != clean_ign and p_name in unmatched_other_igns
                for p_name in sql_identity_names_by_id.get(cand_id, set())
            )
            former_owner_missing_new_ign = any(
                sheets.clean_pilot_name(m_prev["ign"]).strip().lower() not in unmatched_other_igns
                for m_prev in former_owners
            )
            if former_owners and cand_other_prev_on_sheet and former_owner_missing_new_ign:
                continue

            matched_row_by_num[row_info["row"]] = cand
            claimed_member_ids.add(cand_id)

        # Pass 3: Unclaimed previous_igns alias match
        for row_info in occupied_rows:
            if row_info["row"] in matched_row_by_num:
                continue
            clean_ign = row_info["clean_ign"]
            for cand in sql_by_prev_ign.get(clean_ign, []):
                cand_id = str(cand.get("id") or "").strip()
                if cand_id and cand_id not in claimed_member_ids:
                    matched_row_by_num[row_info["row"]] = cand
                    claimed_member_ids.add(cand_id)
                    break

        pending_archive_rows = {s["sheet_row"] for s in pending_archive_slots if isinstance(s, dict) and s.get("sheet_row")}

        # Finalize active, duplicate-active, and inactive-ghost classification
        for row_info in occupied_rows:
            r_num = row_info["row"]
            clean_ign = row_info["clean_ign"]
            if r_num in matched_row_by_num:
                matched_sql = matched_row_by_num[r_num]
                row_info["sql_member"] = matched_sql
                if sheets.clean_pilot_name(matched_sql["ign"]).strip().lower() != clean_ign:
                    row_info["is_renamed"] = True
                    row_info["new_ign"] = matched_sql["ign"]
                active_sheet_members.append(row_info)
            else:
                already_claimed_active = (
                    clean_ign in sql_by_norm_ign
                    and str(sql_by_norm_ign[clean_ign].get("id") or "").strip() in claimed_member_ids
                ) or any(
                    str(m_prev.get("id") or "").strip() in claimed_member_ids
                    for m_prev in sql_by_prev_ign.get(clean_ign, [])
                )
                if already_claimed_active:
                    if r_num not in contested_rows and r_num not in pending_archive_rows:
                        row_info["reason"] = "duplicate_active_member_row"
                        duplicate_active_rows.append(row_info)
                else:
                    row_info["reason"] = "occupant_inactive_or_absent_in_sql"
                    ghost_inactive_rows.append(row_info)

        # Protect Contested Rows (Requirement 16) and Pending Archive Rows from generic ghost handling
        unprotected_ghosts = []
        for ghost in ghost_inactive_rows:
            if ghost["row"] in contested_rows:
                logger.info(
                    f"Row {ghost['row']} ({ghost['ign']}) is protected as CONTESTED in SQL roster slots. "
                    f"Skipping automatic archival and clearing."
                )
            elif ghost["row"] in pending_archive_rows:
                # Managed explicitly under pending_archive_slots to guarantee atomic SQL handshake
                pass
            else:
                unprotected_ghosts.append(ghost)
        ghost_inactive_rows = unprotected_ghosts

        if hasattr(supabase_service, "get_members_pending_slot_assignment"):
            waiting_slot_members = supabase_service.get_members_pending_slot_assignment(resolved_guild_id)

        # 4. Verify Historical Fixture Invariants
        fixture_violations = []
        sheet_ign_set = {
            r["ign"].lower().strip() for r in sheet_rows if r.get("ign")
        }
        active_fixtures = get_historical_fixtures()
        for fix_row, fix_ign in active_fixtures.items():
            # If sheet row at exact index matches, valid
            if fix_row - 2 < len(sheet_rows) and sheet_rows[fix_row - 2]["ign"].lower().strip() == fix_ign.lower().strip():
                continue
            # If sheet was sorted by gear rating, title, or class, verify member is present in sheet
            if fix_ign.lower().strip() in sheet_ign_set:
                continue
            fixture_violations.append(
                f"Row {fix_row}: Expected '{fix_ign}', found '{sheet_rows[fix_row - 2]['ign'] if fix_row - 2 < len(sheet_rows) else 'N/A'}' (and not present in sheet)"
            )

        # 5. Check for Active SQL Members Missing from Sheet
        matched_member_ids = {
            m["sql_member"]["id"] for m in active_sheet_members if "sql_member" in m
        }
        missing_from_sheet = [
            m for m in active_sql_members if m["id"] not in matched_member_ids
        ]

        # 6. Approved Stats Discrepancy Check (source != 'member_proof')
        stat_discrepancies: List[Dict[str, Any]] = []
        approved_stats_map = None
        if hasattr(supabase_service, "get_all_approved_member_stats_map"):
            approved_stats_map = supabase_service.get_all_approved_member_stats_map(self.guild_id)

        trailblazer_heal_member_ids: List[str] = []
        for sm in active_sheet_members:
            sql_m = sm["sql_member"]
            member_id = sql_m["id"]
            if approved_stats_map is not None:
                approved_stats = approved_stats_map.get(member_id)
            else:
                approved_stats = supabase_service.get_approved_member_stats(member_id)

            st = (approved_stats or {}).get("stats") or {}
            diffs = {}
            if st:
                # Compare Gear Rating (Col C), Class (Col B)
                sql_gear = str(st.get("gearRating") or st.get("gear_rating") or st.get("score") or "").strip()
                sql_class = sql_m.get("class", "").strip()
                sheet_gear = sm.get("gear_rating", "").strip()
                sheet_class = sm.get("class", "").strip()

                if sql_gear or sheet_gear:
                    if not are_gear_scores_equal(sheet_gear, sql_gear):
                        diffs["gear_rating"] = {"sheet": sheet_gear, "sql": sql_gear}
                if sql_class and sheet_class and sql_class.lower() != sheet_class.lower():
                    diffs["class"] = {"sheet": sheet_class, "sql": sql_class}

            # Compare Ultimate Skill (AC/AD) & Card Census Checkboxes (AE:AH)
            full_row = sm.get("full_row") or []
            effective_ult = _resolve_effective_has_ultimate(sql_m, st)
            if effective_ult is True and not bool(sql_m.get("has_ultimate")):
                sql_m["has_ultimate"] = True
                trailblazer_heal_member_ids.append(member_id)

            if effective_ult is not None:
                sql_ult = bool(effective_ult)
                if len(full_row) > 28 or sql_ult:
                    sheet_ult = _parse_sheet_bool(full_row[28]) if len(full_row) > 28 else False
                    sheet_ult_resp = str(full_row[29]).strip().upper() if len(full_row) > 29 else ""
                    expected_ult_resp = "YES" if sql_ult else "NO"
                    if sheet_ult != sql_ult or (len(full_row) > 29 and sheet_ult_resp != expected_ult_resp):
                        diffs["has_ultimate"] = {"sheet": sheet_ult, "sql": sql_ult}

            if "has_hydra" in sql_m or "has_skel_worker" in sql_m:
                sql_hydra = bool(sql_m.get("has_hydra"))
                sql_skel = bool(sql_m.get("has_skel_worker"))
                expected_cards = _build_card_census_checkboxes(sql_hydra, sql_skel)
                if len(full_row) > 30 or sql_hydra or sql_skel:
                    sheet_cards = [
                        _parse_sheet_bool(full_row[i]) if len(full_row) > i else False
                        for i in range(30, 34)
                    ]
                    if sheet_cards != expected_cards:
                        diffs["card_census"] = {
                            "sheet": sheet_cards,
                            "sql": expected_cards,
                        }

            if diffs:
                stat_discrepancies.append({
                    "row": sm["row"],
                    "ign": sm["ign"],
                    "member_id": member_id,
                    "differences": diffs,
                })

        # 7. Compile Reconciliation Plan
        planned_actions: List[Dict[str, Any]] = []

        # Action: Rename / Update Sheet IGN (topologically ordered for chain renames A -> A_new, B -> A)
        raw_rename_actions: List[Dict[str, Any]] = []
        for sm in active_sheet_members:
            if sm.get("is_renamed"):
                raw_rename_actions.append({
                    "action": "rename_sheet_member",
                    "row": sm["row"],
                    "old_ign": sm["ign"],
                    "new_ign": sm["new_ign"],
                    "member_id": sm["sql_member"]["id"],
                    "aliases": sm["sql_member"].get("previous_igns", []),
                })
        planned_actions.extend(_order_rename_actions_topologically(raw_rename_actions))

        # Action: Duplicate Active Row Cleanup (clears duplicate DB row without archiving active member as departed)
        for dup_row in duplicate_active_rows:
            planned_actions.append({
                "action": "clear_duplicate_active_row",
                "row": dup_row["row"],
                "ign": dup_row["ign"],
                "class": dup_row["class"],
                "reason": dup_row["reason"],
            })

        # Action: Ghost Row Reclamation (e.g. Row 79 Spade)
        for ghost in ghost_inactive_rows:
            planned_actions.append({
                "action": "archive_and_clear_ghost_row",
                "row": ghost["row"],
                "ign": ghost["ign"],
                "class": ghost["class"],
                "reason": ghost["reason"],
            })

        # Action: Pending Archive Slot Archival & Clearing (e.g. Clevery, Ez)
        for p_slot in pending_archive_slots:
            planned_actions.append({
                "action": "archive_and_clear_pending_archive_slot",
                "slot_number": p_slot["slot_number"],
                "row": p_slot["sheet_row"],
                "member_id": p_slot.get("member_id"),
                "expected_ign": p_slot.get("ign") or "",
                "class": p_slot.get("class") or "",
                "notes": p_slot.get("notes", ""),
            })

        # Action: Pending Member Slot Allocation & Mirroring (e.g. Floor)
        for w_mem in waiting_slot_members:
            planned_actions.append({
                "action": "assign_pending_member_slot",
                "member_id": w_mem["id"],
                "ign": w_mem["ign"],
                "class": w_mem["class"],
                "role": w_mem.get("role", "DPS"),
            })

        # Action: Missing Member Placement
        for missing in missing_from_sheet:
            # Skip if already queued under waiting_slot_members
            if any(w["id"] == missing["id"] for w in waiting_slot_members):
                continue
            planned_actions.append({
                "action": "assign_vacant_slot",
                "member_id": missing["id"],
                "ign": missing["ign"],
                "class": missing["class"],
            })

        # Action: Stat Updates
        for s_diff in stat_discrepancies:
            planned_actions.append({
                "action": "update_approved_stats",
                "row": s_diff["row"],
                "ign": s_diff["ign"],
                "member_id": s_diff.get("member_id"),
                "differences": s_diff["differences"],
            })

        discrepancies_count = (
            len(ghost_inactive_rows)
            + len(duplicate_active_rows)
            + len(missing_from_sheet)
            + len(stat_discrepancies)
            + len(pending_archive_slots)
            + len(waiting_slot_members)
        )

        # 8. Execute Changes if LIVE mode (dry_run=False)
        changes_applied = 0
        execution_errors = []
        pending_imports = []
        if hasattr(supabase_service, "get_pending_guild_imports"):
            pending_imports = supabase_service.get_pending_guild_imports()

        if not dry_run and trailblazer_heal_member_ids and hasattr(supabase_service, "heal_trailblazer_ultimate_flags_sql"):
            try:
                healed_count = supabase_service.heal_trailblazer_ultimate_flags_sql(trailblazer_heal_member_ids)
                if healed_count > 0:
                    logger.info(f"Backfilled public.members.has_ultimate = TRUE for {healed_count} Trailblazer+ member(s) in SQL.")
            except Exception as heal_err:
                logger.debug(f"Trailblazer+ SQL backfill notice: {heal_err}")

        if not dry_run and planned_actions:
            with lease_fencing_context(assert_lease_active):
                batched_stat_cell_updates: List[Dict[str, Any]] = []
                batched_stat_actions: List[Dict[str, Any]] = []
                for act in planned_actions:
                    if not assert_lease_active(f"pre_action:{act.get('action')}"):
                        err_msg = f"Worker lease lost before executing {act.get('action')} on row {act.get('row')}"
                        logger.critical(err_msg)
                        execution_errors.append(err_msg)
                        break
                    try:
                        if act["action"] == "archive_and_clear_pending_archive_slot":
                            target_row = act["row"]
                            slot_num = act["slot_number"]
                            expected_member_id = act.get("member_id")
                            row_idx = target_row - 2
                            row_data = sheet_rows[row_idx]["full_row"] if row_idx < len(sheet_rows) else []
                            row_ign = (
                                sheet_rows[row_idx]["ign"]
                                if row_idx < len(sheet_rows) and sheet_rows[row_idx]["ign"]
                                else (act.get("expected_ign") or f"Slot_{slot_num}")
                            )
                            row_class = (
                                sheet_rows[row_idx]["class"]
                                if row_idx < len(sheet_rows) and sheet_rows[row_idx]["class"]
                                else (act.get("class") or "N/A")
                            )

                            # Determine operation ID from outbox or pending import
                            op_id = act.get("operation_id")
                            if not op_id and pending_imports:
                                op_id = pending_imports[0].get("id") or pending_imports[0].get("details", {}).get("file_checksum")
                            if not op_id:
                                op_id = f"IMPORT_OP_SLOT_{slot_num}"

                            # --- PRE-CLEARANCE SQL ASSERTION & GUARDED TRANSITION ---
                            # Verify slot in SQL before touching physical Google Sheet
                            slot_check = None
                            if hasattr(supabase_service, "get_roster_slots_map"):
                                live_slots = supabase_service.get_roster_slots_map(resolved_guild_id)
                                slot_check = live_slots.get(slot_num)

                            if not slot_check:
                                raise RuntimeError(f"Slot {slot_num} does not exist in SQL for guild {resolved_guild_id}!")

                            live_state = slot_check.get("slot_state")
                            live_member_id = slot_check.get("member_id")

                            # Guarded CONTESTED -> PENDING_ARCHIVE transition BEFORE clearing DB row
                            if live_state == "CONTESTED":
                                if not expected_member_id:
                                    raise RuntimeError(
                                        f"Cannot clear CONTESTED slot {slot_num} (Row {target_row}) without expected member UUID!"
                                    )
                                logger.info(
                                    f"Slot {slot_num} is CONTESTED. Executing guarded transition to PENDING_ARCHIVE "
                                    f"linked to member {expected_member_id} before physical clearance."
                                )
                                conn_trans = None
                                try:
                                    conn_trans = supabase_service.get_pg_connection()
                                    if not conn_trans:
                                        raise RuntimeError("Database connection unavailable for guarded slot transition.")
                                    with conn_trans.cursor() as cur_t:
                                        cur_t.execute("""
                                            UPDATE public.guild_roster_slots
                                            SET slot_state = 'PENDING_ARCHIVE',
                                                member_id = %s,
                                                notes = COALESCE(notes, '') || ' [Guarded transition from CONTESTED to PENDING_ARCHIVE]',
                                                updated_at = now()
                                            WHERE guild_id = %s AND slot_number = %s AND slot_state = 'CONTESTED';
                                        """, (expected_member_id, resolved_guild_id, slot_num))
                                        if cur_t.rowcount != 1:
                                            raise RuntimeError(
                                                f"Guarded transition failed: Slot {slot_num} could not transition from CONTESTED to PENDING_ARCHIVE."
                                            )
                                        conn_trans.commit()
                                finally:
                                    if conn_trans:
                                        try:
                                            conn_trans.close()
                                        except Exception:
                                            pass

                                # Re-fetch slot state after transition
                                live_slots = supabase_service.get_roster_slots_map(resolved_guild_id)
                                slot_check = live_slots.get(slot_num)
                                live_state = slot_check.get("slot_state") if slot_check else None
                                live_member_id = slot_check.get("member_id") if slot_check else None

                            # Assertions BEFORE clearing DB row
                            if live_state != "PENDING_ARCHIVE":
                                raise RuntimeError(
                                    f"Pre-clearance assertion failed: Slot {slot_num} must be in PENDING_ARCHIVE state "
                                    f"before physical row clearing! Found: '{live_state}'"
                                )

                            if str(live_member_id) != str(expected_member_id):
                                raise RuntimeError(
                                    f"Pre-clearance assertion failed: Slot {slot_num} member_id '{live_member_id}' "
                                    f"does not match expected member UUID '{expected_member_id}'! Aborting before physical clear."
                                )

                            # If physical row already has an occupant, snapshot and archive it
                            has_physical_occupant = bool(sheet_rows[row_idx].get("ign")) if row_idx < len(sheet_rows) else False
                            if has_physical_occupant:
                                snapshot = {
                                    "member_id": expected_member_id,
                                    "guild_id": resolved_guild_id,
                                    "slot_number": slot_num,
                                    "sheet_row": target_row,
                                    "operation_id": op_id,
                                    "ign": row_ign,
                                    "class": row_class,
                                    "gear_rating": row_data[2] if len(row_data) > 2 else "",
                                    "title": row_data[4] if len(row_data) > 4 else "",
                                    "build": row_data[5] if len(row_data) > 5 else "",
                                    "role": row_data[6] if len(row_data) > 6 else "",
                                    "enhancements": ", ".join(row_data[25:28]) if len(row_data) > 27 else "",
                                    "replaced_by": "SQL_IMPORT_DEACTIVATION",
                                    "officer": "Automated_SQL_Reconciler",
                                    "stats_json": str(row_data),
                                }
                                archived = sheets.archive_displaced_member(spreadsheet, snapshot)
                                if not archived:
                                    raise RuntimeError(f"Failed to archive pending slot member {row_ign} on row {target_row}.")

                                # 2. Clear DB row A:AH
                                db_clear_payload = [
                                    {"range": f"A{target_row}:G{target_row}", "values": [[""] * 7]},
                                    {"range": f"H{target_row}:P{target_row}", "values": [[""] * 9]},
                                    {"range": f"Q{target_row}:Y{target_row}", "values": [[""] * 9]},
                                    {"range": f"Z{target_row}:AB{target_row}", "values": [["", "", ""]]},
                                    {"range": f"AC{target_row}:AH{target_row}", "values": [[False, "", "", "", "", ""]]},
                                ]
                                pace_sheets_api_call(db_ws.batch_update, db_clear_payload)

                                # 3. Historical Attendance preservation:
                                # Departed members' historical attendance rows on the Attendance tab are preserved.
                                # Never clear A{target_row} blindly, as Attendance row positions do not match DB row positions.

                            # 4. Verify physical row cells are now blank
                            verify_cleared = pace_sheets_api_call(db_ws.get_values, f"A{target_row}:A{target_row}") or [[]]
                            if verify_cleared and verify_cleared[0] and verify_cleared[0][0]:
                                raise RuntimeError(f"Row {target_row} not cleared on Google Sheets after batch update!")

                            # 5. DURABLE ARCHIVE PROOF VERIFICATION
                            # CRITICAL: Never treat an empty physical row alone as proof of successful archival!
                            # Before confirming a SQL slot as AVAILABLE, verify proof that the expected historical
                            # occupant was durably archived for this guild, member UUID, sheet row, and operation.
                            archive_proof = sheets.find_durable_archive_record(
                                spreadsheet=spreadsheet,
                                guild_id=resolved_guild_id,
                                member_id=expected_member_id,
                                sheet_row=target_row,
                                operation_id=op_id,
                            )
                            if not archive_proof:
                                # Fallback search by member_id & sheet_row across any operation
                                archive_proof = sheets.find_durable_archive_record(
                                    spreadsheet=spreadsheet,
                                    guild_id=resolved_guild_id,
                                    member_id=expected_member_id,
                                    sheet_row=target_row,
                                    operation_id=None,
                                )

                            if not archive_proof:
                                logger.error(
                                    f"CRITICAL SAFETY VIOLATION: Physical row {target_row} is blank, but NO "
                                    f"durable archive proof was found for expected member {expected_member_id} on slot {slot_num}. "
                                    f"Preserving slot {slot_num} as PENDING_ARCHIVE to prevent data loss."
                                )
                                raise RuntimeError(
                                    f"Durable archive proof missing for member {expected_member_id} on slot {slot_num} (Row {target_row}). "
                                    f"Slot retained as PENDING_ARCHIVE."
                                )

                            # 5b. Verify lease still held before committing SQL slot transition
                            if not assert_lease_active(f"post_sheet_clear:slot_{slot_num}"):
                                raise RuntimeError(f"Worker lease lost after clearing row {target_row}; aborting before SQL slot transition.")

                            # 6. Confirm slot archived and cleared in SQL -> transitions to AVAILABLE
                            res_clear = supabase_service.confirm_slot_archived_and_cleared_sql(
                                resolved_guild_id, slot_num, expected_member_id
                            )
                            if not res_clear.get("success"):
                                raise RuntimeError(f"Failed to confirm slot {slot_num} cleared in SQL: {res_clear.get('error')}")

                            changes_applied += 1
                            logger.info(
                                f"Verified durable archive proof (Archive Row {archive_proof['row_number']}) for Row {target_row} ({row_ign}) "
                                f"and transitioned Slot {slot_num} to AVAILABLE in SQL."
                            )

                        elif act["action"] == "assign_pending_member_slot":
                            mem_id = act["member_id"]
                            new_ign = act["ign"]
                            new_class = act["class"]
                            new_role = act.get("role", "DPS")

                            # Pre-check lease before SQL slot allocation
                            if not assert_lease_active(f"pre_slot_assign:{new_ign}"):
                                raise RuntimeError(f"Worker lease lost before SQL slot assignment for {new_ign}.")

                            # 1. Allocate lowest available slot in SQL
                            res_assign = supabase_service.assign_roster_slot_sql(resolved_guild_id, mem_id)
                            if not res_assign.get("success"):
                                raise RuntimeError(f"Failed to assign roster slot for waiting member {new_ign}: {res_assign.get('error')}")

                            assigned_slot = res_assign["slot_number"]
                            target_row = res_assign["sheet_row"]

                            # 2. Get approved stats gear score if available
                            approved_gear = ""
                            if approved_stats_map and mem_id in approved_stats_map:
                                approved_gear = str(approved_stats_map[mem_id].get("stats", {}).get("gearRating") or "").strip()
                            elif hasattr(supabase_service, "get_approved_member_stats"):
                                st_block = supabase_service.get_approved_member_stats(mem_id)
                                if st_block and st_block.get("stats"):
                                    approved_gear = str(st_block["stats"].get("gearRating") or st_block["stats"].get("score") or "").strip()

                            # 3. Write new recruit to Google Sheet DB tab ONLY if not already present on DB tab
                            safe_ign = sheets.sanitize_sheet_cell_text(new_ign)
                            safe_class = sheets.sanitize_sheet_cell_text(new_class)
                            safe_role = sheets.sanitize_sheet_cell_text(new_role)

                            already_on_sheet_row = next(
                                (sm["row"] for sm in active_sheet_members if sm.get("sql_member", {}).get("id") == mem_id),
                                None,
                            )
                            if already_on_sheet_row is not None:
                                target_row = already_on_sheet_row
                                logger.info(
                                    f"Waiting member {new_ign} ({mem_id}) is already on DB row {target_row}; "
                                    f"skipping duplicate DB row write."
                                )
                            else:
                                # Never overwrite a row occupied by another active member when DB was sorted
                                if (
                                    0 <= target_row - 2 < len(sheet_rows)
                                    and "sql_member" in sheet_rows[target_row - 2]
                                    and vacant_sheet_rows
                                ):
                                    target_row = vacant_sheet_rows.pop(0)

                                db_write_payload = [
                                    {
                                        "range": f"A{target_row}:G{target_row}",
                                        "values": [[safe_ign, safe_class, approved_gear, "", "", "", safe_role]],
                                    },
                                    {"range": f"H{target_row}:P{target_row}", "values": [[""] * 9]},
                                    {"range": f"Q{target_row}:Y{target_row}", "values": [[""] * 9]},
                                    {"range": f"Z{target_row}:AB{target_row}", "values": [["", "", ""]]},
                                    {"range": f"AC{target_row}:AH{target_row}", "values": [[False, "", "", "", "", ""]]},
                                ]
                                extra_updates = _build_member_extra_stat_updates(
                                    mem_id, target_row, approved_stats_map, active_sql_members, sheet_rows
                                )
                                if extra_updates:
                                    db_write_payload.extend(extra_updates)
                                pace_sheets_api_call(db_ws.batch_update, db_write_payload, value_input_option="USER_ENTERED")

                            # Write Attendance tab (insert on confirmed free row with standard formulas; fails closed)
                            att_row = insert_new_member_attendance_row(spreadsheet, safe_ign)
                            if not att_row:
                                raise RuntimeError(f"Failed to insert member '{safe_ign}' on Attendance worksheet.")

                            # 4. Verify physical row on DB tab
                            v_row = pace_sheets_api_call(db_ws.get_values, f"A{target_row}:A{target_row}") or [[]]
                            v_ign = v_row[0][0] if v_row and v_row[0] else ""
                            if v_ign != safe_ign:
                                raise RuntimeError(f"Verification failed: Expected '{safe_ign}' at row {target_row}, found '{v_ign}'")

                            if not assert_lease_active(f"post_sheet_write:{new_ign}"):
                                raise RuntimeError(f"Worker lease lost after writing {new_ign} to Sheets.")

                            changes_applied += 1
                            logger.info(
                                f"Successfully allocated Slot {assigned_slot} (Row {target_row}) "
                                f"and wrote {new_ign} to Google Sheets."
                            )

                        elif act["action"] == "assign_vacant_slot":
                            mem_id = act["member_id"]
                            new_ign = act["ign"]
                            new_class = act["class"]
                            new_role = act.get("role", "DPS")

                            # 1. Check if member already has a slot in SQL
                            assigned_slot = None
                            target_row = None
                            if roster_slots_map:
                                for s_num, s_info in roster_slots_map.items():
                                    if s_info.get("member_id") == mem_id:
                                        assigned_slot = s_num
                                        target_row = s_info.get("sheet_row")
                                        break

                            if not assigned_slot:
                                res_assign = supabase_service.assign_roster_slot_sql(resolved_guild_id, mem_id)
                                if not res_assign.get("success"):
                                    raise RuntimeError(f"Failed to assign roster slot for missing member {new_ign}: {res_assign.get('error')}")
                                assigned_slot = res_assign["slot_number"]
                                target_row = res_assign["sheet_row"]

                            # Never overwrite a row occupied by another active member when DB was sorted
                            if (
                                target_row is not None
                                and 0 <= target_row - 2 < len(sheet_rows)
                                and "sql_member" in sheet_rows[target_row - 2]
                                and vacant_sheet_rows
                            ):
                                target_row = vacant_sheet_rows.pop(0)

                            # 2. Get approved stats gear score if available
                            approved_gear = ""
                            if approved_stats_map and mem_id in approved_stats_map:
                                approved_gear = str(approved_stats_map[mem_id].get("stats", {}).get("gearRating") or "").strip()
                            elif hasattr(supabase_service, "get_approved_member_stats"):
                                st_block = supabase_service.get_approved_member_stats(mem_id)
                                if st_block and st_block.get("stats"):
                                    approved_gear = str(st_block["stats"].get("gearRating") or st_block["stats"].get("score") or "").strip()

                            # 3. Write member to Google Sheet DB tab at target_row
                            safe_ign = sheets.sanitize_sheet_cell_text(new_ign)
                            safe_class = sheets.sanitize_sheet_cell_text(new_class)
                            safe_role = sheets.sanitize_sheet_cell_text(new_role)

                            db_write_payload = [
                                {
                                    "range": f"A{target_row}:G{target_row}",
                                    "values": [[safe_ign, safe_class, approved_gear, "", "", "", safe_role]],
                                },
                                {"range": f"H{target_row}:P{target_row}", "values": [[""] * 9]},
                                {"range": f"Q{target_row}:Y{target_row}", "values": [[""] * 9]},
                                {"range": f"Z{target_row}:AB{target_row}", "values": [["", "", ""]]},
                                {"range": f"AC{target_row}:AH{target_row}", "values": [[False, "", "", "", "", ""]]},
                            ]
                            extra_updates = _build_member_extra_stat_updates(
                                mem_id, target_row, approved_stats_map, active_sql_members, sheet_rows
                            )
                            if extra_updates:
                                db_write_payload.extend(extra_updates)
                            pace_sheets_api_call(db_ws.batch_update, db_write_payload, value_input_option="USER_ENTERED")

                            # Write Attendance tab (insert on confirmed free row with standard formulas; fails closed)
                            att_row = insert_new_member_attendance_row(spreadsheet, safe_ign)
                            if not att_row:
                                raise RuntimeError(f"Failed to insert member '{safe_ign}' on Attendance worksheet.")

                            # 4. Verify physical row on DB tab
                            v_row = pace_sheets_api_call(db_ws.get_values, f"A{target_row}:A{target_row}") or [[]]
                            v_ign = v_row[0][0] if v_row and v_row[0] else ""
                            if v_ign != safe_ign:
                                raise RuntimeError(f"Verification failed: Expected '{safe_ign}' at row {target_row}, found '{v_ign}'")

                            changes_applied += 1
                            logger.info(
                                f"Successfully placed missing member {new_ign} on Slot {assigned_slot} (Row {target_row}) on Google Sheets."
                            )



                        elif act["action"] == "clear_duplicate_active_row":
                            target_row = act["row"]
                            dup_ign = act["ign"]
                            db_clear_payload = [
                                {"range": f"A{target_row}:G{target_row}", "values": [[""] * 7]},
                                {"range": f"H{target_row}:P{target_row}", "values": [[""] * 9]},
                                {"range": f"Q{target_row}:Y{target_row}", "values": [[""] * 9]},
                                {"range": f"Z{target_row}:AB{target_row}", "values": [["", "", ""]]},
                                {"range": f"AC{target_row}:AH{target_row}", "values": [[False, "", "", "", "", ""]]},
                            ]
                            pace_sheets_api_call(db_ws.batch_update, db_clear_payload)
                            changes_applied += 1
                            logger.info(
                                f"Cleared duplicate active member row {target_row} ({dup_ign}) without archiving active member."
                            )

                        elif act["action"] == "archive_and_clear_ghost_row":
                            target_row = act["row"]
                            ghost_ign = act["ign"]
                            ghost_row_data = sheet_rows[target_row - 2]["full_row"]

                            # 1. Snapshot full row for ARCHIVE tab
                            snapshot = {
                                "ign": ghost_ign,
                                "class": act["class"],
                                "gear_rating": ghost_row_data[2] if len(ghost_row_data) > 2 else "",
                                "title": ghost_row_data[4] if len(ghost_row_data) > 4 else "",
                                "build": ghost_row_data[5] if len(ghost_row_data) > 5 else "",
                                "role": ghost_row_data[6] if len(ghost_row_data) > 6 else "",
                                "enhancements": ", ".join(ghost_row_data[25:28]) if len(ghost_row_data) > 27 else "",
                                "replaced_by": "SQL_RECONCILIATION_VACANCY",
                                "officer": "Automated_SQL_Reconciler",
                                "stats_json": str(ghost_row_data),
                            }
                            archived = sheets.archive_displaced_member(spreadsheet, snapshot)
                            if not archived:
                                raise RuntimeError(f"Failed to archive ghost member {ghost_ign} on row {target_row}.")

                            # 2. Clear DB row A:AH
                            db_clear_payload = [
                                {"range": f"A{target_row}:G{target_row}", "values": [[""] * 7]},
                                {"range": f"H{target_row}:P{target_row}", "values": [[""] * 9]},
                                {"range": f"Q{target_row}:Y{target_row}", "values": [[""] * 9]},
                                {"range": f"Z{target_row}:AB{target_row}", "values": [["", "", ""]]},
                                {"range": f"AC{target_row}:AH{target_row}", "values": [[False, "", "", "", "", ""]]},
                            ]
                            pace_sheets_api_call(db_ws.batch_update, db_clear_payload)

                            # 3. Historical Attendance preservation:
                            # Departed members' historical attendance rows on the Attendance tab are preserved.
                            # Never clear A{target_row} blindly, as Attendance row positions do not match DB row positions.

                            changes_applied += 1
                            logger.info(f"Successfully archived and cleared ghost row {target_row} ({ghost_ign}).")

                        elif act["action"] == "rename_sheet_member":
                            target_row = act["row"]
                            new_ign = act["new_ign"]
                            pace_sheets_api_call(db_ws.update_acell, f"A{target_row}", new_ign)
                            # Update Attendance tab (fails closed on missing, ambiguous, or failed rename)
                            att_ws = pace_sheets_api_call(spreadsheet.worksheet, "Attendance")
                            update_auxiliary_sheet_member_ign(att_ws, act["old_ign"], new_ign, act.get("aliases"), required=True)
                            # Update Guidelines tab (fails closed on missing, ambiguous, or failed rename)
                            gd_ws = pace_sheets_api_call(spreadsheet.worksheet, "Guidelines")
                            update_auxiliary_sheet_member_ign(gd_ws, act["old_ign"], new_ign, act.get("aliases"), required=True)
                            # Cascade rename onto Guild Auction Pending bids (scoped by member_id request_ids)
                            try:
                                update_auction_sheet_member_ign(
                                    spreadsheet,
                                    act["old_ign"],
                                    new_ign,
                                    member_id=act.get("member_id"),
                                )
                            except Exception as auc_ren_err:
                                logger.warning(f"Non-fatal Guild Auction rename cascade error for {new_ign}: {auc_ren_err}")
                            changes_applied += 1
                            logger.info(f"Successfully updated renamed member at row {target_row}: {act['old_ign']} -> {new_ign}")

                        elif act["action"] == "update_approved_stats":
                            target_row = act["row"]
                            diffs = act.get("differences", {})
                            if "gear_rating" in diffs:
                                new_gear = diffs["gear_rating"]["sql"]
                                try:
                                    d_gear = Decimal(str(new_gear).strip())
                                    if d_gear.is_finite() and d_gear % 1 == 0:
                                        new_gear = str(int(d_gear))
                                except Exception:
                                    pass
                                batched_stat_cell_updates.append({
                                    "range": f"C{target_row}",
                                    "values": [[new_gear]],
                                })
                            if "class" in diffs:
                                new_class = diffs["class"]["sql"]
                                batched_stat_cell_updates.append({
                                    "range": f"B{target_row}",
                                    "values": [[new_class]],
                                })

                            # Also synchronize full approved stats payload, build_type, ultimate, and card flags
                            mem_id = act.get("member_id")
                            extra_updates = _build_member_extra_stat_updates(
                                mem_id, target_row, approved_stats_map, active_sql_members, sheet_rows
                            )
                            if extra_updates:
                                batched_stat_cell_updates.extend(extra_updates)
                            batched_stat_actions.append(act)

                    except Exception as ex_act:
                        err_msg = f"Error executing planned action {act}: {ex_act}"
                        logger.error(err_msg, exc_info=True)
                        execution_errors.append(err_msg)

                if batched_stat_cell_updates:
                    try:
                        pace_sheets_api_call(
                            db_ws.batch_update,
                            batched_stat_cell_updates,
                            value_input_option="USER_ENTERED",
                        )
                        changes_applied += len(batched_stat_actions)
                        for b_act in batched_stat_actions:
                            logger.info(
                                f"Successfully updated approved stats for row {b_act['row']} ({b_act['ign']}): {b_act.get('differences', {})}"
                            )
                    except Exception as ex_batch:
                        err_msg = f"Error executing batched stat updates ({len(batched_stat_actions)} rows): {ex_batch}"
                        logger.error(err_msg, exc_info=True)
                        execution_errors.append(err_msg)

                if changes_applied > 0 and hasattr(sheets, "sort_db_roster_by_gear_rating"):
                    try:
                        sheets.sort_db_roster_by_gear_rating(spreadsheet, db_ws, resolved_guild_id)
                    except Exception as e_sort:
                        logger.warning(f"Post-reconciliation DB auto-sort note: {e_sort}")

        # 8b. Pending Import Outbox Synchronization

        rem_archive = []
        rem_waiting = []
        if hasattr(supabase_service, "get_pending_archive_slots"):
            rem_archive = supabase_service.get_pending_archive_slots(resolved_guild_id)
        if hasattr(supabase_service, "get_members_pending_slot_assignment"):
            rem_waiting = supabase_service.get_members_pending_slot_assignment(resolved_guild_id)

        if not dry_run and not execution_errors and not rem_archive and not rem_waiting and hasattr(supabase_service, "mark_guild_import_synced"):
            if not assert_lease_active("outbox_synchronization"):
                logger.critical("Worker lease lost before outbox sync. Retaining outbox as pending.")
                execution_errors.append("Worker lease lost before outbox sync.")
            else:
                for imp in pending_imports:
                    supabase_service.mark_guild_import_synced(imp["id"])
                    logger.info(f"Marked pending guild import {imp['id']} as synced.")
        elif pending_imports and (rem_archive or rem_waiting or execution_errors):
            logger.info(
                f"Outbox sync retained as 'pending': rem_archive={len(rem_archive)}, "
                f"rem_waiting={len(rem_waiting)}, errors={len(execution_errors)}"
            )

        if not dry_run:
            try:
                hydrated = _hydrate_sqlite_ign_cache(active_sql_members)
                if hydrated > 0:
                    logger.info(f"Hydrated {hydrated} active member IGN cache entry(ies) into local SQLite.")
            except Exception as hyd_err:
                logger.debug(f"SQLite IGN cache hydration notice: {hyd_err}")

            try:
                if hasattr(supabase_service, "sync_web_accounts_ign_drift"):
                    supabase_service.sync_web_accounts_ign_drift(self.guild_id)
            except Exception as web_drift_err:
                logger.debug(f"Web accounts IGN drift sync notice: {web_drift_err}")

        # 9. Update Telemetry
        writes_enabled = getattr(config, "ENABLE_SHEETS_SYNC_WRITES", False)
        status_val = "in_sync" if discrepancies_count == 0 else "discrepancies_detected"

        result = {
            "success": len(execution_errors) == 0,
            "dry_run": dry_run,
            "writes_enabled": writes_enabled,
            "write_gate_active": not writes_enabled,
            "safe_mode": not writes_enabled,
            "sync_applied": (not dry_run) and (changes_applied > 0),
            "outbox_synced": (not dry_run) and (len(pending_imports) > 0) and (len(execution_errors) == 0) and (len(rem_archive) == 0) and (len(rem_waiting) == 0),
            "status": status_val,
            "active_sql_count": active_count,
            "sheet_occupied_count": len(sheet_rows) - len(vacant_sheet_rows),
            "vacant_sheet_rows_count": len(vacant_sheet_rows),
            "vacant_sheet_rows": vacant_sheet_rows,
            "ghost_inactive_rows": [
                {"row": g["row"], "ign": g["ign"], "reason": g["reason"]}
                for g in ghost_inactive_rows
            ],
            "duplicate_active_rows": [
                {"row": d["row"], "ign": d["ign"], "reason": d["reason"]}
                for d in duplicate_active_rows
            ],
            "missing_from_sheet": [
                {"id": m["id"], "ign": m["ign"]} for m in missing_from_sheet
            ],
            "stat_discrepancies": stat_discrepancies,
            "fixture_violations": fixture_violations,
            "planned_actions": planned_actions,
            "changes_applied": changes_applied,
            "pending_imports": [imp["id"] for imp in pending_imports],
            "errors": execution_errors,
        }

        global _LAST_RECONCILIATION_TELEMETRY
        _LAST_RECONCILIATION_TELEMETRY = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "status": status_val,
            "dry_run": dry_run,
            "writes_enabled": writes_enabled,
            "write_gate_active": not writes_enabled,
            "safe_mode": not writes_enabled,
            "sync_applied": result["sync_applied"],
            "outbox_synced": result["outbox_synced"],
            "active_sql_count": active_count,
            "sheet_occupied_count": result["sheet_occupied_count"],
            "discrepancies_found": discrepancies_count,
            "ghost_rows": [g["ign"] for g in ghost_inactive_rows],
            "changes_applied": changes_applied,
            "errors": execution_errors,
        }

        stop_heartbeat.set()
        if heartbeat_thread and heartbeat_thread.is_alive():
            heartbeat_thread.join(timeout=1.0)

        return result

    async def reconcile_sql_to_sheets_async(
        self, dry_run: bool = True, max_retries: int = 3
    ) -> Dict[str, Any]:
        """Async wrapper offloading reconciliation execution to worker thread."""
        async with _ASYNC_RECONCILIATION_LOCK:
            return await asyncio.to_thread(
                self.reconcile_sql_to_sheets, dry_run=dry_run, max_retries=max_retries
            )

    def reconcile_sheet_lineup_to_sql(
        self, dry_run: bool = False, force: bool = False, max_retries: int = 3
    ) -> Dict[str, Any]:
        """
        Mirrors the Google Sheets 'LINEUP' tab (12 Elite + 18 Sub parties, column-major,
        plus GL & WOE raid/party leaders) into Supabase public.rosters and public.roster_slots
        for active/upcoming Guild League and Siege/WoE events.
        Uses a SHA-256 fingerprint in public.guild_settings so unchanged reads perform 0 SQL writes.
        """
        client = sheets.get_gspread_client()
        if not client:
            return {"success": False, "status": "error", "error": "Google Sheets client unavailable"}

        vals: Optional[List[List[str]]] = None
        last_err: Optional[Exception] = None
        for attempt in range(1, max_retries + 1):
            try:
                sh = pace_sheets_api_call(client.open_by_key, self.sheet_id)
                lineup_ws = None
                for ws in pace_sheets_api_call(sh.worksheets):
                    if ws.title.strip().upper() in ("LINEUP", "GL", "GUILD LINEUP"):
                        lineup_ws = ws
                        break
                if not lineup_ws:
                    return {"success": False, "status": "error", "error": "LINEUP tab not found"}
                vals = pace_sheets_api_call(lineup_ws.get_values, "A1:AB30") or []
                break
            except Exception as exc:
                last_err = exc
                if attempt < max_retries:
                    time.sleep(min(4.0, 0.8 * (2 ** (attempt - 1))))
                else:
                    logger.warning(f"Failed reading LINEUP!A1:AB30 after {max_retries} attempts: {exc}")
                    return {"success": False, "status": "error", "error": str(exc)}

        parsed = parse_lineup_sheet_grid(vals or [])

        conn = None
        try:
            conn = supabase_service.get_pg_connection()
            with conn.cursor() as cur:
                resolved_gid = self.guild_id or supabase_service.get_guild_id(cur)
                cur.execute(
                    """
                    SELECT id, ign, role, attendance_score, performance_score, previous_igns
                    FROM public.members
                    WHERE guild_id = %s AND status = 'Active'
                    """,
                    (resolved_gid,),
                )
                active_rows = cur.fetchall() or []

                by_clean: Dict[str, Dict[str, Any]] = {}
                by_norm: Dict[str, Dict[str, Any]] = {}
                for m_id, ign, role, att_score, perf_score, prev_igns in active_rows:
                    att_val = float(att_score) if att_score is not None else 100.0
                    perf_val = float(perf_score) if perf_score is not None else 0.0
                    info = {
                        "id": str(m_id),
                        "ign": str(ign or "").strip(),
                        "role": str(role or "DPS").strip() or "DPS",
                        "score": round((att_val + perf_val) / 2.0),
                    }
                    c_ign = sheets.clean_pilot_name(info["ign"]).strip().lower()
                    if c_ign:
                        by_clean[c_ign] = info
                        norm_ign = sheets.normalize_ign_string(c_ign)
                        if norm_ign:
                            by_norm[norm_ign] = info
                    for p_alias in (prev_igns or []):
                        cp = sheets.clean_pilot_name(str(p_alias or "")).strip().lower()
                        if cp and cp not in by_clean:
                            by_clean[cp] = info
                            np_alias = sheets.normalize_ign_string(cp)
                            if np_alias and np_alias not in by_norm:
                                by_norm[np_alias] = info

                def _resolve_member(raw_token: str) -> Optional[Dict[str, Any]]:
                    if not raw_token:
                        return None
                    for candidate in str(raw_token).split("/"):
                        stripped = candidate.replace("👑", "").replace("⭐", "").strip()
                        if not stripped:
                            continue
                        clean_cand = sheets.clean_pilot_name(stripped).strip().lower()
                        if clean_cand in by_clean:
                            return by_clean[clean_cand]
                        no_tick = clean_cand.lstrip("`").strip()
                        if no_tick and no_tick in by_clean:
                            return by_clean[no_tick]
                        norm_cand = sheets.normalize_ign_string(no_tick or clean_cand)
                        if norm_cand and norm_cand in by_norm:
                            return by_norm[norm_cand]
                    return None

                slot_templates: List[Dict[str, Any]] = []
                assigned_member_ids: Set[str] = set()
                unmatched_names: List[Tuple[str, int, int, str]] = []
                party_member_ids: Dict[str, Set[str]] = {}

                for raid_name, raid_prefix, total_parties, raw_parties in (
                    ("Elite Team", "elite", 12, parsed["elite_slots"]),
                    ("Sub Team", "sub", 18, parsed["sub_slots"]),
                ):
                    for p_num in range(1, total_parties + 1):
                        p_key = f"{raid_prefix}-party-{p_num}"
                        party_member_ids[p_key] = set()
                        raw_list = raw_parties.get(p_num, [])
                        for slot_idx in range(1, 6):
                            raw_name = raw_list[slot_idx - 1] if slot_idx <= len(raw_list) else ""
                            matched = _resolve_member(raw_name) if raw_name else None
                            if raw_name and not matched:
                                unmatched_names.append((raid_name, p_num, slot_idx, raw_name))
                            if matched and matched["id"] in assigned_member_ids:
                                logger.warning(
                                    f"[Lineup Mirror] Duplicate assignment for {matched['ign']} at {raid_name} P{p_num}S{slot_idx}; leaving duplicate slot vacant."
                                )
                                matched = None
                            if matched:
                                assigned_member_ids.add(matched["id"])
                                party_member_ids[p_key].add(matched["id"])

                            default_req_role = (
                                "Healer" if slot_idx == 1 else
                                "All-Rounder" if slot_idx == 2 else
                                "Support" if slot_idx == 3 else
                                "DPS"
                            )
                            slot_templates.append({
                                "raid_name": raid_name,
                                "party_number": p_num,
                                "slot_number": slot_idx,
                                "required_role": matched["role"] if matched else default_req_role,
                                "member_id": matched["id"] if matched else None,
                                "assigned_role": matched["role"] if matched else None,
                                "locked": False,
                                "score": matched["score"] if matched else None,
                            })

                elite_filled = sum(1 for s in slot_templates if s["raid_name"] == "Elite Team" and s["member_id"])
                sub_filled = sum(1 for s in slot_templates if s["raid_name"] == "Sub Team" and s["member_id"])

                if len(assigned_member_ids) < 30:
                    logger.warning(
                        f"[Lineup Mirror] Aborting mirror write: only {len(assigned_member_ids)} matched members (< 30 safety floor)."
                    )
                    return {
                        "success": False,
                        "status": "aborted_under_threshold",
                        "assigned_count": len(assigned_member_ids),
                        "elite_filled": elite_filled,
                        "sub_filled": sub_filled,
                        "unmatched": unmatched_names,
                    }

                raid_leaders_meta: Dict[str, str] = {}
                for group_id, raw_leader in parsed["raid_leaders"].items():
                    m = _resolve_member(raw_leader)
                    if m:
                        raid_leaders_meta[group_id] = m["id"]

                party_leaders_meta: Dict[str, str] = {}
                for p_key, raw_leader in parsed["inline_party_leaders"].items():
                    m = _resolve_member(raw_leader)
                    if m and m["id"] in party_member_ids.get(p_key, set()):
                        party_leaders_meta[p_key] = m["id"]
                for p_key, raw_leader in parsed["card_party_leaders"].items():
                    if p_key in party_leaders_meta:
                        continue
                    m = _resolve_member(raw_leader)
                    if m and m["id"] in party_member_ids.get(p_key, set()):
                        party_leaders_meta[p_key] = m["id"]

                party_names_meta = parsed["party_names"]

                # Select active & upcoming events in next 14 days (plus fallback to latest GL & WOE)
                cur.execute(
                    """
                    SELECT id, name, type::text, starts_at
                    FROM public.events
                    WHERE guild_id = %s
                      AND starts_at >= (now() - interval '4 hours')
                      AND starts_at <= (now() + interval '14 days')
                    ORDER BY starts_at ASC
                    """,
                    (resolved_gid,),
                )
                upcoming_events = list(cur.fetchall() or [])

                def _event_war_mode(ev_name: str, ev_type: str) -> str:
                    nl = (ev_name or "").lower()
                    tl = (ev_type or "").lower()
                    if tl == "woe" or "emperium" in tl or "siege" in nl or "woe" in nl:
                        return "WOE"
                    return "GL"

                target_events: List[Tuple[str, str, str, Any]] = [
                    (str(r[0]), str(r[1] or ""), str(r[2] or ""), r[3]) for r in upcoming_events
                ]
                seen_ev_ids = {e[0] for e in target_events}

                for needed_mode in ("GL", "WOE"):
                    if not any(_event_war_mode(e[1], e[2]) == needed_mode for e in target_events):
                        cur.execute(
                            """
                            SELECT id, name, type::text, starts_at
                            FROM public.events
                            WHERE guild_id = %s
                            ORDER BY starts_at DESC
                            LIMIT 15
                            """,
                            (resolved_gid,),
                        )
                        for eid, ename, etype, estarts in (cur.fetchall() or []):
                            eid_s = str(eid)
                            if eid_s not in seen_ev_ids and _event_war_mode(str(ename or ""), str(etype or "")) == needed_mode:
                                target_events.append((eid_s, str(ename or ""), str(etype or ""), estarts))
                                seen_ev_ids.add(eid_s)
                                break

                if not target_events:
                    return {"success": False, "status": "no_events", "error": "No target events found in public.events"}

                primary_event_id = target_events[0][0]
                fingerprint_payload = {
                    "primary_event_id": primary_event_id,
                    "target_event_ids": sorted(e[0] for e in target_events),
                    "slots": [
                        [s["raid_name"], s["party_number"], s["slot_number"], s["member_id"]]
                        for s in slot_templates
                    ],
                    "raid_leaders": raid_leaders_meta,
                    "party_leaders": party_leaders_meta,
                    "party_names": party_names_meta,
                }
                fingerprint = hashlib.sha256(
                    json.dumps(fingerprint_payload, sort_keys=True).encode("utf-8")
                ).hexdigest()

                cur.execute(
                    "SELECT value FROM public.guild_settings WHERE key = 'lineup_mirror_sha256' LIMIT 1"
                )
                prev_sha_row = cur.fetchone()
                prev_sha = str(prev_sha_row[0]).strip() if prev_sha_row and prev_sha_row[0] else ""

                if not force and prev_sha == fingerprint:
                    return {
                        "success": True,
                        "status": "in_sync",
                        "changed": False,
                        "dry_run": dry_run,
                        "fingerprint": fingerprint,
                        "assigned_count": len(assigned_member_ids),
                        "elite_filled": elite_filled,
                        "sub_filled": sub_filled,
                        "primary_event_id": primary_event_id,
                        "target_event_count": len(target_events),
                        "unmatched": unmatched_names,
                    }

                if dry_run:
                    return {
                        "success": True,
                        "status": "drift_detected",
                        "changed": True,
                        "dry_run": True,
                        "fingerprint": fingerprint,
                        "assigned_count": len(assigned_member_ids),
                        "elite_filled": elite_filled,
                        "sub_filled": sub_filled,
                        "primary_event_id": primary_event_id,
                        "target_event_count": len(target_events),
                        "raid_leaders_count": len(raid_leaders_meta),
                        "party_leaders_count": len(party_leaders_meta),
                        "unmatched": unmatched_names,
                    }

            # Apply atomic upsert across target events + guild_settings fingerprint
            now_utc = datetime.now(timezone.utc)
            now_iso = now_utc.isoformat()
            synced_rosters: List[str] = []

            with conn:
                with conn.cursor() as cur:
                    for idx, (ev_id, ev_name, ev_type, _) in enumerate(target_events):
                        ev_mode = _event_war_mode(ev_name, ev_type)
                        # Primary nearest event gets newest created_at so /api/roster/current (ORDER BY created_at DESC LIMIT 1) selects it
                        roster_created_at = (
                            now_utc if ev_id == primary_event_id else (now_utc - timedelta(seconds=idx + 1))
                        )

                        cur.execute(
                            "SELECT id, generated_meta FROM public.rosters WHERE event_id = %s ORDER BY created_at DESC LIMIT 1",
                            (ev_id,),
                        )
                        existing_r = cur.fetchone()
                        prev_meta = existing_r[1] if existing_r and isinstance(existing_r[1], dict) else {}
                        prev_rev = prev_meta.get("revision")
                        next_rev = (prev_rev + 1) if isinstance(prev_rev, int) else 1

                        merged_meta = {
                            **prev_meta,
                            "war_mode": ev_mode,
                            "revision": next_rev,
                            "party_names": party_names_meta,
                            "raid_leaders": raid_leaders_meta,
                            "party_leaders": party_leaders_meta,
                            "updated_at": now_iso,
                            "synced_from_sheet": now_iso,
                            "lineup_sha256": fingerprint,
                        }

                        if existing_r:
                            r_id = str(existing_r[0])
                            cur.execute(
                                """
                                UPDATE public.rosters
                                SET is_approved = true,
                                    generated_meta = %s::jsonb,
                                    created_at = %s
                                WHERE id = %s
                                """,
                                (json.dumps(merged_meta), roster_created_at, r_id),
                            )
                        else:
                            cur.execute(
                                """
                                INSERT INTO public.rosters (event_id, name, is_approved, generated_meta, created_at)
                                VALUES (%s, 'Official Guild Lineup', true, %s::jsonb, %s)
                                RETURNING id
                                """,
                                (ev_id, json.dumps(merged_meta), roster_created_at),
                            )
                            r_id = str(cur.fetchone()[0])

                        slot_rows_to_insert = [
                            (
                                r_id,
                                s["raid_name"],
                                s["party_number"],
                                s["slot_number"],
                                s["required_role"],
                                s["member_id"],
                                s["assigned_role"],
                                s["locked"],
                                s["score"],
                            )
                            for s in slot_templates
                        ]
                        cur.execute("DELETE FROM public.roster_slots WHERE roster_id = %s", (r_id,))
                        try:
                            from psycopg2.extras import execute_values
                            if type(cur).__module__.startswith("psycopg2"):
                                execute_values(
                                    cur,
                                    """
                                    INSERT INTO public.roster_slots (
                                        roster_id, raid_name, party_number, slot_number,
                                        required_role, member_id, assigned_role, locked, score
                                    )
                                    VALUES %s
                                    """,
                                    slot_rows_to_insert,
                                )
                            else:
                                raise TypeError("mock cursor")
                        except Exception:
                            cur.executemany(
                                """
                                INSERT INTO public.roster_slots (
                                    roster_id, raid_name, party_number, slot_number,
                                    required_role, member_id, assigned_role, locked, score
                                )
                                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                                """,
                                slot_rows_to_insert,
                            )
                        synced_rosters.append(r_id)

                    cur.execute(
                        """
                        INSERT INTO public.guild_settings (key, value)
                        VALUES
                            ('lineup_mirror_sha256', %s),
                            ('lineup_mirror_synced_at', %s)
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                        """,
                        (fingerprint, now_iso),
                    )

            logger.info(
                f"✅ [Lineup Mirror] Synced Google Sheet LINEUP -> {len(synced_rosters)} upcoming roster(s) "
                f"(Elite {elite_filled}/60, Sub {sub_filled}/90, Total {len(assigned_member_ids)})."
            )
            return {
                "success": True,
                "status": "synced",
                "changed": True,
                "dry_run": False,
                "fingerprint": fingerprint,
                "assigned_count": len(assigned_member_ids),
                "elite_filled": elite_filled,
                "sub_filled": sub_filled,
                "primary_event_id": primary_event_id,
                "target_event_count": len(target_events),
                "roster_ids": synced_rosters,
                "raid_leaders_count": len(raid_leaders_meta),
                "party_leaders_count": len(party_leaders_meta),
                "unmatched": unmatched_names,
            }
        except Exception as exc:
            logger.error(f"Error mirroring Google Sheet LINEUP to Supabase: {exc}", exc_info=True)
            return {"success": False, "status": "error", "error": str(exc)}
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass

    async def reconcile_sheet_lineup_to_sql_async(
        self, dry_run: bool = False, force: bool = False, max_retries: int = 3
    ) -> Dict[str, Any]:
        """Async wrapper offloading LINEUP -> SQL mirror execution to worker thread."""
        async with _ASYNC_RECONCILIATION_LOCK:
            return await asyncio.to_thread(
                self.reconcile_sheet_lineup_to_sql,
                dry_run=dry_run,
                force=force,
                max_retries=max_retries,
            )


# Global singleton instance
_DEFAULT_RECONCILER = RosterReconciler()


def get_roster_reconciler(
    guild_id: Optional[str] = None, sheet_id: Optional[str] = None
) -> RosterReconciler:
    if guild_id or sheet_id:
        return RosterReconciler(guild_id=guild_id, sheet_id=sheet_id)
    return _DEFAULT_RECONCILER


def get_last_reconciliation_telemetry() -> Dict[str, Any]:
    return dict(_LAST_RECONCILIATION_TELEMETRY)


async def trigger_roster_sync_event(event_type: str, details: Optional[Dict[str, Any]] = None):
    """
    Event-driven trigger called after onboarding approval, deactivation, or stat update.
    Executes in background without blocking the Discord interaction.
    Safe First-Deployment Gate: Passes dry_run according to ENABLE_SHEETS_SYNC_WRITES.
    """
    logger.info(f"Triggering event-driven roster sync: event={event_type}, details={details}")
    try:
        reconciler = get_roster_reconciler()
        writes_enabled = getattr(config, "ENABLE_SHEETS_SYNC_WRITES", False)
        result = await reconciler.reconcile_sql_to_sheets_async(dry_run=not writes_enabled)
        logger.info(f"Event-driven roster sync completed: status={result.get('status')}, dry_run={result.get('dry_run')}")
    except Exception as e:
        logger.error(f"Event-driven roster sync error: {e}", exc_info=True)


async def check_and_process_pending_sync_request(reconciler) -> Optional[Dict[str, Any]]:
    """
    Checks public.guild_settings for an on-demand sync request dispatched from the Web Portal.
    If a pending request is found, executes the reconciliation and records completion.
    """
    try:
        with supabase_service.get_pg_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT key, value FROM public.guild_settings WHERE key IN (%s, %s, %s)",
                    ('sheet_sync_requested_at', 'sheet_sync_completed_at', 'sheet_sync_status')
                )
                settings = dict(cur.fetchall())
    except Exception as e:
        logger.debug(f"Failed to query guild_settings for sync trigger: {e}")
        return None

    requested_at = settings.get('sheet_sync_requested_at')
    completed_at = settings.get('sheet_sync_completed_at')
    status = settings.get('sheet_sync_status')

    if not requested_at or status != 'pending':
        return None

    if completed_at and completed_at >= requested_at:
        return None

    logger.info(f"🔄 On-demand Google Sheets sync request detected (requested_at={requested_at}). Executing...")

    try:
        with supabase_service.get_pg_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO public.guild_settings (key, value)
                    VALUES ('sheet_sync_status', 'processing')
                    ON CONFLICT (key) DO UPDATE SET value = 'processing'
                """)
                conn.commit()
    except Exception as e:
        logger.warning(f"Failed to update sheet_sync_status to processing in guild_settings: {e}")

    writes_enabled = getattr(config, "ENABLE_SHEETS_SYNC_WRITES", False)
    try:
        result = await reconciler.reconcile_sql_to_sheets_async(dry_run=not writes_enabled)
        lineup_res: Dict[str, Any] = {}
        if hasattr(reconciler, "reconcile_sheet_lineup_to_sql_async"):
            lineup_res = await reconciler.reconcile_sheet_lineup_to_sql_async(dry_run=False, force=True)
        res_json = json.dumps({
            "status": result.get("status"),
            "active_sql_count": result.get("active_sql_count"),
            "changes_applied": result.get("changes_applied", 0),
            "discrepancies": len(result.get("planned_actions", [])),
            "lineup_mirror_status": lineup_res.get("status"),
            "lineup_assigned_count": lineup_res.get("assigned_count"),
        })

        with supabase_service.get_pg_connection() as conn:
            with conn.cursor() as cur:
                now_iso = datetime.now(timezone.utc).isoformat()
                cur.execute("""
                    INSERT INTO public.guild_settings (key, value)
                    VALUES 
                        ('sheet_sync_status', 'completed'),
                        ('sheet_sync_completed_at', %s),
                        ('sheet_sync_result', %s)
                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                """, (now_iso, res_json))
                conn.commit()
        logger.info(f"✅ On-demand Google Sheets sync completed: status={result.get('status')}, changes={result.get('changes_applied')}")
        return result
    except Exception as sync_err:
        logger.error(f"❌ On-demand Google Sheets sync failed: {sync_err}", exc_info=True)
        try:
            with supabase_service.get_pg_connection() as conn:
                with conn.cursor() as cur:
                    now_iso = datetime.now(timezone.utc).isoformat()
                    cur.execute("""
                        INSERT INTO public.guild_settings (key, value)
                        VALUES 
                            ('sheet_sync_status', 'error'),
                            ('sheet_sync_completed_at', %s),
                            ('sheet_sync_result', %s)
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                    """, (now_iso, json.dumps({"error": str(sync_err)})))
                    conn.commit()
        except Exception:
            pass
        return None


def format_reconciliation_action_summary(a: Dict[str, Any]) -> str:
    """
    Format a planned or applied reconciliation action into a concise, human-readable summary.
    """
    def _fmt_val(v: Any) -> str:
        try:
            num = float(str(v).replace(",", "").strip())
            if num.is_integer():
                return f"{int(num):,}"
            return f"{num:,.2f}"
        except (ValueError, TypeError):
            return str(v)

    act_name = a.get("action") or a.get("type") or "change"
    ign = a.get("ign", "Unknown")
    row = a.get("row")
    row_str = f" (Row {row})" if row is not None else ""

    if act_name == "update_approved_stats":
        diffs = a.get("differences", {})
        diff_strs = []
        if "gear_rating" in diffs:
            old_g = diffs["gear_rating"].get("sheet", "?")
            new_g = diffs["gear_rating"].get("sql", "?")
            diff_strs.append(f"Gear: {_fmt_val(old_g)} ➔ {_fmt_val(new_g)}")
        if "class" in diffs:
            old_c = diffs["class"].get("sheet", "?")
            new_c = diffs["class"].get("sql", "?")
            diff_strs.append(f"Class: {old_c} ➔ {new_c}")
        for k, v in diffs.items():
            if k not in ("gear_rating", "class") and isinstance(v, dict):
                diff_strs.append(f"{k}: {v.get('sheet', '?')} ➔ {v.get('sql', '?')}")
        detail = f" — {', '.join(diff_strs)}" if diff_strs else ""
        return f"• Stat Sync: {ign}{row_str}{detail}"

    if act_name == "rename_sheet_member":
        return f"• Rename: {a.get('old_ign', ign)} ➔ {a.get('new_ign', '?')}{row_str}"

    if act_name == "archive_and_clear_ghost_row":
        cls_info = f", Class: {a.get('class')}" if a.get("class") else ""
        return f"• Cleared Inactive Ghost: {ign}{row_str}{cls_info}"

    if act_name == "archive_and_clear_pending_archive_slot":
        slot_num = a.get("slot_number", "?")
        target_ign = a.get("expected_ign") or ign or "Vacant"
        return f"• Cleared Archived Slot #{slot_num}: {target_ign}{row_str}"

    if act_name in ("assign_pending_member_slot", "assign_vacant_slot"):
        cls_info = f" (Class: {a.get('class', 'N/A')})" if a.get("class") else ""
        return f"• Placed Member: {ign}{cls_info}"

    # Legacy or fallback
    discord_str = f" (Discord: {a.get('discord_id')})" if a.get("discord_id") else ""
    return f"• {act_name}: {ign}{row_str}{discord_str}"


def _normalize_active_auction_status(raw_status: Any) -> Optional[str]:
    """Normalizes active ledger statuses ('Pending' / 'Awarded'); returns None for Cancelled/other."""
    s = str(raw_status or "").strip().lower()
    if s == "pending":
        return "Pending"
    if s == "awarded":
        return "Awarded"
    return None


def check_auction_queue_parity_sync() -> Dict[str, Any]:
    """
    Synchronous active-ledger parity check comparing non-test Pending & Awarded
    auction rows by request_id and status between Google Sheets and Supabase.

    Cancelled* rows are intentionally excluded because cogs/guild_auction.py never
    appends pre-sync cancellations to Google Sheets and soft-deletes sheet-removed
    rows as 'Cancelled (Removed from Sheet)' in Supabase.
    """
    sheet_active: Dict[str, str] = {}
    db_active: Dict[str, str] = {}
    try:
        from services import sheets as sheets_service
        client = sheets_service.get_gspread_client()
        if client:
            sheet_id = config.MASTER_ROSTER_SHEET_ID
            tab_name = getattr(config, "GUILD_AUCTION_SHEET_TAB", "Guild Auction")
            sh = client.open_by_key(sheet_id)
            ws = sh.worksheet(tab_name)
            all_rows = ws.get_all_values()
            data_rows = all_rows[1:] if len(all_rows) > 1 else []
            for r in data_rows:
                if len(r) <= 6:
                    continue
                rid = r[6].strip()
                if not rid or rid.startswith("stg-test"):
                    continue
                norm_status = _normalize_active_auction_status(r[5] if len(r) > 5 else "")
                if norm_status:
                    sheet_active[rid] = norm_status
    except Exception as e_sheet:
        logger.warning(f"[Auction Watchdog] Could not read Google Sheet for auction parity check: {e_sheet}")
        return {"error": str(e_sheet), "in_sync": True}

    try:
        from services.supabase_service import get_pg_connection
        conn = get_pg_connection()
        if conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT request_id, status
                        FROM public.auction_requests
                        WHERE request_id NOT LIKE 'stg-test%'
                          AND LOWER(TRIM(COALESCE(status, ''))) IN ('pending', 'awarded')
                        """
                    )
                    for row in cur.fetchall() or []:
                        rid = str(row[0] or "").strip()
                        norm_status = _normalize_active_auction_status(row[1])
                        if rid and norm_status:
                            db_active[rid] = norm_status
            finally:
                conn.close()
    except Exception as e_db:
        logger.warning(f"[Auction Watchdog] Could not query Supabase for auction parity check: {e_db}")
        return {"error": str(e_db), "in_sync": True}

    sheet_ids = set(sheet_active.keys())
    db_ids = set(db_active.keys())
    missing_from_sheet = sorted(db_ids - sheet_ids)
    missing_from_db = sorted(sheet_ids - db_ids)
    status_mismatches = sorted(
        rid for rid in (sheet_ids & db_ids) if sheet_active[rid] != db_active[rid]
    )

    sheet_count = len(sheet_active)
    db_count = len(db_active)
    delta = len(missing_from_sheet) + len(missing_from_db) + len(status_mismatches)
    in_sync = (delta == 0)
    return {
        "sheet_count": sheet_count,
        "db_count": db_count,
        "delta": delta,
        "in_sync": in_sync,
        "missing_from_sheet": missing_from_sheet,
        "missing_from_db": missing_from_db,
        "status_mismatches": status_mismatches,
        "error": None
    }


async def verify_auction_queue_alignment(bot=None) -> Dict[str, Any]:
    """
    Asynchronous auction queue watchdog check.
    Offloads synchronous gspread and SQL queries to a thread pool.
    Dispatches warning alerts to Discord officers if active-ledger parity drift is detected.
    """
    try:
        parity = await asyncio.to_thread(check_auction_queue_parity_sync)
        if parity.get("error"):
            return parity

        sheet_count = parity.get("sheet_count", 0)
        db_count = parity.get("db_count", 0)
        delta = parity.get("delta", 0)
        in_sync = parity.get("in_sync", True)
        missing_from_sheet = parity.get("missing_from_sheet") or []
        missing_from_db = parity.get("missing_from_db") or []
        status_mismatches = parity.get("status_mismatches") or []

        if in_sync:
            logger.info(
                f"✅ [Auction Watchdog] Active ledger parity verified: "
                f"Sheet ({sheet_count}) == Supabase ({db_count}) Pending/Awarded bids."
            )
        else:
            logger.warning(
                f"⚠️ [Auction Watchdog] Active auction drift detected: "
                f"Sheet={sheet_count}, Supabase={db_count}, "
                f"missing_in_sheet={len(missing_from_sheet)}, "
                f"missing_in_db={len(missing_from_db)}, "
                f"status_mismatches={len(status_mismatches)} (Total Delta: {delta})."
            )
            try:
                import services.alert_service as alert_svc
                fields = [
                    {"name": "Active Sheet Bids", "value": f"`{sheet_count}`", "inline": True},
                    {"name": "Active Supabase Bids", "value": f"`{db_count}`", "inline": True},
                    {"name": "Parity Delta", "value": f"⚠️ `{delta}` issue(s)", "inline": True},
                ]
                if missing_from_sheet:
                    sample = ", ".join(f"`{rid}`" for rid in missing_from_sheet[:5])
                    more = f" (+{len(missing_from_sheet) - 5} more)" if len(missing_from_sheet) > 5 else ""
                    fields.append({"name": f"Missing in Sheet ({len(missing_from_sheet)})", "value": f"{sample}{more}", "inline": False})
                if missing_from_db:
                    sample = ", ".join(f"`{rid}`" for rid in missing_from_db[:5])
                    more = f" (+{len(missing_from_db) - 5} more)" if len(missing_from_db) > 5 else ""
                    fields.append({"name": f"Missing in Supabase ({len(missing_from_db)})", "value": f"{sample}{more}", "inline": False})
                if status_mismatches:
                    sample = ", ".join(f"`{rid}`" for rid in status_mismatches[:5])
                    more = f" (+{len(status_mismatches) - 5} more)" if len(status_mismatches) > 5 else ""
                    fields.append({"name": f"Status Mismatches ({len(status_mismatches)})", "value": f"{sample}{more}", "inline": False})

                await alert_svc.send_officer_alert(
                    title="⚠️ [Auction Watchdog] Auction Data Drift Detected",
                    description=(
                        f"Periodic watchdog detected **{delta} active-ledger discrepancy(ies)** "
                        f"(`Pending`/`Awarded`) between the Google Sheet Master Roster and Supabase PostgreSQL."
                    ),
                    severity="warning",
                    fields=fields,
                    category="auction_drift_warning",
                )
            except Exception as alert_err:
                logger.warning(f"Failed to dispatch auction watchdog alert: {alert_err}")

        return parity
    except Exception as e:
        logger.error(f"Error in verify_auction_queue_alignment: {e}", exc_info=True)
        return {"error": str(e), "in_sync": True}


async def run_periodic_reconciliation_loop(bot, interval_seconds: int = 1800):
    """
    Background periodic reconciliation loop running in Discord Bot.
    Runs every `interval_seconds` (default 30 mins) to detect and log drift.
    Also polls every 15 seconds to immediately process on-demand web portal requests.
    Safe First-Deployment Gate: In safe mode, runs read-only with zero sheet writes.
    """
    await bot.wait_until_ready()
    writes_enabled = getattr(config, "ENABLE_SHEETS_SYNC_WRITES", False)
    logger.info(
        f"Started periodic roster reconciliation loop (interval={interval_seconds}s, "
        f"writes_enabled={writes_enabled}, safe_mode={not writes_enabled})."
    )
    reconciler = get_roster_reconciler()
    while not bot.is_closed():
        try:
            writes_enabled = getattr(config, "ENABLE_SHEETS_SYNC_WRITES", False)
            result = await reconciler.reconcile_sql_to_sheets_async(dry_run=not writes_enabled)
            discrepancies = result.get('planned_actions', [])
            logger.info(
                f"Periodic roster reconciliation check: status={result.get('status')}, "
                f"dry_run={result.get('dry_run')}, "
                f"active_sql={result.get('active_sql_count')}, "
                f"discrepancies={len(discrepancies)}"
            )

            # Continuous Auction Watchdog: Verify parity between Google Sheets and Supabase
            try:
                await verify_auction_queue_alignment(bot)
            except Exception as auc_err:
                logger.warning(f"Auction watchdog non-fatal error: {auc_err}")

            # Piggyback lightweight SHA-256-guarded LINEUP -> Website mirror check
            try:
                if hasattr(reconciler, "reconcile_sheet_lineup_to_sql_async"):
                    await reconciler.reconcile_sheet_lineup_to_sql_async(dry_run=False, force=False)
            except Exception as lineup_err:
                logger.warning(f"Periodic LINEUP mirror check non-fatal error: {lineup_err}")

            if discrepancies:
                try:
                    import services.alert_service as alert_svc
                    sample_diffs = "\n".join(
                        format_reconciliation_action_summary(a)
                        for a in discrepancies[:5]
                    )
                    if len(discrepancies) > 5:
                        sample_diffs += f"\n... and {len(discrepancies) - 5} more"

                    sync_applied = result.get("sync_applied", False)
                    dry_run = result.get("dry_run", False)
                    errors = result.get("errors", [])

                    # TIER 1: Successful Live Auto-Sync to Google Sheets
                    if sync_applied and not errors:
                        changes_count = result.get("changes_applied", len(discrepancies))
                        await alert_svc.send_officer_alert(
                            title="✅ [Roster Sync] Google Sheets Mirror Updated",
                            description=(
                                f"Periodic reconciliation automatically synchronized **{changes_count}** "
                                f"member update(s) to Google Sheets."
                            ),
                            severity="success",
                            fields=[
                                {"name": "Active SQL Members", "value": f"`{result.get('active_sql_count', 0)}`", "inline": True},
                                {"name": "Updated Records", "value": f"`{changes_count}`", "inline": True},
                                {"name": "Mirror Parity", "value": "✅ In Sync", "inline": True},
                                {"name": "Sync Summary", "value": f"```{sample_diffs}```", "inline": False},
                            ],
                            category="roster_reconciliation_sync",
                        )
                    # TIER 2A: Write Execution Errors
                    elif errors:
                        err_summary = "\n".join(f"• {e}" for e in errors[:3])
                        await alert_svc.send_officer_alert(
                            title="⚠️ [Roster Sync] Sync Execution Errors",
                            description=(
                                f"Periodic reconciliation attempted to apply updates, but encountered **{len(errors)}** error(s)."
                            ),
                            severity="warning",
                            fields=[
                                {"name": "Active SQL Members", "value": f"`{result.get('active_sql_count', 0)}`", "inline": True},
                                {"name": "Error Count", "value": f"`{len(errors)}`", "inline": True},
                                {"name": "Errors", "value": f"```{err_summary}```", "inline": False},
                                {"name": "Pending Actions", "value": f"```{sample_diffs}```", "inline": False},
                            ],
                            category="roster_reconciliation_error",
                        )
                    # TIER 2B: Dry Run / Safe Mode (Writes Gated) or Unapplied Discrepancies
                    else:
                        mode_note = " (Safe Mode / Dry Run)" if dry_run else ""
                        desc = (
                            f"Periodic reconciliation discovered **{len(discrepancies)}** discrepancy(ies). "
                            f"Live writes are currently gated (`ENABLE_SHEETS_SYNC_WRITES=False`)."
                            if dry_run else
                            f"Periodic reconciliation discovered **{len(discrepancies)}** discrepancy(ies) "
                            f"between authoritative SQL state and Google Sheets/cache."
                        )
                        await alert_svc.send_officer_alert(
                            title=f"⚠️ [Roster Sync] Discrepancies Detected{mode_note}",
                            description=desc,
                            severity="warning",
                            fields=[
                                {"name": "Active SQL Members", "value": f"`{result.get('active_sql_count', 0)}`", "inline": True},
                                {"name": "Discrepancy Count", "value": f"`{len(discrepancies)}`", "inline": True},
                                {"name": "Sample Differences", "value": f"```{sample_diffs}```", "inline": False},
                            ],
                            category="roster_reconciliation_drift",
                        )
                except Exception as alert_err:
                    logger.warning(f"Failed to dispatch reconciliation alert: {alert_err}")
        except Exception as e:
            logger.error(f"Error in periodic roster reconciliation loop: {e}", exc_info=True)
            try:
                import services.alert_service as alert_svc
                await alert_svc.send_officer_alert(
                    title="🚨 [CRITICAL] Roster Reconciliation Loop Error",
                    description=f"Periodic reconciliation encountered an error: `{e}`",
                    severity="critical",
                    category="roster_reconciliation_error",
                )
            except Exception:
                pass
        await asyncio.sleep(interval_seconds)


async def run_on_demand_sync_listener(bot, poll_interval_seconds: int = 15):
    """
    Dedicated background task polling public.guild_settings every `poll_interval_seconds`
    for on-demand sync triggers requested via Web Portal.
    """
    await bot.wait_until_ready()
    logger.info(f"Started on-demand roster sync listener (poll_interval={poll_interval_seconds}s).")
    reconciler = get_roster_reconciler()
    while not bot.is_closed():
        try:
            await check_and_process_pending_sync_request(reconciler)
        except Exception as e:
            logger.debug(f"Error in on-demand sync check: {e}")
        await asyncio.sleep(poll_interval_seconds)


async def run_war_window_lineup_mirror_loop(
    bot, step_minutes: int = 5, idle_poll_seconds: int = 60
):
    """
    War-Night Window LINEUP -> Website mirror loop.
    Active only on Tuesday, Thursday, and Sunday between 8:45 PM and 10:15 PM GMT+8 (Asia/Manila),
    firing every `step_minutes` (default 5 min, hitting exact 9:30 PM and 10:00 PM clock marks)
    with SHA-256 change detection so unchanged reads perform zero SQL writes.
    Completely idle (zero Google Sheets API calls) outside war windows.
    """
    await bot.wait_until_ready()
    logger.info(
        f"Started war-window LINEUP mirror loop (Tue/Thu/Sun 20:45-22:15 GMT+8, step={step_minutes}m)."
    )
    reconciler = get_roster_reconciler()
    while not bot.is_closed():
        try:
            now_utc = datetime.now(timezone.utc)
            if is_war_lineup_mirror_window(now_utc):
                res = await reconciler.reconcile_sheet_lineup_to_sql_async(dry_run=False, force=False)
                logger.info(
                    f"[War-Window Lineup Mirror] status={res.get('status')}, "
                    f"changed={res.get('changed')}, assigned={res.get('assigned_count')}"
                )
                sleep_sec = seconds_until_next_war_mirror_tick(
                    datetime.now(timezone.utc), step_minutes=step_minutes
                )
                await asyncio.sleep(sleep_sec)
            else:
                await asyncio.sleep(idle_poll_seconds)
        except Exception as exc:
            logger.warning(f"[War-Window Lineup Mirror] loop error: {exc}")
            await asyncio.sleep(idle_poll_seconds)
