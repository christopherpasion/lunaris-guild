"""
scripts/reconcile_attendance_notes.py
======================================
1. Purges fabricated 'Migrated from Sheet Col%' placeholder notes from public.attendance.
2. Purges fabricated 'Migrated from Google Sheet DB tab%' notes from public.members.
3. Fetches genuine cell notes from Google Sheet 'Attendance' tab metadata.
4. Updates public.attendance.note with the 58 authentic LOA / reason notes.
"""

import sys
import re
import logging
from datetime import datetime

sys.path.insert(0, ".")

import config
from services.sheets import get_gspread_client
from services.supabase_service import get_pg_connection

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("ReconcileAttendanceNotes")


def clean_name(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"[👑⭐\[\]\(\)\{\}]", "", s)
    return s.strip().lower()


def run_reconciliation(dry_run: bool = True):
    logger.info("🛡️ Starting Attendance Notes Reconciliation...")

    conn = None
    cur = None

    try:
        conn = get_pg_connection()
        conn.autocommit = True
        cur = conn.cursor()
        # 1. Cleanse fake member notes in public.members
        if dry_run:
            logger.info("🛡️ [DRY-RUN] Simulation mode active. Skipping database updates.")
            cleansed_members = 0
            cleansed_att = 0
        else:
            cur.execute("""
                UPDATE public.members
                SET notes = NULL
                WHERE notes LIKE 'Migrated from Google Sheet DB tab%';
            """)
            cleansed_members = cur.rowcount
            logger.info(f"Cleansed {cleansed_members} fabricated member notes in public.members.")

            # 2. Cleanse fake attendance notes in public.attendance
            cur.execute("""
                UPDATE public.attendance
                SET note = NULL
                WHERE note LIKE 'Migrated from Sheet Col%';
            """)
            cleansed_att = cur.rowcount
            logger.info(f"Cleansed {cleansed_att} fabricated attendance notes in public.attendance.")

        # 3. Cache events by name and member by clean IGN
        cur.execute("SELECT id, name FROM public.events;")
        events_by_name = {r[1]: str(r[0]) for r in cur.fetchall()}
        logger.info(f"Cached {len(events_by_name)} events from Supabase.")

        cur.execute("SELECT id, ign FROM public.members;")
        members_by_ign = {clean_name(r[1]): str(r[0]) for r in cur.fetchall()}
        logger.info(f"Cached {len(members_by_ign)} members from Supabase.")

        # 4. Fetch Google Sheet cell notes from Attendance tab
        logger.info("Fetching Google Sheet Attendance grid metadata...")
        gc = get_gspread_client()
        ss = gc.open_by_key(config.MASTER_ROSTER_SHEET_ID)
        meta = ss.fetch_sheet_metadata({"includeGridData": True, "ranges": ["Attendance!A1:BR155"]})

        sheets = meta.get("sheets", [])
        if not sheets:
            logger.error("No sheets found in metadata.")
            return

        grid = sheets[0]["data"][0]
        rows = grid.get("rowData", [])
        if not rows:
            logger.error("No rowData found in Attendance tab.")
            return

        header_row = [c.get("formattedValue", "") for c in rows[0].get("values", [])]

        restored_count = 0
        skipped_count = 0

        for r_idx in range(1, len(rows)):
            r_vals = rows[r_idx].get("values", [])
            if not r_vals:
                continue
            raw_ign = r_vals[0].get("formattedValue", "") if len(r_vals) > 0 else ""
            m_id = members_by_ign.get(clean_name(raw_ign))
            if not m_id:
                continue

            for c_idx in range(10, len(r_vals)):
                v = r_vals[c_idx]
                if "note" in v and v["note"].strip():
                    note_text = v["note"].strip()
                    header = header_row[c_idx] if c_idx < len(header_row) else ""

                    date_m = re.search(r"(\d{4}-\d{2}-\d{2})", header)
                    d_str = date_m.group(1) if date_m else ""
                    clean_title = re.sub(r"^\d{4}-\d{2}-\d{2}\s+[A-Za-z]+\s*-\s*", "", header).strip()
                    ev_name = f"{clean_title} ({d_str})"
                    e_id = events_by_name.get(ev_name)

                    if e_id:
                        if not dry_run:
                            cur.execute("""
                                UPDATE public.attendance
                                SET note = %s, updated_at = now()
                                WHERE event_id = %s AND member_id = %s;
                            """, (note_text, e_id, m_id))
                        restored_count += 1
                    else:
                        skipped_count += 1
                        logger.warning(f"Could not map event '{ev_name}' for note: {note_text[:40]}")

        logger.info("==========================================")
        logger.info("Reconciliation Summary:")
        logger.info(f"  - Members Cleansed: {cleansed_members}")
        logger.info(f"  - Fake Attendance Notes Cleansed: {cleansed_att}")
        logger.info(f"  - Genuine Cell Notes Restored: {restored_count}")
        logger.info(f"  - Unmatched Notes: {skipped_count}")
        logger.info("==========================================")
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception as exc:
                logger.debug(f"Error closing cursor: {exc}")
        if conn is not None:
            try:
                conn.close()
            except Exception as exc:
                logger.debug(f"Error releasing/closing connection: {exc}")


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Reconcile attendance notes between Google Sheets and Supabase")
    parser.add_argument("--apply", action="store_true", help="Apply updates to Supabase PostgreSQL (default is dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate reconciliation without modifying database")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.apply
    if dry_run:
        logger.info("🛡️ Executing in DRY-RUN mode. Zero database mutations. Pass --apply to persist changes.")
    run_reconciliation(dry_run=dry_run)


if __name__ == "__main__":
    main()
