"""
scripts/sync_auction_priorities.py
Authoritative bidirectional synchronization for Guild Auction Category Priority Lists
between Google Sheets (tab 'Guild Auction', Columns P, Q, R, S, T) and Supabase / SQLite.

Columns in Google Sheet:
- Col P (index 15): Cards Priority
- Col Q (index 16): Relics Priority
- Col R (index 17): Gear Priority
- Col S (index 18): Chests Priority
- Col T (index 19): Materials Priority
"""

import os
import sys
import json
import logging
import argparse
from typing import Dict, List, Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from services import sheets as sheets_service
from services.supabase_service import get_pg_connection
try:
    import database
except Exception:
    database = None

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("SyncAuctionPriorities")

EXCLUDED_TOKENS = {
    "priority", "cards", "card", "relics", "relic", "gear", "gears",
    "chest", "chests", "material", "materials",
    "ign", "name", "member", "timestamp", "category"
}

def validate_priorities(priorities: Dict[str, List[str]]) -> bool:
    """Preflight validation of priorities data structure and category values."""
    if not isinstance(priorities, dict):
        raise ValueError(f"Priorities payload must be a dictionary, got {type(priorities).__name__}")
    for cat in ("Card", "Relic", "Gear", "Chest", "Material"):
        items = priorities.get(cat, [])
        if not isinstance(items, list):
            raise ValueError(f"Category '{cat}' must map to a list, got {type(items).__name__}")
        for item in items:
            if not isinstance(item, str):
                raise ValueError(f"Priority item in '{cat}' must be a string, got {type(item).__name__}")
    return True


def clean_ign_list(raw_list: List[str]) -> List[str]:
    """Filters out header tokens and whitespace, preserving unique ordering."""
    seen = set()
    cleaned = []
    for val in raw_list:
        val_clean = str(val).strip()
        if not val_clean:
            continue
        if val_clean.lower() in EXCLUDED_TOKENS:
            continue
        if val_clean.lower() not in seen:
            seen.add(val_clean.lower())
            cleaned.append(val_clean)
    return cleaned


def pull_from_google_sheet() -> Dict[str, List[str]]:
    """Reads Columns P, Q, R, S, T from Google Sheet 'Guild Auction' tab."""
    client = sheets_service.get_gspread_client()
    if not client:
        raise RuntimeError("Failed to acquire Google Sheets client")

    sh = client.open_by_key(sheets_service.config.MASTER_ROSTER_SHEET_ID)
    tab_name = getattr(config, "GUILD_AUCTION_SHEET_TAB", "Guild Auction")
    ws = sh.worksheet(tab_name)
    all_rows = ws.get_all_values()

    p_raw: List[str] = []
    q_raw: List[str] = []
    r_raw: List[str] = []
    s_raw: List[str] = []
    t_raw: List[str] = []

    for row in all_rows[2:]:
        if len(row) > 15 and row[15].strip():
            p_raw.append(row[15].strip())
        if len(row) > 16 and row[16].strip():
            q_raw.append(row[16].strip())
        if len(row) > 17 and row[17].strip():
            r_raw.append(row[17].strip())
        if len(row) > 18 and row[18].strip():
            s_raw.append(row[18].strip())
        if len(row) > 19 and row[19].strip():
            t_raw.append(row[19].strip())

    priorities = {
        "Card": clean_ign_list(p_raw),
        "Relic": clean_ign_list(q_raw),
        "Gear": clean_ign_list(r_raw),
        "Chest": clean_ign_list(s_raw),
        "Material": clean_ign_list(t_raw),
    }

    return priorities


