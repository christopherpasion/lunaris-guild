"""
scripts/record_sheet_loa.py
CLI bridge invoked by Next.js /api/member/absence to execute
dual-write of Leave of Absence (LOA) directly into Google Sheets
and local SQLite attendance_loas table.
"""

import sys
import os
import argparse
import json
import logging

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from services.gl_absent_sync import record_loa_to_attendance_sheet
try:
    import database
except Exception:
    database = None

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("RecordSheetLOA")

def main():
    parser = argparse.ArgumentParser(description="Record LOA into Google Sheet and SQLite")
    parser.add_argument("--ign", required=True, help="In-Game Name")
    parser.add_argument("--date", required=True, help="Target date YYYY-MM-DD")
    parser.add_argument("--status", required=True, help="Status: EXCUSED, UNDECIDED, LATE, INCOMPLETE, CANCEL")
    parser.add_argument("--notes", default="Filed via Web Member Portal", help="Reason or notes")
    parser.add_argument("--event", default="Guild League", help="Target event name")
    parser.add_argument("--user-id", default="web_portal", help="Discord User ID if available")
    parser.add_argument("--guild-id", default=None, help="Guild ID / Tenant scope")
    parser.add_argument("--member-id", default=None, help="Authoritative Member UUID if available")

    args = parser.parse_args()
    ign = args.ign.strip()
    target_date = args.date.strip()
    raw_status = args.status.strip().upper()
    notes = args.notes.strip()
    event = args.event.strip()
    user_id = args.user_id.strip()

    # Scope user ID to tenant guild and member UUID/IGN to prevent cross-guild collision or rename detachment
    target_guild = str(args.guild_id or getattr(config, "GUILD_ID", "default"))
    if args.member_id and args.member_id.strip():
        effective_user_id = f"web:{target_guild}:{args.member_id.strip()}"
    elif user_id == "web_portal":
        effective_user_id = f"web:{target_guild}:{ign.lower()}"
    else:
        effective_user_id = user_id

    status_map = {
        "EXCUSED": "EXCUSED",
        "ABSENT": "EXCUSED",
        "UNDECIDED": "UNDECIDED",
        "50/50": "UNDECIDED",
        "LATE": "LATE",
        "HABOL": "LATE",
        "INCOMPLETE": "INCOMPLETE",
        "CANCEL": "CANCEL",
        "PRESENT": "CANCEL"
    }
    normalized_status = status_map.get(raw_status, "EXCUSED")

    # 1. Update SQLite attendance_loas if database is available
    if database:
        try:
            if normalized_status == "CANCEL":
                database.cancel_user_loas(effective_user_id, target_date)
                logger.info(f"Cancelled LOA in SQLite for {ign} (effective user_id: {effective_user_id}) on {target_date}")
            else:
                msg_key = f"web_{effective_user_id}_{ign}_{target_date}"
                database.record_loa(
                    message_id=msg_key,
                    user_id=effective_user_id,
                    ign=ign,
                    status=normalized_status,
                    affected_events=[event],
                    target_date_utc7=target_date,
                    raw_text=f"Status: {normalized_status} | Reason: {notes}",
                    notes=notes
                )
                logger.info(f"Recorded LOA in SQLite for {ign} on {target_date}")
        except Exception as e:
            logger.warning(f"Failed SQLite record_loa: {e}")

    # 2. Update Google Sheet Attendance tab
    sheet_result = {"success": False}
    try:
        sheet_result = record_loa_to_attendance_sheet(
            ign=ign,
            target_date_utc7=target_date,
            status=normalized_status,
            events=[event],
            notes=notes
        )
        logger.info(f"Sheet update result: {sheet_result}")
    except Exception as e:
        logger.error(f"Failed sheet record_loa: {e}")
        sheet_result = {"success": False, "error": str(e)}

    is_success = bool(sheet_result and sheet_result.get("success", False))

    print(json.dumps({
        "success": is_success,
        "ign": ign,
        "date": target_date,
        "status": normalized_status,
        "sheet_result": sheet_result
    }))

    if not is_success:
        sys.exit(1)

if __name__ == "__main__":
    main()
