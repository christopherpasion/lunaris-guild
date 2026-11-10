"""
scripts/sync_lineup_sheet_to_web.py
Authoritative Synchronization:
Live Google Sheets 'LINEUP' Tab (LUNARIS_202610) -> Supabase PostgreSQL Active Roster Slots.

Invariants:
- Preserves 100% of raid_leaders, party_leaders, and party_names in public.rosters.generated_meta.
- Maps 12 Elite squads (60 slots) and 18 Sub squads (90 slots).
- Matches members in public.members using authoritative IGN and previous_igns aliases.
- Open/vacant or departed slots are recorded as member_id = NULL without modifying public.members.
- Strictly adheres to the 150-member ceiling (NO inserts into public.members).
- Dry-run capability (--commit flag to persist).
"""

import os
import sys
import argparse
import datetime
import logging
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
load_dotenv()

import config
import services.sheets as sheets
import services.supabase_service as ss

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("SyncLineupSheet")

ACTIVE_ROSTER_ID = "1587f38a-ed60-4eee-b9f2-5d52daea67ed"
SHEET_ID = getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")

# Elite Party Layout (12 parties, 5 slots each)
ELITE_PARTY_MAP = {
    1: (1, 5, 10),
    2: (3, 5, 10),
    3: (5, 5, 10),
    4: (7, 5, 10),
    5: (1, 13, 18),
    6: (3, 13, 18),
    7: (5, 13, 18),
    8: (7, 13, 18),
    9: (1, 21, 26),
    10: (3, 21, 26),
    11: (5, 21, 26),
    12: (7, 21, 26),
}

# Sub Party Layout (18 parties, 5 slots each)
SUB_PARTY_MAP = {
    1: (12, 5, 10),
    2: (14, 5, 10),
    3: (16, 5, 10),
    4: (18, 5, 10),
    5: (20, 5, 10),
    6: (22, 5, 10),
    7: (12, 12, 17),
    8: (14, 12, 17),
    9: (16, 12, 17),
    10: (18, 12, 17),
    11: (20, 12, 17),
    12: (22, 12, 17),
    13: (12, 19, 24),
    14: (14, 19, 24),
    15: (16, 19, 24),
    16: (18, 19, 24),
    17: (20, 19, 24),
    18: (22, 19, 24),
}


def normalize_clean_name(raw_name: str) -> str:
    if not raw_name:
        return ""
    cleaned = sheets.clean_pilot_name(raw_name)
    cleaned = cleaned.replace("👑", "").replace("⭐", "").strip()
    return cleaned


def parse_lineup_grid(ws):
    vals = ws.get_all_values()
    logger.info(f"Loaded {len(vals)} rows from Google Sheet tab '{ws.title}'.")

    elite_slots = {}
    elite_party_leaders = {}
    for p_num, (col_idx, r_start, r_end) in ELITE_PARTY_MAP.items():
        elite_slots[p_num] = []
        for r in range(r_start, r_end):
            raw = ""
            if r < len(vals) and col_idx < len(vals[r]):
                raw = vals[r][col_idx].strip()
            cleaned = normalize_clean_name(raw)
            if "👑" in raw or "⭐" in raw:
                elite_party_leaders[p_num] = cleaned.lower()
            elite_slots[p_num].append(cleaned)

    # Detect party leaders from K11:K22 (rows 10..21, col 10)
    for p_num in range(1, 13):
        r = 9 + p_num
        if r < len(vals) and len(vals[r]) > 10:
            k_val = normalize_clean_name(vals[r][10].strip()).lower()
            if k_val:
                elite_party_leaders[p_num] = k_val

    sub_slots = {}
    sub_party_leaders = {}
    for p_num, (col_idx, r_start, r_end) in SUB_PARTY_MAP.items():
        sub_slots[p_num] = []
        for r in range(r_start, r_end):
            raw = ""
            if r < len(vals) and col_idx < len(vals[r]):
                raw = vals[r][col_idx].strip()
            cleaned = normalize_clean_name(raw)
            if "👑" in raw or "⭐" in raw:
                sub_party_leaders[p_num] = cleaned.lower()
            sub_slots[p_num].append(cleaned)

    # Detect Sub party leaders from Z8:Z25 (rows 7..24, col 25)
    for p_num in range(1, 19):
        r = 6 + p_num
        if r < len(vals) and len(vals[r]) > 25:
            z_val = normalize_clean_name(vals[r][25].strip()).lower()
            if z_val:
                sub_party_leaders[p_num] = z_val

    # Raid leaders from rows 5, 6, 7 (columns 9 & 10)
    sheet_raid_leaders = {}
    for r in (5, 6, 7):
        if r < len(vals) and len(vals[r]) > 10:
            lane = vals[r][9].strip().upper()
            name = normalize_clean_name(vals[r][10].strip()).lower()
            if lane and name:
                sheet_raid_leaders[lane] = name

    # Sub raid leaders from rows 2, 3, 4 (col 25) [Z3:Z5]
    for r in (2, 3, 4):
        if r < len(vals) and len(vals[r]) > 25:
            s_name = normalize_clean_name(vals[r][25].strip()).lower()
            if s_name:
                sheet_raid_leaders[f"SUB_RAID_{r-1}"] = s_name

    return elite_slots, sub_slots, elite_party_leaders, sub_party_leaders, sheet_raid_leaders


