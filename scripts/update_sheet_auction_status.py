import os
import sys
import logging

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from services import sheets as sheets_service

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("UpdateSheetAuctionStatus")

def update_status(req_id: str, new_status: str, ign: str = "", item_name: str = "", unit_label: str = "") -> bool:
    try:
        client = sheets_service.get_gspread_client()
        if not client:
            logger.error("Failed to acquire Google Sheets client")
            return False

        sh = client.open_by_key(sheets_service.config.MASTER_ROSTER_SHEET_ID)
        tab_name = getattr(config, "GUILD_AUCTION_SHEET_TAB", "Guild Auction")
        ws = sh.worksheet(tab_name)
        all_rows = ws.get_all_values()

        matching_rows = []

        # 1. First priority: match by request_id in Column G (index 6)
        if req_id and req_id.strip():
            target_req = req_id.strip()
            for r_i, row in enumerate(all_rows[1:], start=2):
                if len(row) > 6 and row[6].strip() == target_req:
                    matching_rows.append(r_i)

        # 2. Second priority fallback: match by exact (ign, item) with status 'Pending'
        # Handles multi-unit requests by scoping to unit_label if supplied, avoiding unintended bulk updates
        if not matching_rows and ign and item_name:
            target_ign = ign.strip().lower()
            target_item = item_name.strip().lower()
            target_unit = unit_label.strip().lower() if unit_label else None
            for r_i, row in enumerate(all_rows[1:], start=2):
                if len(row) >= 6:
                    row_ign = row[1].strip().lower()
                    row_item = row[3].strip().lower()
                    row_status = row[5].strip().lower()
                    row_unit = row[4].strip().lower() if len(row) > 4 else ""
                    if row_ign == target_ign and row_item == target_item and row_status == "pending":
                        if target_unit and row_unit != target_unit:
                            continue
                        matching_rows.append(r_i)

        if matching_rows:
            # Column F is index 6 in 1-indexed gspread
            for r_i in matching_rows:
                ws.update_cell(r_i, 6, new_status)
            logger.info(f"Successfully updated {len(matching_rows)} Google Sheet row(s) status to '{new_status}' for {req_id or ign}.")
            return True
        else:
            logger.warning(f"Row for request_id '{req_id}' ({ign} - {item_name}) not found in sheet.")
            return False
    except Exception as e:
        logger.error(f"Error updating sheet status: {e}")
        return False

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python update_sheet_auction_status.py <requestId> <status> [ign] [itemName]")
        sys.exit(1)
    r_id = sys.argv[1]
    st = sys.argv[2]
    user_ign = sys.argv[3] if len(sys.argv) > 3 else ""
    item = sys.argv[4] if len(sys.argv) > 4 else ""
    unit = sys.argv[5] if len(sys.argv) > 5 else ""
    success = update_status(r_id, st, user_ign, item, unit)
    sys.exit(0 if success else 1)
