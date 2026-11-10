"""
scripts/enforce_150_authoritative_members.py
Authoritative Reconciliation & Hard Cap Enforcement:
1. Merges alias pairs and populates previous_igns TEXT[].
2. Re-points foreign keys (attendance, bids, auction_requests, roster_slots).
3. Purges all 26 non-authoritative/duplicate records from public.members.
4. Enforces EXACTLY 150 active guild members.
5. Installs PostgreSQL trigger 'trg_check_active_member_cap' hard-capping at 150 max.
"""

import os
import sys
import datetime
import logging
import argparse
import psycopg2
from psycopg2.extras import Json

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import services.supabase_service as ss

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("Enforce150")

AUTHORITATIVE_150 = [
    "Kid", "Helper", "-Diogy-", "KICMARS", "Incenity", "Espi", "Sheesshh", "PoiBear", "KhyeL", "Janjalani",
    "LimTm", "Eurasia", "Basilio", "Illumina", "Murderous", "Mae", "Ganzo", "Aeridea", "kype", "t0pGunner",
    "Jujubee", "KinkyGoat", "Yokishiro", "Chouxcream", "SugarRoll", "aev", "Rainbow77", "PetWussy69", "Athena", "Ez",
    "LunaBear", "Androstane", "神Emiya", "VyeRx", "Zet", "vandiesel", "Jayesp", "Jollsky", "PawbloEscoBear", "Senku",
    "Zoltan", "Durin", "dems", "Grood", "Paladin", "MEW", "PRIMORDIAL", "CutieMage", "Oinkie", "Benoor",
    "シPako", "Mikatsu", "Zeca", "么 docG", "Jynx", "[SSR]-Noor", "Poshywap", "xTrey", "Kalbocetamol", "MoshieBear",
    "Spade", "gageru", "PutTANKinaNew", "Ktz", "KiminoYAWA", "Mozarx?", "chuv", "PATS", "Heiz", "FishTea吉",
    "Tey", "Jesteezy", "ADHS", "FukikoMikoto", "MiTZuHa", "JIA", "BeLLeSa", "[SSR]-VLAD", "xKian", "blair",
    "Kyden", "arte", "Pandapop", "Korobii", "WTFudge?!", "MjGrim", "Zagatto", "薩綺Sacchi", "王JC", "Joshii",
    "SantoDemonyo", "XenGr", "Rinyui", "Ciel", "Aerith", "Husky", "ImuZak", "xGojouW", "Rambooo", "Ljei",
    "Vivy", "xtile", "Oli", "TagaLamas", "Valentina", "Arjon", "IC0C0I", "Cunnilingus", "ZFlunk", "Timocci",
    "MarcoPogi", "BBGBear", "Veritas", "[SSR]-EZ2GET", "[GM] Adam", "[SSR]Hard2GET", "Kunewhooo", "MadrePhine03", "Ririn", "HarOO",
    "DUCK", "Rooth", "FAARROOOUUUQKK", "Shijirou", "KuyaWapakelz", "[SSR]-Bardagol", "TotoyBrown", "MeowieWowie", "Mistee", "MoneyG",
    "Rembert", "Kavz", "Kirbyyy", "How2PlayROW", "Erika", "Magzy", "Saruman", "AlphaSIG", "Edchelito", "Clevery",
    "MARTES", "Elation", "MeeLay", "Hygieia", "Tarobear", "Dash", "snowhite", "Koreanimport", "Polaris", "ink2019"
]

# Alias map: (Alias/New Name on Sheet) -> (Authoritative Member Name)
ALIAS_MERGE_MAP = {
    "Hambog": "KiminoYAWA",
    "SSSSS": "Helper",
    "Shi-Murasaki": "Tey",
    "Bwiset": "xtile",
    "Chelsea": "Korobii",
    "AEsirSIG": "AlphaSIG",
    "Veintidos": "シPako",
}