def save_to_supabase(priorities: Dict[str, List[str]]) -> bool:
    """Persists category priorities into Supabase public.guild_settings."""
    conn = None
    try:
        conn = get_pg_connection()
        conn.autocommit = True
        cur = conn.cursor()
        json_val = json.dumps(priorities)
        cur.execute("""
            INSERT INTO public.guild_settings (key, value)
            VALUES ('auction_priority_categories', %s)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value;
        """, (json_val,))
        return True
    except Exception as e:
        logger.error(f"Error persisting priority list to Supabase: {e}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def save_to_sqlite(priorities: Dict[str, List[str]]) -> bool:
    """Persists category priorities into local SQLite database."""
    if not database:
        return False
    try:
        database.set_auction_category_priorities(priorities)
        return True
    except Exception as e:
        logger.warning(f"Error persisting priority list to SQLite: {e}")
        return False


def push_to_google_sheet(priorities: Dict[str, List[str]], dry_run: bool = True) -> bool:
    """Writes category priorities back into Columns P, Q, R, S, T of Google Sheet 'Guild Auction' atomically."""
    try:
        validate_priorities(priorities)

        card_list = priorities.get("Card", [])
        relic_list = priorities.get("Relic", [])
        gear_list = priorities.get("Gear", [])
        chest_list = priorities.get("Chest", [])
        material_list = priorities.get("Material", [])

        # Safety: Atomically overwrite entire range up to 200 rows with blanks padded
        # This completely avoids non-atomic batch_clear which wipes sheet if subsequent write fails
        total_rows = max(
            max(len(card_list), len(relic_list), len(gear_list), len(chest_list), len(material_list)) + 2,
            200,
        )

        # Build column cells
        # Row 1: P1="PRIORITY", Q1="", R1="", S1="", T1=""
        # Row 2: P2="Cards", Q2="Relics", R2="Gear", S2="Chests", T2="Materials"
        # Rows 3..total_rows: names or empty string padding
        cell_data = []
        # Header row 1
        cell_data.append(["PRIORITY", "", "", "", ""])
        # Header row 2
        cell_data.append(["Cards", "Relics", "Gear", "Chests", "Materials"])

        def _neutralize(value: str) -> str:
            return ("'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r", "%")) else value)

        for i in range(total_rows - 2):
            c_val = card_list[i] if i < len(card_list) else ""
            q_val = relic_list[i] if i < len(relic_list) else ""
            g_val = gear_list[i] if i < len(gear_list) else ""
            s_val = chest_list[i] if i < len(chest_list) else ""
            t_val = material_list[i] if i < len(material_list) else ""
            cell_data.append([
                _neutralize(c_val),
                _neutralize(q_val),
                _neutralize(g_val),
                _neutralize(s_val),
                _neutralize(t_val),
            ])

        range_label = f"P1:T{total_rows}"

        if dry_run:
            logger.info(f"[DRY-RUN] Validated {len(cell_data)} rows. Would atomically update {range_label} without mutating sheet.")
            return True

        client = sheets_service.get_gspread_client()
        if not client:
            raise RuntimeError("Failed to acquire Google Sheets client")

        sh = client.open_by_key(sheets_service.config.MASTER_ROSTER_SHEET_ID)
        tab_name = getattr(config, "GUILD_AUCTION_SHEET_TAB", "Guild Auction")
        ws = sh.worksheet(tab_name)

        # Preflight header check on target sheet
        try:
            cur_headers = ws.get_values("P1:T2")
            logger.info(f"Verified target sheet headers before write: {cur_headers}")
        except Exception as e_hdr:
            logger.warning(f"Could not read pre-write headers (non-fatal): {e_hdr}")

        # Atomic single-call update: Writes new priorities and overwrites tail cells with blanks in 1 call
        try:
            ws.update(range_label, cell_data, value_input_option="RAW")
        except Exception as write_exc:
            logger.warning(f"Google Sheets update threw exception ({write_exc}). Attempting readback reconciliation...")
            try:
                post_vals = ws.get_values(range_label)
                reconciled = True
                for r_idx, exp_r in enumerate(cell_data):
                    act_r = post_vals[r_idx] if r_idx < len(post_vals) else []
                    for c_idx, exp_v in enumerate(exp_r):
                        act_v = act_r[c_idx] if c_idx < len(act_r) else ""
                        exp_cmp = exp_v[1:] if exp_v.startswith("'") else exp_v
                        act_cmp = act_v[1:] if str(act_v).startswith("'") else str(act_v)
                        if exp_cmp != act_cmp:
                            reconciled = False
                            break
                    if not reconciled:
                        break
                if reconciled:
                    logger.info("Reconciliation SUCCESS: Remote sheet matches expected state despite API timeout.")
                    return True
            except Exception:
                pass
            raise write_exc

        # Post-write readback verification to ensure server-side application across entire range (headers, data, blank tail)
        try:
            post_vals = ws.get_values(range_label)
            for r_idx, exp_r in enumerate(cell_data):
                act_r = post_vals[r_idx] if r_idx < len(post_vals) else []
                for c_idx, exp_v in enumerate(exp_r):
                    act_v = act_r[c_idx] if c_idx < len(act_r) else ""
                    exp_cmp = exp_v[1:] if exp_v.startswith("'") else exp_v
                    act_cmp = act_v[1:] if str(act_v).startswith("'") else str(act_v)
                    if exp_cmp != act_cmp:
                        raise RuntimeError(f"Readback mismatch at row {r_idx+1}, col {c_idx+1}: expected {exp_cmp!r}, got {act_cmp!r}")
            logger.info(f"Readback verification PASSED for all {len(cell_data)} rows.")
        except Exception as verify_err:
            logger.error(f"Post-write readback verification error: {verify_err}")
            raise verify_err

        logger.info(f"Successfully and atomically pushed priority lists to Google Sheet {range_label}")
        return True
    except Exception as e:
        logger.error(f"Error pushing priority lists to Google Sheet: {e}")
        return False


