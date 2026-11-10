"""
scripts/sync_roster_discord_ids.py
==================================
Synchronizes verified Discord Snowflake IDs and Discord handles into
Supabase PostgreSQL (public.members) for all active guild roster members.
"""

import os
import sys
import re
import sqlite3
import asyncio
import aiohttp
import logging

sys.path.insert(0, ".")

import config
from services.supabase_service import get_pg_connection, get_guild_id

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("SyncRosterDiscordIDs")


def clean_name(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"[👑⭐\[\]\(\)\{\}]", "", s)
    return s.strip().lower()


async def run_sync(dry_run: bool = True):
    logger.info("🛡️ Starting Discord ID -> Supabase public.members synchronization...")

    # 1. Fetch live Discord Guild Members
    headers = {"Authorization": f"Bot {config.DISCORD_BOT_TOKEN}"}
    url = f"https://discord.com/api/v10/guilds/{config.GUILD_ID}/members?limit=1000"
    
    async with aiohttp.ClientSession() as session:
        async with session.get(url, headers=headers) as resp:
            discord_members = await resp.json() if resp.status == 200 else []

    logger.info(f"Loaded {len(discord_members)} members from Discord Guild API.")

    discord_by_id = {}
    discord_by_name = {}
    for dm in discord_members:
        u = dm.get("user", {})
        uid = str(u.get("id"))
        uname = u.get("username", "")
        gname = u.get("global_name", "")
        nick = dm.get("nick", "")
        
        info = {
            "id": uid,
            "username": uname,
            "global_name": gname,
            "nick": nick
        }
        discord_by_id[uid] = info
        for val in [uname, gname, nick]:
            if val:
                c = clean_name(val)
                if c and c not in discord_by_name:
                    discord_by_name[c] = info
                delim_matches = re.findall(r"\[(.*?)\]|\((.*?)\)", val)
                for groups in delim_matches:
                    for g in groups:
                        if g:
                            cg = clean_name(g)
                            if len(cg) >= 3 and cg not in discord_by_name:
                                discord_by_name[cg] = info
                for part in (re.split(r"[\|\/]+", val) if ("|" in val or "/" in val) else []):
                    cp = clean_name(part)
                    if len(cp) >= 3 and cp not in discord_by_name:
                        discord_by_name[cp] = info

    # Discovered manual overrides
    manual_overrides = {
        "meowiewowie": "376873169614536724",  # MeowieWowie෴
        "薩綺sacchi": "603079513060147210",    # 薩基(Sacchi)
        "elation": "336517646667218954",      # Elation / _mimo.
    }

    # 2. SQLite onboarding.db map
    sqlite_db_path = getattr(config, "DB_PATH", os.getenv("SQLITE_DB_PATH", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "onboarding.db")))
    s_conn = sqlite3.connect(sqlite_db_path)
    s_cur = s_conn.cursor()
    s_cur.execute("SELECT user_id, ign FROM member_profiles;")
    sqlite_map = {clean_name(r[1]): str(r[0]) for r in s_cur.fetchall() if r[1] and r[0]}
    s_cur.execute("SELECT user_id, ign FROM applications WHERE status = 'approved';")
    for r in s_cur.fetchall():
        if r[1] and r[0]:
            sqlite_map[clean_name(r[1])] = str(r[0])
    s_cur.close()
    s_conn.close()

    # 3. Supabase connection
    p_conn = get_pg_connection()
    p_conn.autocommit = True
    p_cur = p_conn.cursor()

    guild_uuid = get_guild_id(p_cur)
    logger.info(f"Connected to Supabase Guild UUID: {guild_uuid}")

    # Fetch all members in Supabase
    p_cur.execute("""
        SELECT id, ign, discord_name, discord_id 
        FROM public.members 
        WHERE guild_id = %s;
    """, (guild_uuid,))
    db_members = p_cur.fetchall()
    logger.info(f"Found {len(db_members)} members in Supabase public.members.")

    updated_count = 0
    already_correct = 0
    unresolved = []

    for m_uuid, ign, current_d_name, current_d_id in db_members:
        c_ign = clean_name(ign)
        d_id_str = str(current_d_id or "").strip()
        final_id = None
        source = None

        if c_ign in manual_overrides:
            final_id = manual_overrides[c_ign]
            source = "Manual Override"
        elif len(d_id_str) >= 15 and not d_id_str.startswith("88000"):
            final_id = d_id_str
            source = "Existing Snowflake"
        elif c_ign in sqlite_map and len(sqlite_map[c_ign]) >= 15 and not sqlite_map[c_ign].startswith("88000"):
            final_id = sqlite_map[c_ign]
            source = "SQLite DB"
        elif c_ign in discord_by_name:
            final_id = discord_by_name[c_ign]["id"]
            source = "Discord Guild Nick/User Match"

        if not final_id or len(final_id) < 15 or final_id.startswith("88000"):
            unresolved.append((ign, d_id_str))
            continue

        # Look up discord handle
        d_info = discord_by_id.get(final_id)
        final_uname = ""
        if d_info:
            final_uname = d_info.get("username") or ""
        elif current_d_name:
            final_uname = current_d_name

        # If already matching, skip unnecessary update
        if str(current_d_id or "").strip() == final_id and str(current_d_name or "").strip() == final_uname:
            already_correct += 1
            continue

        # Update in Supabase
        if dry_run:
            logger.info(f"[DRY-RUN] Would update '{ign}': Discord ID -> {final_id} (@{final_uname}) [{source}]")
            updated_count += 1
            continue

        p_cur.execute("""
            UPDATE public.members
            SET discord_id = %s,
                discord_name = COALESCE(NULLIF(%s, ''), discord_name),
                updated_at = now()
            WHERE id = %s;
        """, (final_id, final_uname, m_uuid))

        updated_count += 1
        logger.info(f"✅ Updated '{ign}': Discord ID -> {final_id} (@{final_uname}) [{source}]")

    logger.info("==========================================")
    logger.info(f"Sync Results:")
    logger.info(f"  - Total Members: {len(db_members)}")
    logger.info(f"  - Updated Records: {updated_count}")
    logger.info(f"  - Already Accurate: {already_correct}")
    logger.info(f"  - Total Resolved: {updated_count + already_correct} / {len(db_members)}")
    logger.info(f"  - Unresolved: {len(unresolved)}")
    for ign, old_id in unresolved:
        logger.warning(f"     * Unresolved: '{ign}' (Current: '{old_id}')")
    logger.info("==========================================")

    p_cur.close()
    p_conn.close()


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Synchronize Discord IDs into Supabase public.members")
    parser.add_argument("--apply", action="store_true", help="Apply updates to Supabase PostgreSQL (default is dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate updates without modifying database")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.apply
    if dry_run:
        logger.info("🛡️ Executing in DRY-RUN mode. Zero database mutations. Pass --apply to persist changes.")
    asyncio.run(run_sync(dry_run=dry_run))


if __name__ == "__main__":
    main()
