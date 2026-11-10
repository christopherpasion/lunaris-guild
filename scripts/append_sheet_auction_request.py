import os
import sys
import json
import logging
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from services import sheets as sheets_service

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("AppendSheetAuctionRequest")


def sanitize_formula_prefix(val: Any) -> Any:
    """Sanitize cells starting with formula trigger tokens to prevent formula injection."""
    if isinstance(val, str) and val.startswith(("=", "+", "-", "@", "\t", "\r", "%")):
        return "'" + val
    return val


def append_units(units: list) -> bool:
    try:
        client = sheets_service.get_gspread_client()
        if not client:
            logger.error("Failed to acquire Google Sheets client")
            return False

        sh = client.open_by_key(sheets_service.config.MASTER_ROSTER_SHEET_ID)
        tab_name = getattr(config, "GUILD_AUCTION_SHEET_TAB", "Guild Auction")
        ws = sh.worksheet(tab_name)

        rows = []
        for u in units:
            row_data = [
                sanitize_formula_prefix(u.get("created_at", "")),
                sanitize_formula_prefix(u.get("ign", "")),
                sanitize_formula_prefix(u.get("category", "")),
                sanitize_formula_prefix(u.get("item", "")),
                sanitize_formula_prefix(u.get("unit_label", "1/1")),
                sanitize_formula_prefix(u.get("status", "Pending")),
                sanitize_formula_prefix(u.get("request_id", "")),
                sanitize_formula_prefix(u.get("message_link", ""))
            ]
            rows.append(row_data)

        if rows:
            ws.append_rows(rows, value_input_option="RAW")
            logger.info(f"Successfully appended {len(rows)} auction units to Google Sheet tab '{tab_name}'.")
        return True
    except Exception as e:
        logger.error(f"Error appending auction units to sheet: {e}")
        return False

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python append_sheet_auction_request.py '<json_units_array>'")
        sys.exit(1)
    try:
        data = json.loads(sys.argv[1])
        if isinstance(data, dict):
            data = [data]
        ok = append_units(data)
        sys.exit(0 if ok else 1)
    except Exception as exc:
        logger.error(f"Failed to parse JSON input: {exc}")
        sys.exit(1)
