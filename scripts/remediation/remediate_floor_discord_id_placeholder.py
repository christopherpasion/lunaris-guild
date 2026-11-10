"""
Guarded remediation script for Floor's member record in public.members.

Purpose:
Snapshots Floor's identity fields and clears ONLY the proven test placeholder
Discord ID ('888899991111222233') and test-created Discord name ('Leaf').

Strict Safety Invariants:
1. Exact member UUID: 1833915b-3cbb-4d31-867b-5d87151c9a90
2. Exact guild UUID:  0ffee6ae-2ae3-49bf-a826-bd6844e04cf0
3. Exact IGN:         Floor
4. Current discord_id: 888899991111222233
5. Rowcount MUST equal exactly 1.
6. Does NOT assign applicant's Discord ID (linking belongs to recruiter approval).
7. Does NOT alter Floor's UUID, IGN, class, stats, scores, roster slot (39 / Row 40), or status.
8. If ANY assertion fails, the transaction is immediately rolled back.
"""

import os
import sys
import json
from datetime import datetime, timezone
import psycopg2
from dotenv import load_dotenv

load_dotenv('/home/ubuntu/ahc-bot/.env')
load_dotenv('.env')

TARGET_MEMBER_UUID = "1833915b-3cbb-4d31-867b-5d87151c9a90"
TARGET_GUILD_UUID = "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0"
TARGET_IGN = "Floor"
PROVEN_PLACEHOLDER_DID = "888899991111222233"
EXPECTED_SLOT = 39

def run_remediation(dry_run: bool = True):
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        print("ERROR: DATABASE_URL not set in environment.")
        sys.exit(1)

    print(f"[{'DRY-RUN' if dry_run else 'EXECUTE'}] Starting guarded remediation for Floor...")
    conn = psycopg2.connect(db_url)
    try:
        with conn.cursor() as cur:
            # 1. Acquire row lock and snapshot pre-remediation state
            cur.execute("""
                SELECT id, guild_id, ign, main_class, role, status, rank,
                       attendance_score, auction_allocation_score, performance_score,
                       discord_id, discord_name, created_at, updated_at
                FROM public.members
                WHERE id = %s::uuid AND guild_id = %s::uuid
                FOR UPDATE;
            """, (TARGET_MEMBER_UUID, TARGET_GUILD_UUID))

            row = cur.fetchone()
            if not row:
                raise AssertionError(f"Pre-flight failed: Member {TARGET_MEMBER_UUID} not found in guild {TARGET_GUILD_UUID}.")

            pre_snapshot = {
                "id": str(row[0]),
                "guild_id": str(row[1]),
                "ign": str(row[2]),
                "main_class": str(row[3]),
                "role": str(row[4]),
                "status": str(row[5]),
                "rank": str(row[6]),
                "attendance_score": float(row[7]) if row[7] is not None else 0.0,
                "auction_allocation_score": float(row[8]) if row[8] is not None else 0.0,
                "performance_score": float(row[9]) if row[9] is not None else 0.0,
                "discord_id": str(row[10]) if row[10] else None,
                "discord_name": str(row[11]) if row[11] else None,
                "created_at": str(row[12]),
                "updated_at": str(row[13])
            }

            print("Pre-Remediation Member Snapshot:")
            print(json.dumps(pre_snapshot, indent=2))

            # 2. Strict Pre-condition Assertions
            if pre_snapshot["ign"] != TARGET_IGN:
                raise AssertionError(f"Pre-flight failed: Expected IGN '{TARGET_IGN}', found '{pre_snapshot['ign']}'.")
            if pre_snapshot["discord_id"] != PROVEN_PLACEHOLDER_DID:
                raise AssertionError(f"Pre-flight failed: Expected placeholder discord_id '{PROVEN_PLACEHOLDER_DID}', found '{pre_snapshot['discord_id']}'.")

            # 3. Verify Slot Assignment
            cur.execute("""
                SELECT slot_number, slot_state
                FROM public.guild_roster_slots
                WHERE member_id = %s::uuid AND guild_id = %s::uuid;
            """, (TARGET_MEMBER_UUID, TARGET_GUILD_UUID))
            slot_row = cur.fetchone()
            if not slot_row:
                raise AssertionError(f"Pre-flight failed: No roster slot found for member {TARGET_MEMBER_UUID}.")
            if slot_row[0] != EXPECTED_SLOT or slot_row[1] != 'OCCUPIED':
                raise AssertionError(f"Pre-flight failed: Expected Slot {EXPECTED_SLOT} OCCUPIED, found Slot {slot_row[0]} {slot_row[1]}.")

            print(f"Verified Roster Slot: Slot #{slot_row[0]} (DB Row {slot_row[0] + 1}) — State: {slot_row[1]}")

            # 4. Perform Narrow Targeted Remediation
            cur.execute("""
                UPDATE public.members
                SET discord_id = NULL,
                    discord_name = NULL,
                    updated_at = now()
                WHERE id = %s::uuid
                  AND guild_id = %s::uuid
                  AND ign = %s
                  AND discord_id = %s
                RETURNING id, ign, discord_id, discord_name, main_class, role, status, updated_at;
            """, (TARGET_MEMBER_UUID, TARGET_GUILD_UUID, TARGET_IGN, PROVEN_PLACEHOLDER_DID))

            if cur.rowcount != 1:
                raise AssertionError(f"Expected exactly 1 row updated, got {cur.rowcount}. Rolling back.")

            updated_row = cur.fetchone()
            print("\nPost-Update Verification:")
            print(f"• ID:           {updated_row[0]}")
            print(f"• IGN:          {updated_row[1]} (Preserved)")
            print(f"• Discord ID:   {updated_row[2]} (Successfully Cleared to NULL)")
            print(f"• Discord Name: {updated_row[3]} (Successfully Cleared to NULL)")
            print(f"• Class / Role: {updated_row[4]} / {updated_row[5]} (Preserved)")
            print(f"• Status:       {updated_row[6]} (Preserved)")
            print(f"• Updated At:   {updated_row[7]}")

            # 5. Verify Available Roster Slots Unchanged
            cur.execute("""
                SELECT slot_number
                FROM public.guild_roster_slots
                WHERE guild_id = %s::uuid AND slot_state = 'AVAILABLE'
                ORDER BY slot_number ASC;
            """, (TARGET_GUILD_UUID,))
            available_slots = [r[0] for r in cur.fetchall()]
            print(f"\nAvailable Guild Slots: {available_slots}")
            if available_slots != [78, 142]:
                raise AssertionError(f"Available slots altered! Expected [78, 142], got {available_slots}.")

            if dry_run:
                conn.rollback()
                print("\n[DRY-RUN COMPLETE] All assertions passed. Changes rolled back cleanly. Zero modifications committed.")
            else:
                conn.commit()
                print("\n[TRANSACTION COMMITTED] Floor placeholder Discord ID successfully cleared to NULL.")

    except Exception as e:
        conn.rollback()
        print(f"\n[REMEDIATION ABORTED] Error encountered: {e}. Transaction rolled back.")
        raise
    finally:
        conn.close()

if __name__ == "__main__":
    is_dry = "--commit" not in sys.argv
    run_remediation(dry_run=is_dry)