def validate_authoritative_roster(roster: list) -> bool:
    """Validates that the authoritative list is complete, valid, non-empty, and free of duplicates."""
    if not isinstance(roster, (list, tuple)):
        raise ValueError(f"Authoritative roster must be a list, got {type(roster).__name__}")
    if len(roster) != 150:
        raise ValueError(f"Authoritative roster must contain exactly 150 members, found {len(roster)}")
    
    seen = set()
    for idx, name in enumerate(roster):
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"Authoritative roster contains invalid or empty member identity at index {idx}: {name!r}")
        name_clean = name.strip()
        if len(name_clean) > 32:
            raise ValueError(f"Member identity '{name_clean}' exceeds maximum allowed length of 32 characters")
        name_lower = name_clean.lower()
        if name_lower in seen:
            raise ValueError(f"Authoritative roster contains duplicate member identity: '{name_clean}'")
        seen.add(name_lower)
    return True


def main(confirm_deactivations: bool = False, dry_run: bool = True):
    conn = ss.get_pg_connection()
    conn.autocommit = False
    cur = conn.cursor()

    try:
        logger.info(f"Targeting exactly {len(AUTHORITATIVE_150)} authoritative guild members.")
        if dry_run:
            logger.info("🛡️ [DRY-RUN] Simulation mode active. Zero database mutations will be committed.")

        # Fail closed if target guild ID cannot be verified
        target_guild_id = ss.get_guild_id(cur)
        if not target_guild_id:
            raise ValueError("Target guild UUID could not be determined. Aborting reconciliation to prevent tenant corruption.")

        # Acquire transaction-scoped advisory lock to serialize concurrent executions on target guild
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('enforce_150_' || %s::text));", (str(target_guild_id),))

        # Validate input allowlist structure before any database queries
        validate_authoritative_roster(AUTHORITATIVE_150)

        # 1. Fetch all authoritative member records scoped strictly to target guild
        cur.execute("""
            SELECT id, ign, previous_igns, discord_id 
            FROM public.members 
            WHERE guild_id = %s AND lower(ign) = ANY(%s)
        """, (target_guild_id, [n.lower() for n in AUTHORITATIVE_150]))
        auth_rows = cur.fetchall()
        auth_by_ign = {r[1].lower(): {"id": str(r[0]), "ign": r[1], "previous_igns": list(r[2] or []), "discord_id": r[3]} for r in auth_rows}
        logger.info(f"Loaded {len(auth_by_ign)} / {len(AUTHORITATIVE_150)} authoritative members from DB.")

        missing_members = set(n.lower() for n in AUTHORITATIVE_150) - set(auth_by_ign.keys())
        if missing_members:
            raise ValueError(f"Authoritative list verification failed: {len(missing_members)} members not found in guild {target_guild_id}: {sorted(list(missing_members))}")

        # 2. Merge known aliases into authoritative records
        for alias_ign, auth_ign in ALIAS_MERGE_MAP.items():
            cur.execute("SELECT id, ign, discord_id FROM public.members WHERE guild_id = %s AND lower(ign) = lower(%s)", (target_guild_id, alias_ign))
            alias_row = cur.fetchone()
            if not alias_row:
                continue
            alias_id, _, alias_did = alias_row
            auth_record = auth_by_ign[auth_ign.lower()]
            auth_id = auth_record["id"]

            if dry_run:
                logger.info(f"🛡️ [DRY-RUN] Preflight: would merge alias '{alias_ign}' (UUID: {alias_id}) -> '{auth_ign}' (UUID: {auth_id}). Skipping mutations.")
                continue

            logger.info(f"Merging alias '{alias_ign}' (UUID: {alias_id}) -> '{auth_ign}' (UUID: {auth_id})...")

            # Transfer attendance (safely handle existing records)
            cur.execute("""
                UPDATE public.attendance a
                SET member_id = %s
                WHERE a.member_id = %s
                  AND NOT EXISTS (
                      SELECT 1 FROM public.attendance sub 
                      WHERE sub.event_id = a.event_id AND sub.member_id = %s
                  )
            """, (auth_id, alias_id, auth_id))
            cur.execute("DELETE FROM public.attendance WHERE member_id = %s", (alias_id,))
            
            # Transfer bids (safely handle existing records)
            cur.execute("""
                UPDATE public.bids b
                SET member_id = %s
                WHERE b.member_id = %s
                  AND NOT EXISTS (
                      SELECT 1 FROM public.bids sub 
                      WHERE sub.auction_item_id = b.auction_item_id AND sub.member_id = %s
                  )
            """, (auth_id, alias_id, auth_id))
            cur.execute("DELETE FROM public.bids WHERE member_id = %s", (alias_id,))

            # Transfer member_stats
            cur.execute("""
                UPDATE public.member_stats ms
                SET member_id = %s
                WHERE ms.member_id = %s
                  AND NOT EXISTS (
                      SELECT 1 FROM public.member_stats sub
                      WHERE sub.member_id = %s AND sub.captured_at = ms.captured_at
                  )
            """, (auth_id, alias_id, auth_id))
            cur.execute("DELETE FROM public.member_stats WHERE member_id = %s", (alias_id,))

            # Transfer auction_requests
            cur.execute("UPDATE public.auction_requests SET ign = %s WHERE lower(ign) = lower(%s)", (auth_ign, alias_ign))

            # Transfer roster_slots (if auth already has slot in that roster, vacate alias slot; else transfer)
            cur.execute("""
                UPDATE public.roster_slots rs
                SET member_id = %s
                WHERE rs.member_id = %s
                  AND NOT EXISTS (
                      SELECT 1 FROM public.roster_slots sub
                      WHERE sub.roster_id = rs.roster_id AND sub.member_id = %s
                  )
            """, (auth_id, alias_id, auth_id))
            cur.execute("UPDATE public.roster_slots SET member_id = NULL, assigned_role = NULL, score = NULL WHERE member_id = %s", (alias_id,))

            # Append alias to previous_igns on auth record
            cur.execute("""
                UPDATE public.members 
                SET previous_igns = array_append(
                    array_remove(COALESCE(previous_igns, '{}'), %s), 
                    %s
                ),
                discord_id = COALESCE(members.discord_id, %s)
                WHERE id = %s
            """, (alias_ign, alias_ign, alias_did, auth_id))

            # Also update web_accounts previous_igns if exists
            cur.execute("""
                UPDATE public.web_accounts
                SET previous_igns = array_append(
                    array_remove(COALESCE(previous_igns, '{}'), %s),
                    %s
                )
                WHERE lower(ign) = lower(%s)
            """, (alias_ign, alias_ign, auth_ign))

        # 3. Re-point or vacate roster slots holding non-authoritative members for the target guild
        auth_id_set = {r["id"] for r in auth_by_ign.values()}
        if dry_run:
            cur.execute("""
                SELECT count(*) FROM public.roster_slots
                WHERE member_id IS NOT NULL 
                  AND member_id::text NOT IN %s
                  AND roster_id IN (SELECT id FROM public.rosters WHERE guild_id = %s)
            """, (tuple(auth_id_set), target_guild_id))
            slot_row = cur.fetchone()
            vacated_slots = slot_row[0] if slot_row else 0
            logger.info(f"🛡️ [DRY-RUN] Preflight: {vacated_slots} non-authoritative roster slots would be vacated.")
        else:
            cur.execute("""
                UPDATE public.roster_slots
                SET member_id = NULL, assigned_role = NULL, score = NULL
                WHERE member_id IS NOT NULL 
                  AND member_id::text NOT IN %s
                  AND roster_id IN (SELECT id FROM public.rosters WHERE guild_id = %s)
            """, (tuple(auth_id_set), target_guild_id))
            logger.info(f"Vacated any roster slots not mapped to the 150 authoritative members.")

        # Preflight verification: verify current active roster and compute proposed changes diff
        cur.execute("SELECT id, ign FROM public.members WHERE guild_id = %s AND status = 'Active'", (target_guild_id,))
        current_active = cur.fetchall()
        auth_set = set(n.lower() for n in AUTHORITATIVE_150)
        deactivate_candidates = [r[1] for r in current_active if r[1].lower() not in auth_set]

        logger.info(f"Preflight diff: Current Active = {len(current_active)}, Proposed Deactivations = {len(deactivate_candidates)} ({deactivate_candidates})")

        MAX_SAFE_DEACTIVATIONS = 35
        if len(deactivate_candidates) > MAX_SAFE_DEACTIVATIONS:
            raise RuntimeError(
                f"Safety threshold breached: Reconciliation would deactivate {len(deactivate_candidates)} active members "
                f"(safety threshold: {MAX_SAFE_DEACTIVATIONS}). Potential wrong-guild, incomplete, or corrupted allowlist."
            )

        # Safety threshold & Operator confirmation:
        # Require explicit operator authorization (--confirm-deactivations) if any active member would be deactivated.
        # A numerical threshold alone does not authorize deactivations.
        if deactivate_candidates and not confirm_deactivations:
            raise RuntimeError(
                f"Destructive operation aborted: Reconciliation would deactivate {len(deactivate_candidates)} active member(s): "
                f"{deactivate_candidates}. Numerical thresholds alone do not authorize deactivations. "
                f"Explicit operator authorization via '--confirm-deactivations' is required."
            )

        if dry_run:
            logger.info(f"🛡️ [DRY-RUN] Preflight complete: Current Active = {len(current_active)}, Proposed Deactivations = {len(deactivate_candidates)} ({deactivate_candidates}). Zero database mutations executed.")
            conn.rollback()
            return

        # 4. Deactivate non-authoritative members for the target guild rather than unscoped deletion
        # Preserves intentionally 'Retired' members so historical retirement status is not clobbered
        cur.execute("""
            UPDATE public.members
            SET status = 'Inactive', updated_at = now()
            WHERE guild_id = %s
              AND lower(ign) NOT IN %s
              AND status != 'Retired'
        """, (target_guild_id, tuple([n.lower() for n in AUTHORITATIVE_150])))
        logger.info(f"Purged non-authoritative member records for guild {target_guild_id} (preserving Retired).")

        # 5. Set status = 'Active' for authoritative members in the target guild (preserving Retired)
        cur.execute("""
            UPDATE public.members
            SET status = 'Active', updated_at = now()
            WHERE guild_id = %s
              AND lower(ign) IN %s
              AND status != 'Retired'
        """, (target_guild_id, tuple([n.lower() for n in AUTHORITATIVE_150])))
        logger.info(f"Set status = 'Active' for all 150 authoritative members.")

        # 6. Verify count
        cur.execute("SELECT count(*) FROM public.members WHERE status = 'Active' AND guild_id = %s", (target_guild_id,))
        active_count = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM public.members WHERE guild_id = %s", (target_guild_id,))
        total_count = cur.fetchone()[0]
        logger.info(f"Verification: Active Members = {active_count}, Total Members = {total_count}")
        assert active_count == 150, f"Expected 150 active members, got {active_count}"
        assert total_count >= 150, f"Expected at least 150 members in guild, got {total_count}"

        # 7. Install PostgreSQL Trigger to permanently lock the 150 member ceiling
        logger.info("Installing PostgreSQL trigger 'trg_check_active_member_cap'...")
        cur.execute("""
            CREATE OR REPLACE FUNCTION check_active_guild_member_cap()
            RETURNS TRIGGER AS $$
            DECLARE
                active_count INT;
            BEGIN
                IF NEW.status = 'Active' THEN
                    SELECT COUNT(*) INTO active_count 
                    FROM public.members 
                    WHERE status = 'Active' 
                      AND guild_id = NEW.guild_id 
                      AND id != COALESCE(NEW.id, '00000000-0000-0000-0000-000000000000'::uuid);
                    
                    IF active_count >= 150 THEN
                        RAISE EXCEPTION 'Guild capacity exceeded: Maximum 150 active members allowed in guild %. Currently active: %', NEW.guild_id, active_count;
                    END IF;
                END IF;
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql;

            DROP TRIGGER IF EXISTS trg_check_active_member_cap ON public.members;
            CREATE TRIGGER trg_check_active_member_cap
            BEFORE INSERT OR UPDATE OF status ON public.members
            FOR EACH ROW EXECUTE FUNCTION check_active_guild_member_cap();
        """)
        logger.info("Trigger 'trg_check_active_member_cap' successfully installed.")

        conn.commit()
        logger.info("✅ SUCCESS: Database reconciled to exactly 150 members and hard cap trigger locked!")

    except Exception as e:
        conn.rollback()
        logger.error(f"Reconciliation aborted: {e}", exc_info=True)
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Enforce 150 Authoritative Guild Members")
    parser.add_argument("--apply", action="store_true", help="Apply member reconciliation to PostgreSQL (default is dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate reconciliation without modifying database")
    parser.add_argument("--confirm-deactivations", action="store_true", help="Explicitly authorize deactivating candidate members")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.apply
    if dry_run:
        logger.info("🛡️ Executing in DRY-RUN mode. Zero database mutations. Pass --apply to persist changes.")
    main(confirm_deactivations=args.confirm_deactivations, dry_run=dry_run)
