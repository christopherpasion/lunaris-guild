"""
scripts/migrate_lineup_to_supabase.py
======================================
Migrates active guild war lineups from the Google Sheet 'LINEUP' tab
(12 Elite Parties + 18 Sub Parties) into Supabase PostgreSQL:
  - public.events
  - public.rosters
  - public.roster_slots

Applies RLS policies and verifies foreign keys against public.members.
"""

import sys
import json
import logging
from datetime import datetime, timezone

# Ensure project root is in sys.path
sys.path.insert(0, ".")

import config
from services.sheets import get_structured_party_layout, clean_pilot_name, normalize_ign_string
from services.supabase_service import get_pg_connection, get_guild_id

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("MigrateLineup")


def run_migration(dry_run: bool = True):
    logger.info("⚔️ Starting Google Sheet LINEUP -> Supabase Migration...")

    # 1. Fetch parties from Google Sheet 'LINEUP' tab
    logger.info("Extracting 'Elite' and 'Sub' party layouts from Google Sheet...")
    elite_data = get_structured_party_layout("Elite")
    sub_data = get_structured_party_layout("Sub")

    elite_parties = elite_data.get("parties", [])
    sub_parties = sub_data.get("parties", [])

    logger.info(f"Retrieved {len(elite_parties)} Elite parties and {len(sub_parties)} Sub parties.")

    conn = get_pg_connection()
    conn.autocommit = False
    cur = conn.cursor()

    try:
        guild_uuid = get_guild_id(cur)
        logger.info(f"LUNARIS Guild UUID: {guild_uuid}")

        # 2. Fetch all members from public.members
        cur.execute("SELECT id, ign, role, main_class, performance_score FROM public.members WHERE guild_id = %s", (guild_uuid,))
        member_rows = cur.fetchall()
        logger.info(f"Loaded {len(member_rows)} members from Supabase.")

        member_map = {}
        for mid, ign, role, mclass, score in member_rows:
            clean = clean_pilot_name(ign).lower().strip()
            norm = normalize_ign_string(clean)
            info = {
                "id": str(mid),
                "ign": ign,
                "role": role or "DPS",
                "class": mclass or "Lord Knight",
                "score": float(score or 75.0)
            }
            member_map[clean] = info
            member_map[norm] = info

        # 3. Ensure active event exists in public.events
        cur.execute("""
            SELECT id FROM public.events
            WHERE guild_id = %s AND name = 'Guild League - Active Lineup'
            LIMIT 1;
        """, (guild_uuid,))
        row = cur.fetchone()
        if row:
            event_uuid = str(row[0])
            logger.info(f"Existing active event found: {event_uuid}")
        else:
            if dry_run:
                event_uuid = "00000000-0000-0000-0000-000000000001"
                logger.info("🛡️ [DRY-RUN] Simulation only: would create active event in public.events.")
            else:
                cur.execute("""
                    INSERT INTO public.events (
                        guild_id, name, type, starts_at, team_size, party_count, attendance_requirement
                    )
                    VALUES (%s, 'Guild League - Active Lineup', 'Guild League', now(), 60, 12, 80.0)
                    RETURNING id;
                """, (guild_uuid,))
                event_uuid = str(cur.fetchone()[0])
                logger.info(f"Created new event in public.events: {event_uuid}")

        # 4. Prepare Party Names Metadata
        party_names_meta = {
            "Elite Team": {},
            "Sub Team": {}
        }
        for idx, p in enumerate(elite_parties, start=1):
            party_names_meta["Elite Team"][str(idx)] = p.get("group") or f"Party {idx}"
        for idx, p in enumerate(sub_parties, start=1):
            party_names_meta["Sub Team"][str(idx)] = p.get("group") or f"Party {idx}"

        meta_json = json.dumps({
            "source": "Google Sheet LINEUP tab",
            "party_names": party_names_meta,
            "migrated_at": datetime.now(timezone.utc).isoformat(),
            "elite_parties_count": len(elite_parties),
            "sub_parties_count": len(sub_parties)
        })

        # 5. Create or update official active Roster in public.rosters
        cur.execute("""
            SELECT id FROM public.rosters
            WHERE event_id = %s AND name = 'Official Guild Lineup'
            LIMIT 1;
        """, (event_uuid,))
        row = cur.fetchone()
        if row:
            roster_uuid = str(row[0])
            if not dry_run:
                cur.execute("""
                    UPDATE public.rosters
                    SET is_approved = true, generated_meta = %s::jsonb
                    WHERE id = %s;
                """, (meta_json, roster_uuid))
                logger.info(f"Updated existing active roster: {roster_uuid}")
            else:
                logger.info(f"🛡️ [DRY-RUN] Would update existing active roster: {roster_uuid}")
        else:
            if dry_run:
                roster_uuid = "00000000-0000-0000-0000-000000000002"
                logger.info("🛡️ [DRY-RUN] Simulation only: would create official active roster in public.rosters.")
            else:
                cur.execute("""
                    INSERT INTO public.rosters (event_id, name, is_approved, generated_meta)
                    VALUES (%s, 'Official Guild Lineup', true, %s::jsonb)
                    RETURNING id;
                """, (event_uuid, meta_json))
                roster_uuid = str(cur.fetchone()[0])
                logger.info(f"Created official active roster: {roster_uuid}")

        # 6. Clear old slots for this roster before clean insertion (skip under dry-run)
        if not dry_run:
            cur.execute("DELETE FROM public.roster_slots WHERE roster_id = %s", (roster_uuid,))
            logger.info(f"Cleared previous slots for roster {roster_uuid}")

        # 7. Helper to process party list into roster_slots
        matched_count = 0
        unmatched_names = []
        total_slots_inserted = 0

        def process_parties(parties, raid_name):
            nonlocal matched_count, total_slots_inserted
            for party_idx, party in enumerate(parties, start=1):
                members_list = party.get("members", [])
                # Always pad to 5 slots per party
                for slot_idx in range(1, 6):
                    slot_member = members_list[slot_idx - 1] if slot_idx <= len(members_list) else None
                    member_id = None
                    assigned_role = None
                    score = None
                    locked = False

                    if slot_member:
                        raw_ign = slot_member.get("ign", "").strip()
                        clean = clean_pilot_name(raw_ign).lower().strip()
                        norm = normalize_ign_string(clean)

                        m_info = member_map.get(clean) or member_map.get(norm)
                        if m_info:
                            member_id = m_info["id"]
                            assigned_role = m_info["role"]
                            score = m_info["score"]
                            locked = True
                            matched_count += 1
                        else:
                            unmatched_names.append(raw_ign)

                    # Determine standard slot required role
                    req_role = "DPS"
                    if slot_idx == 1:
                        req_role = "All-Rounder"
                    elif slot_idx == 2:
                        req_role = "Support"
                    elif slot_idx == 3:
                        req_role = "Healer"

                    if not dry_run:
                        cur.execute("""
                            INSERT INTO public.roster_slots (
                                roster_id, raid_name, party_number, slot_number,
                                required_role, member_id, assigned_role, locked, score
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s);
                        """, (
                            roster_uuid, raid_name, party_idx, slot_idx,
                            req_role, member_id, assigned_role, locked, score
                        ))
                    total_slots_inserted += 1

        logger.info("Processing Elite Team party slots...")
        process_parties(elite_parties, "Elite Team")

        logger.info("Processing Sub Team party slots...")
        process_parties(sub_parties, "Sub Team")

        # 8. Apply RLS policies for authenticated access (skip in dry-run)
        if not dry_run:
            logger.info("Applying Row Level Security (RLS) authenticated SELECT policies...")
            rls_statements = [
                'ALTER TABLE public.events ENABLE ROW LEVEL SECURITY;',
                'DROP POLICY IF EXISTS "Anyone can read events" ON public.events;',
                'CREATE POLICY "Authenticated users can read events" ON public.events FOR SELECT TO authenticated, service_role USING (true);',

                'ALTER TABLE public.rosters ENABLE ROW LEVEL SECURITY;',
                'DROP POLICY IF EXISTS "Anyone can read rosters" ON public.rosters;',
                'CREATE POLICY "Authenticated users can read rosters" ON public.rosters FOR SELECT TO authenticated, service_role USING (true);',

                'ALTER TABLE public.roster_slots ENABLE ROW LEVEL SECURITY;',
                'DROP POLICY IF EXISTS "Anyone can read roster slots" ON public.roster_slots;',
                'CREATE POLICY "Authenticated users can read roster slots" ON public.roster_slots FOR SELECT TO authenticated, service_role USING (true);'
            ]
            for stmt in rls_statements:
                cur.execute(stmt)

            logger.info("RLS policies successfully applied.")

        # 9. Summary verification
        if dry_run:
            conn.rollback()
            logger.info(f"🛡️ [DRY-RUN] Simulation only: planned event {event_uuid}, roster {roster_uuid}, {total_slots_inserted} slots ({matched_count} matched). Zero SQL mutations executed.")
            return True

        cur.execute("SELECT count(*) FROM public.roster_slots WHERE roster_id = %s", (roster_uuid,))
        total_slots = cur.fetchone()[0]

        cur.execute("SELECT count(*) FROM public.roster_slots WHERE roster_id = %s AND member_id IS NOT NULL", (roster_uuid,))
        filled_slots = cur.fetchone()[0]

        conn.commit()
        logger.info("✅ Migration transaction successfully committed.")

        logger.info("=" * 60)
        logger.info("🎉 LINEUP MIGRATION SUMMARY")
        logger.info(f"Active Event UUID: {event_uuid}")
        logger.info(f"Active Roster UUID: {roster_uuid}")
        logger.info(f"Total Slots Created: {total_slots} (Elite: {len(elite_parties)*5}, Sub: {len(sub_parties)*5})")
        logger.info(f"Filled / Assigned Slots: {filled_slots}")
        logger.info(f"Matched Players: {matched_count}")
        if unmatched_names:
            logger.warning(f"Unmatched sheet player names ({len(unmatched_names)}): {unmatched_names}")
        logger.info("=" * 60)
        return True

    except Exception as e:
        conn.rollback()
        logger.error(f"Migration failed (transaction rolled back): {e}", exc_info=True)
        return False
    finally:
        conn.close()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Migrate LINEUP from Sheet to Supabase")
    parser.add_argument("--apply", action="store_true", help="Apply migration to Supabase PostgreSQL (default is dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate migration without modifying database")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.apply
    if dry_run:
        logger.info("🛡️ Executing in DRY-RUN mode. Zero database mutations. Pass --apply to persist changes.")
    success = run_migration(dry_run=dry_run)
    sys.exit(0 if success else 1)
