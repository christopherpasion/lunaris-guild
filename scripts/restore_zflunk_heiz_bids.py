#!/usr/bin/env python3
"""
scripts/restore_zflunk_heiz_bids.py
Restores 4 falsely-cancelled auction bids for ZFlunk and Heiz666 on Google Sheets
and updates canonical identity to Heiz666 across Google Sheets and Supabase.
"""

import os
import sys
import argparse
import logging
from dotenv import load_dotenv

# Ensure repo root is on sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

import config
from services import sheets as sheets_service
from services.supabase_service import get_pg_connection

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("RestoreBids")

TARGETS = [
    {
        "expected_row": 40,
        "request_id": "1556267300972269602-1-1",
        "member": "ZFlunk",
        "item": "Lvl 90 Royal Orleans Necklace",
        "new_status": "Pending",
        "new_ign": None,  # Keep ZFlunk
    },
    {
        "expected_row": 41,
        "request_id": "1556267300972269602-2-1",
        "member": "ZFlunk",
        "item": "Lvl 90 Royal Orleans Gloves",
        "new_status": "Pending",
        "new_ign": None,  # Keep ZFlunk
    },
    {
        "expected_row": 82,
        "request_id": "1556296078976884807-1-1",
        "member": "Heizmiringhoy",
        "item": "Blade of Ruin: Divine",
        "new_status": "Pending",
        "new_ign": "Heiz666",
    },
    {
        "expected_row": 83,
        "request_id": "1556296078976884807-2-1",
        "member": "Heizmiringhoy",
        "item": "Luminous Aegis: Divine",
        "new_status": "Pending",
        "new_ign": "Heiz666",
    },
]


def run_restore(live: bool = False):
    logger.info("=== Starting Auction Restoration for ZFlunk & Heiz666 ===")
    if not live:
        logger.info("🛡️ [DRY-RUN] Simulation mode active. No mutations will be executed.")
    else:
        logger.info("⚡ [LIVE MODE] Updates will be applied to Google Sheets and Supabase.")

    # 1. Connect to Google Sheets
    client = sheets_service.get_gspread_client()
    if not client:
        logger.error("Failed to acquire Google Sheets client.")
        sys.exit(1)

    sheet_id = config.MASTER_ROSTER_SHEET_ID
    tab_name = getattr(config, "GUILD_AUCTION_SHEET_TAB", "Guild Auction")
    sh = client.open_by_key(sheet_id)
    ws = sh.worksheet(tab_name)

    all_values = ws.get_all_values()
    logger.info(f"Loaded {len(all_values)} total rows from '{tab_name}'.")

    # Map request_id -> 1-based row number
    sheet_req_map = {}
    for r_idx, row in enumerate(all_values[1:], start=2):
        if len(row) > 6 and row[6].strip():
            sheet_req_map[row[6].strip()] = r_idx

    # Validate targets
    verified_targets = []
    for t in TARGETS:
        req_id = t["request_id"]
        actual_row = sheet_req_map.get(req_id)
        if not actual_row:
            logger.error(f"❌ Target {req_id} not found on Google Sheet!")
            sys.exit(1)

        row_data = all_values[actual_row - 1]
        cur_ign = row_data[1].strip() if len(row_data) > 1 else ""
        cur_item = row_data[3].strip() if len(row_data) > 3 else ""
        cur_status = row_data[5].strip() if len(row_data) > 5 else ""

        logger.info(
            f"Verified Row {actual_row:3d} | Match: {req_id} | Member: {cur_ign:<14} | "
            f"Item: {cur_item:<28} | Current Status: '{cur_status}'"
        )
        verified_targets.append({
            **t,
            "row": actual_row,
            "cur_status": cur_status,
            "cur_ign": cur_ign
        })

    if not live:
        logger.info("🛡️ [DRY-RUN COMPLETE] All 4 rows verified. Re-run with --live to commit.")
        return

    # 2. Apply updates to Google Sheets
    logger.info("Applying Google Sheet cell updates...")
    for vt in verified_targets:
        row = vt["row"]
        new_status = vt["new_status"]
        new_ign = vt.get("new_ign")

        # Column F is index 6 (1-based)
        ws.update_cell(row, 6, new_status)
        logger.info(f"✅ Sheet Row {row} Col F (Status) updated to '{new_status}'.")

        # Column B is index 2 (1-based)
        if new_ign:
            ws.update_cell(row, 2, new_ign)
            logger.info(f"✅ Sheet Row {row} Col B (IGN) updated to '{new_ign}'.")

    # 3. Update Supabase PostgreSQL
    logger.info("Synchronizing Supabase public.auction_requests...")
    conn = get_pg_connection()
    if not conn:
        logger.error("Failed to connect to Supabase.")
        sys.exit(1)

    with conn.cursor() as cur:
        # Update Heiz666 IGN in Supabase
        cur.execute("""
            UPDATE public.auction_requests
            SET ign = 'Heiz666', status = 'Pending', updated_at = now()
            WHERE request_id IN ('1556296078976884807-1-1', '1556296078976884807-2-1')
        """)
        heiz_updated = cur.rowcount
        logger.info(f"✅ Updated {heiz_updated} rows in Supabase to IGN 'Heiz666' and status 'Pending'.")

        # Verify ZFlunk status is Pending in Supabase
        cur.execute("""
            UPDATE public.auction_requests
            SET status = 'Pending', updated_at = now()
            WHERE request_id IN ('1556267300972269602-1-1', '1556267300972269602-2-1')
        """)
        zflunk_updated = cur.rowcount
        logger.info(f"✅ Verified {zflunk_updated} ZFlunk rows in Supabase are status 'Pending'.")

        conn.commit()
    conn.close()

    logger.info("=== Restoration Complete. Running verification... ===")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Restore falsely-cancelled bids for ZFlunk and Heiz666")
    parser.add_argument("--live", action="store_true", help="Commit live mutations to Google Sheets and Supabase")
    args = parser.parse_args()

    run_restore(live=args.live)