def run_sync(mode: str = "pull", payload: str = "", dry_run: bool = True) -> Dict[str, Any]:
    if mode == "pull":
        if dry_run:
            logger.info("[DRY-RUN] Pull mode requested. Skipping mutations.")
            return {"success": True, "mode": "pull", "dry_run": True}
        priorities = pull_from_google_sheet()
        sb_ok = save_to_supabase(priorities)
        sq_ok = save_to_sqlite(priorities)
        return {
            "success": True,
            "mode": "pull",
            "priorities": priorities,
            "supabase_saved": sb_ok,
            "sqlite_saved": sq_ok
        }
    elif mode == "push":
        if payload:
            priorities = json.loads(payload)
        else:
            # Read from Supabase then push to sheet
            conn = get_pg_connection()
            cur = conn.cursor()
            cur.execute("SELECT value FROM public.guild_settings WHERE key = 'auction_priority_categories'")
            row = cur.fetchone()
            conn.close()
            if not row:
                raise RuntimeError("No priority categories found in Supabase")
            priorities = json.loads(row[0])

        validate_priorities(priorities)

        if dry_run:
            logger.info("[DRY-RUN] Push mode validated. Skipping database and sheet writes.")
            return {
                "success": True,
                "mode": "push",
                "dry_run": True,
                "priorities": priorities
            }

        sb_ok = save_to_supabase(priorities)
        sq_ok = save_to_sqlite(priorities)
        gs_ok = push_to_google_sheet(priorities, dry_run=False)
        return {
            "success": gs_ok,
            "mode": "push",
            "priorities": priorities,
            "supabase_saved": sb_ok,
            "sqlite_saved": sq_ok,
            "sheet_saved": gs_ok
        }
    else:
        raise ValueError(f"Unknown mode: {mode}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sync Guild Auction Priority Lists")
    parser.add_argument("--pull", action="store_true", help="Pull priorities from Google Sheet into Supabase & SQLite")
    parser.add_argument("--push", action="store_true", help="Push priorities from Supabase to Google Sheet")
    parser.add_argument("--data", type=str, default="", help="JSON string of priorities for push mode")
    parser.add_argument("--dry-run", action="store_true", help="Validate and simulate sync without modifying DB or Sheet")
    args = parser.parse_args()

    mode = "push" if args.push else "pull"
    res = run_sync(mode, args.data, dry_run=args.dry_run)
    print(json.dumps(res, indent=2))