def match_members_in_db(cur):
    cur.execute("SELECT id, ign, role, attendance_score, previous_igns FROM public.members WHERE status = 'Active'")
    rows = cur.fetchall()
    member_by_clean_ign = {}
    for r in rows:
        m_id, ign, role, score, prev_igns = r
        info = {
            "id": str(m_id),
            "ign": ign,
            "role": role or "DPS",
            "score": score or 0.0
        }
        member_by_clean_ign[ign.lower().strip()] = info
        for p in (prev_igns or []):
            member_by_clean_ign[p.lower().strip()] = info
    return member_by_clean_ign


def sync_lineup(commit: bool = False):

    logger.info(f"Connecting to Google Sheets (Sheet ID: {SHEET_ID})...")
    client = sheets.get_gspread_client()
    sh = client.open_by_key(SHEET_ID)
    logger.info(f"Targeting Google Spreadsheet: '{sh.title}'")

    lineup_ws = None
    for w in sh.worksheets():
        if w.title.strip().upper() in ("LINEUP", "GL", "GUILD LINEUP"):
            lineup_ws = w
            break
    if not lineup_ws:
        logger.error("LINEUP tab not found!")
        return

    elite_slots, sub_slots, elite_party_leaders, sub_party_leaders, sheet_raid_leaders = parse_lineup_grid(lineup_ws)

    conn = ss.get_pg_connection()
    conn.autocommit = False
    cur = conn.cursor()

    # 1. Fetch DB members
    db_members = match_members_in_db(cur)
    logger.info(f"Loaded {len(set(m['id'] for m in db_members.values()))} active members from public.members.")

    # 2. Fetch Active Roster & Preserve Metadata
    cur.execute("SELECT id, name, generated_meta FROM public.rosters WHERE id = %s", (ACTIVE_ROSTER_ID,))
    roster_row = cur.fetchone()
    if not roster_row:
        logger.error(f"Active roster {ACTIVE_ROSTER_ID} not found!")
        conn.close()
        return

    r_id, r_name, current_meta = roster_row
    logger.info(f"Target Roster: '{r_name}' (UUID: {r_id})")
    current_meta = current_meta or {}

    # Map party leaders with crown detection
    party_leaders_meta = {**current_meta.get("party_leaders", {})}
    for p_num, lead_ign in elite_party_leaders.items():
        m = db_members.get(lead_ign)
        if m:
            party_leaders_meta[f"elite-party-{p_num}"] = m["id"]
    for p_num, lead_ign in sub_party_leaders.items():
        m = db_members.get(lead_ign)
        if m:
            party_leaders_meta[f"sub-party-{p_num}"] = m["id"]

    # Map raid leaders from sheet header
    raid_leaders_meta = {**current_meta.get("raid_leaders", {})}
    if "TOP" in sheet_raid_leaders and sheet_raid_leaders["TOP"] in db_members:
        lead_id = db_members[sheet_raid_leaders["TOP"]]["id"]
        raid_leaders_meta["gl-elite-top"] = lead_id
        raid_leaders_meta["woe-raid-elite-1"] = lead_id
    if "MID" in sheet_raid_leaders and sheet_raid_leaders["MID"] in db_members:
        lead_id = db_members[sheet_raid_leaders["MID"]]["id"]
        raid_leaders_meta["gl-elite-mid"] = lead_id
        raid_leaders_meta["woe-raid-elite-2"] = lead_id
    if "BOT" in sheet_raid_leaders and sheet_raid_leaders["BOT"] in db_members:
        lead_id = db_members[sheet_raid_leaders["BOT"]]["id"]
        raid_leaders_meta["gl-elite-bot"] = lead_id

    party_names_meta = current_meta.get("party_names") or {
        "Elite Team": {
            "1": "TOP 1", "2": "MID 1", "3": "BOT 1",
            "4": "TOP 2", "5": "MID 2", "6": "BOT 2",
            "7": "TOP MVP- PORTAL DEF", "8": "FLEX 3", "9": "BOT MVP - PORTAL DEF",
            "10": "TOP MVP - MVP PRIORITY", "11": "FLEX 4", "12": "BOT MVP - MVP PRIORITY"
        },
        "Sub Team": {
            "1": "TOP 1", "2": "MID 1", "3": "BOT 1",
            "4": "TOP 2", "5": "MID 2", "6": "BOT 2",
            "7": "TOP 3", "8": "MID 3", "9": "BOT 3",
            "10": "TOP 4", "11": "MID 4", "12": "BOT 4",
            "13": "TOP MVP", "14": "MID MVP", "15": "BOT MVP",
            "16": "FLEX TOP", "17": "FLEX MID", "18": "FLEX BOT"
        }
    }
    logger.info(f"Preserving {len(raid_leaders_meta)} raid leaders, {len(party_leaders_meta)} party leaders, and {len(party_names_meta)} party categories.")

    # 3. Build Slot Records
    records_to_insert = []
    unmatched_names = []
    assigned_member_ids = set()

    # Map Elite Slots (12 parties x 5 slots = 60 slots)
    for p_num in range(1, 13):
        members = elite_slots.get(p_num, [])
        for slot_idx in range(1, 6):
            ign = members[slot_idx - 1] if slot_idx <= len(members) else ""
            clean_ign = ign.lower().strip()
            m = db_members.get(clean_ign) if clean_ign else None
            if ign and not m:
                unmatched_names.append(("Elite Team", p_num, slot_idx, ign))
            if m:
                assigned_member_ids.add(m["id"])
            records_to_insert.append({
                "roster_id": r_id,
                "raid_name": "Elite Team",
                "party_number": p_num,
                "slot_number": slot_idx,
                "required_role": m["role"] if m else "DPS",
                "member_id": m["id"] if m else None,
                "assigned_role": m["role"] if m else None,
                "locked": False,
                "score": m["score"] if m else None
            })

    # Map Sub Slots (18 parties x 5 slots = 90 slots)
    for p_num in range(1, 19):
        members = sub_slots.get(p_num, [])
        for slot_idx in range(1, 6):
            ign = members[slot_idx - 1] if slot_idx <= len(members) else ""
            clean_ign = ign.lower().strip()
            m = db_members.get(clean_ign) if clean_ign else None
            if ign and not m:
                unmatched_names.append(("Sub Team", p_num, slot_idx, ign))
            if m:
                assigned_member_ids.add(m["id"])
            records_to_insert.append({
                "roster_id": r_id,
                "raid_name": "Sub Team",
                "party_number": p_num,
                "slot_number": slot_idx,
                "required_role": m["role"] if m else "DPS",
                "member_id": m["id"] if m else None,
                "assigned_role": m["role"] if m else None,
                "locked": False,
                "score": m["score"] if m else None
            })

    elite_filled = sum(1 for r in records_to_insert if r["raid_name"] == "Elite Team" and r["member_id"])
    sub_filled = sum(1 for r in records_to_insert if r["raid_name"] == "Sub Team" and r["member_id"])
    open_slots = sum(1 for r in records_to_insert if not r["member_id"])

    logger.info(f"Elite Slots: 60 total, {elite_filled} filled, {60 - elite_filled} open.")
    logger.info(f"Sub Slots: 90 total, {sub_filled} filled, {90 - sub_filled} open.")
    logger.info(f"Total Assigned: {len(assigned_member_ids)} distinct members across {len(records_to_insert)} slots.")
    logger.info(f"Total Open Slots: {open_slots}")

    if unmatched_names:
        logger.warning(f"Unmatched/departed names on sheet (vacated to open slots): {unmatched_names}")

    # Compute Unassigned Reserves
    all_member_ids = set(m["id"] for m in db_members.values())
    unassigned_ids = all_member_ids - assigned_member_ids
    cur.execute("SELECT ign FROM public.members WHERE id::text = ANY(%s) ORDER BY ign", (list(unassigned_ids),))
    reserves = [r[0] for r in cur.fetchall()]
    logger.info(f"Available Reserves ({len(reserves)}): {', '.join(reserves)}")

    if not commit:
        logger.info("DRY-RUN completed. Run with --commit to persist changes to Supabase.")
        conn.close()
        return

    # Commit to Supabase
    try:
        logger.info("Executing atomic database update...")
        cur.execute("DELETE FROM public.roster_slots WHERE roster_id = %s", (r_id,))
        logger.info("Cleared previous roster slots.")

        insert_sql = """
            INSERT INTO public.roster_slots 
            (roster_id, raid_name, party_number, slot_number, required_role, member_id, assigned_role, locked, score)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        for rec in records_to_insert:
            cur.execute(insert_sql, (
                rec["roster_id"],
                rec["raid_name"],
                rec["party_number"],
                rec["slot_number"],
                rec["required_role"],
                rec["member_id"],
                rec["assigned_role"],
                rec["locked"],
                rec["score"]
            ))

        # Update metadata timestamp with extracted leaders and names
        updated_meta = {
            **current_meta,
            "party_leaders": party_leaders_meta,
            "raid_leaders": raid_leaders_meta,
            "party_names": party_names_meta,
            "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "synced_from_sheet": datetime.datetime.now(datetime.timezone.utc).isoformat()
        }
        cur.execute("UPDATE public.rosters SET generated_meta = %s WHERE id = %s", (ss.Json(updated_meta), r_id))

        conn.commit()
        logger.info(f"✅ Successfully synced {len(records_to_insert)} slots to roster {r_id} (Commit completed).")
    except Exception as e:
        conn.rollback()
        logger.error(f"Error during commit: {e}", exc_info=True)
        raise
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="Sync Google Sheet LINEUP to Supabase")
    parser.add_argument("--commit", action="store_true", help="Persist changes to database")
    args = parser.parse_args()
    sync_lineup(commit=args.commit)


if __name__ == "__main__":
    main()

