import os
import sys
import datetime

# Ensure project root in sys.path
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import database
from services import sheets

def run_sync(dry_run: bool = True):
    print("=" * 60)
    print("🚀 STARTING BI-DIRECTIONAL MEMBER DISCORD ID MAPPING SYNC")
    if dry_run:
        print("🛡️ [DRY-RUN] Simulation mode active. No changes will be committed.")
    print("=" * 60)

    client = sheets.get_gspread_client()
    if not client:
        print("❌ Could not connect to Google Sheets API!")
        return

    att_sheet_id = getattr(sheets.config, "GOOGLE_SHEET_ID", "1uArTLErOlWqydv_so6VEw-jjMBPSwmIJ-NOLPsv-Ff4")
    mr_sheet_id = getattr(sheets.config, "MASTER_ROSTER_SHEET_ID", "1Qdorrdue5l7iL6UN2KElxpJVxv0Kyo2UPupe9HQVv8o")

    # 1. Fetch Mapping tab from Attendance Spreadsheet
    print(f"📖 Opening Attendance Sheet: {att_sheet_id}...")
    sh_att = client.open_by_key(att_sheet_id)
    ws_map = sh_att.worksheet("Mapping")
    mapping_rows = ws_map.get_all_values()
    print(f"📊 Total rows in Attendance 'Mapping' tab: {len(mapping_rows)}")

    sheet_mapped_user_ids = set()
    sheet_mapped_igns = set()
    db_upsert_count = 0

    now_str = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    # Mapping headers: ['Discord ID', 'Server Discord Name', 'IGN of the Game', 'Class / Role', 'Status', ...]
    for idx, row in enumerate(mapping_rows[1:], start=2):
        if len(row) < 3:
            continue
        raw_uid = str(row[0]).strip()
        dname = str(row[1]).strip() if len(row) > 1 else ""
        ign = str(row[2]).strip() if len(row) > 2 else ""
        c_role = str(row[3]).strip() if len(row) > 3 else "Adventurer"

        if raw_uid and raw_uid.isdigit() and int(raw_uid) > 0 and ign and ign.lower() not in ("unmapped", "pending", "n/a", ""):
            uid = int(raw_uid)
            sheet_mapped_user_ids.add(uid)
            sheet_mapped_igns.add(ign.lower())

            # Upsert into local database
            try:
                if dry_run:
                    db_upsert_count += 1
                else:
                    database.register_member_ign(user_id=uid, ign=ign, username=dname)
                    if c_role and c_role.lower() not in ("n/a", "none", ""):
                        database.execute_query("UPDATE applications SET current_class = ? WHERE user_id = ?", (c_role, uid), commit=True)
                        database.execute_query("UPDATE member_profiles SET game_class = ? WHERE user_id = ?", (c_role, uid), commit=True)
                    db_upsert_count += 1
            except Exception as e:
                print(f"⚠️ Error upserting user {uid} ({ign}): {e}")

    if dry_run:
        print(f"✅ [DRY-RUN] Would upsert/sync {db_upsert_count} members from Google Sheets ➔ SQLite database.")
    else:
        print(f"✅ Upserted/Synced {db_upsert_count} members from Google Sheets ➔ SQLite database.")

    # 2. Check Database for verified members missing from Sheet Mapping tab
    db_members = database.execute_query(
        "SELECT user_id, username, ign, current_class FROM applications WHERE user_id > 0 AND status = 'approved'",
        fetch_all=True
    ) or []

    rows_to_append_to_sheet = []
    for m in db_members:
        uid = m.get("user_id")
        ign = (m.get("ign") or "").strip()
        uname = (m.get("username") or "").strip()
        c_cls = (m.get("current_class") or "Adventurer").strip()

        if uid and uid not in sheet_mapped_user_ids and ign and ign.lower() not in sheet_mapped_igns:
            # Found a member in DB with known Discord ID who isn't in Sheet!
            rows_to_append_to_sheet.append([
                str(uid),
                uname or ign,
                ign,
                c_cls,
                "Mapped",
                now_str,
                "",
                "Auto-synced from DB",
                ""
            ])
            sheet_mapped_user_ids.add(uid)
            sheet_mapped_igns.add(ign.lower())

    if rows_to_append_to_sheet:
        print(f"📝 Appending {len(rows_to_append_to_sheet)} missing mapped members from DB ➔ Google Sheets 'Mapping' tab:")
        for r in rows_to_append_to_sheet:
            print(f"   • {r[2]} (ID: {r[0]}, Class: {r[3]})")
        if dry_run:
            print(f"🛡️ [DRY-RUN] Simulation only: skipping append of {len(rows_to_append_to_sheet)} rows to Google Sheets.")
        else:
            try:
                sanitized_rows = [
                    [("'" + str(c) if str(c).startswith(("=", "+", "-", "@", "\t", "\r", "%")) else str(c)) for c in r]
                    for r in rows_to_append_to_sheet
                ]
                ws_map.append_rows(sanitized_rows, value_input_option="RAW")
                print("✅ Successfully appended members to Google Sheets 'Mapping' tab!")
            except Exception as ex:
                print(f"❌ Failed to append rows to Google Sheets: {ex}")
    else:
        print("ℹ️ All database members already present in Google Sheets.")

    # 3. Check Master Roster DB tab for characters still lacking Discord ID
    print(f"\n📖 Inspecting Master Roster: {mr_sheet_id}...")
    try:
        sh_mr = client.open_by_key(mr_sheet_id)
        ws_mr_db = sh_mr.worksheet("DB")
        mr_rows = ws_mr_db.get_all_values()
        unmapped_characters = []
        for idx, row in enumerate(mr_rows[1:], start=2):
            ign = str(row[0]).strip() if len(row) > 0 else ""
            cls_name = str(row[1]).strip() if len(row) > 1 else ""
            if not ign:
                continue
            if ign.lower() not in sheet_mapped_igns:
                unmapped_characters.append((ign, cls_name, idx))

        print(f"📊 Remaining unmapped roster characters: {len(unmapped_characters)}")
        for u_ign, u_cls, r_idx in unmapped_characters:
            print(f"   ⚠️ Row {r_idx}: IGN '{u_ign}' ({u_cls}) - Pending Discord join")
    except Exception as ex:
        print(f"Error checking Master Roster DB: {ex}")

    print("\n" + "=" * 60)
    print("🎉 MAPPING SYNC COMPLETED SUCCESSFULLY")
    print("=" * 60)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Bi-directional member Discord ID mapping sync")
    parser.add_argument("--apply", action="store_true", help="Apply sync to SQLite and Google Sheets (default is dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate sync without modifying database or sheet")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.apply
    if dry_run:
        print("🛡️ Executing in DRY-RUN mode. Zero database or sheet mutations. Pass --apply to persist changes.")
    run_sync(dry_run=dry_run)


if __name__ == "__main__":
    main()
