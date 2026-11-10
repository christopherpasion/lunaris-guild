#!/usr/bin/env python3
"""
scripts/execute_discord_role_sync.py

Mass synchronization of Discord server roles based on the Master Roster Google Spreadsheet:
1. Division Roles:
   - Assigns @Elite (1556145924244377600) to members in Elite party boxes on LINEUP tab.
   - Assigns @Sub (1556145925926428713) to members in Sub party boxes on LINEUP tab.
   - Enforces strict 1-division exclusivity (strips conflicting division role).
2. Class / Job Roles:
   - Assigns respective Class roles (Lord Knight, Paladin, High Wizard, etc.) from DB tab.
   - Enforces strict 1-class exclusivity (strips conflicting other class roles).
3. Non-Destructive:
   - Only manages the 2 division roles and 14 class roles.
   - Leaves all administrative, officer, booster, and generic roles untouched.
4. Rate-Limit Resilient:
   - Paces requests at 0.15s per operation and automatically handles HTTP 429 Retry-After.
"""

import os
import sys
import re
import asyncio
import logging
import argparse
from typing import Dict, List, Optional, Set, Tuple

# Ensure repository root is on sys.path
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import aiohttp
import config
import database
from services.sheets import (
    get_gspread_client,
    get_sheet_roster_divisions,
    clean_pilot_name,
    normalize_ign_string,
    is_valid_member_ign,
)

# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("DiscordRoleSync")

# Target Discord Guild
GUILD_ID = getattr(config, "GUILD_ID", 1313387745241989181)

# Division Role IDs
DIVISION_ROLES = {
    "Elite": "1556145924244377600",
    "Sub": "1556145925926428713",
}

# Class Role IDs (Lowercased keys for resolution)
CLASS_ROLES = {
    "lord knight": "1556145927625113630",
    "paladin": "1556145929642442762",
    "high wizard": "1556145931097870376",
    "druid": "1556145932683182173",
    "high priest": "1556145934478610503",
    "champion": "1556145936722296832",
    "whitesmith": "1556145939193012265",
    "creator": "1556145940908212235",
    "sniper": "1556145942812557372",
    "bard": "1556145944330768487",
    "dancer": "1556145947208056842",
    "assassin": "1556145948802162789",
    "assassin x": "1556145948802162789",
    "assassin cross": "1556145948802162789",
    "rebel": "1556145950295330886",
    "stalker": "1556145951972925481",
    "rogue": "1556145951972925481",
    "shadow chaser": "1556145951972925481",
    "professor": "1556183479438282892",
    "sage": "1556183479438282892",
    "sorcerer": "1556183479438282892",
}

# Friendly display names for logging
ROLE_NAMES = {
    "1556145924244377600": "Elite",
    "1556145925926428713": "Sub",
    "1556145927625113630": "Lord Knight",
    "1556145929642442762": "Paladin",
    "1556145931097870376": "High Wizard",
    "1556145932683182173": "Druid",
    "1556145934478610503": "High Priest",
    "1556145936722296832": "Champion",
    "1556145939193012265": "Whitesmith",
    "1556145940908212235": "Creator",
    "1556145942812557372": "Sniper",
    "1556145944330768487": "Bard",
    "1556145947208056842": "Dancer",
    "1556145948802162789": "Assassin",
    "1556145950295330886": "Rebel",
    "1556145951972925481": "Stalker",
    "1556183479438282892": "Professor",
}

ALL_DIVISION_ROLE_IDS = set(DIVISION_ROLES.values())
ALL_CLASS_ROLE_IDS = set(CLASS_ROLES.values())
ALL_MANAGED_ROLE_IDS = ALL_DIVISION_ROLE_IDS | ALL_CLASS_ROLE_IDS


async def discord_api_request(
    session: aiohttp.ClientSession,
    method: str,
    url: str,
    max_retries: int = 5,
) -> dict:
    """Executes a Discord REST API request with automatic 429 rate limit backoff."""
    for attempt in range(1, max_retries + 1):
        try:
            async with session.request(method, url) as resp:
                if resp.status in (200, 204):
                    if resp.status == 204:
                        return {"success": True, "status": 204}
                    data = await resp.json()
                    return {"success": True, "status": 200, "data": data}
                elif resp.status == 429:
                    retry_after = 1.0
                    try:
                        data = await resp.json()
                        retry_after = float(data.get("retry_after", 1.0))
                    except Exception:
                        pass
                    logger.warning(
                        f"Rate limited (429) on {method} {url}. Sleeping {retry_after + 0.25:.2f}s (attempt {attempt}/{max_retries})..."
                    )
                    await asyncio.sleep(retry_after + 0.25)
                else:
                    text = await resp.text()
                    logger.error(f"HTTP {resp.status} on {method} {url}: {text}")
                    return {"success": False, "status": resp.status, "error": text}
        except Exception as e:
            logger.error(f"Network error on {method} {url}: {e} (attempt {attempt}/{max_retries})")
            await asyncio.sleep(1.0)

    return {"success": False, "status": 429, "error": "Max retries exceeded"}


def load_sheet_roster_and_classes() -> Tuple[List[dict], dict]:
    """
    Fetches the 147 roster members from LINEUP and their respective classes from DB tab.
    Returns:
        (roster_list, stats_summary)
    """
    logger.info("1. Loading Roster Divisions from LINEUP tab...")
    div_res = get_sheet_roster_divisions(config.MASTER_ROSTER_SHEET_ID)
    if not div_res.get("success"):
        raise RuntimeError(f"Failed to fetch roster divisions from sheet: {div_res.get('error')}")

    elite_igns = div_res["divisions"]["Elite"]
    sub_igns = div_res["divisions"]["Sub"]
    logger.info(f"Loaded {len(elite_igns)} Elite members and {len(sub_igns)} Sub members from LINEUP tab.")

    logger.info("2. Loading Member Classes from DB tab...")
    client = get_gspread_client()
    sh = client.open_by_key(config.MASTER_ROSTER_SHEET_ID)
    ws_db = sh.worksheet("DB")
    rows = ws_db.get_all_values()

    db_class_map = {}
    for r in rows[1:]:
        if len(r) >= 2 and r[0].strip() and r[1].strip():
            raw_ign = r[0].strip()
            ign = clean_pilot_name(raw_ign)
            cls_name = r[1].strip()
            if is_valid_member_ign(ign) and cls_name.lower() not in ("class", "none", "n/a"):
                db_class_map[ign.lower()] = cls_name
                # Also store normalized IGN
                norm = normalize_ign_string(ign)
                if norm:
                    db_class_map[norm] = cls_name

    roster_list = []
    for ign in elite_igns:
        clean_ign = clean_pilot_name(ign).strip()
        cls_name = db_class_map.get(clean_ign.lower()) or db_class_map.get(normalize_ign_string(clean_ign), "Unknown")
        roster_list.append({
            "ign": clean_ign,
            "raw_ign": ign,
            "division": "Elite",
            "class": cls_name,
        })

    for ign in sub_igns:
        clean_ign = clean_pilot_name(ign).strip()
        cls_name = db_class_map.get(clean_ign.lower()) or db_class_map.get(normalize_ign_string(clean_ign), "Unknown")
        roster_list.append({
            "ign": clean_ign,
            "raw_ign": ign,
            "division": "Sub",
            "class": cls_name,
        })

    stats = {
        "total_lineup": len(roster_list),
        "elite_count": len(elite_igns),
        "sub_count": len(sub_igns),
        "classes_mapped": sum(1 for m in roster_list if m["class"] != "Unknown"),
    }
    logger.info(f"Roster compilation complete: {stats['total_lineup']} players ({stats['classes_mapped']} classes mapped).")
    return roster_list, stats


def match_member_to_discord(
    sheet_member: dict,
    discord_members: List[dict],
    ign_map: dict,
    claimed_user_ids: Set[str],
) -> Tuple[Optional[dict], Optional[str]]:
    """
    Applies high-confidence 4-tier matching algorithm to identify Discord member.
    Ensures no duplicate claims.
    """
    ign = sheet_member["ign"]
    clean_lower = ign.lower()
    norm_ign = normalize_ign_string(ign)

    by_uid = {str(m["user"]["id"]): m for m in discord_members}

    # Tier 1: SQLite Database user_id mapping
    if clean_lower in ign_map:
        info = ign_map[clean_lower]
        uid = str(info.get("user_id", 0))
        if uid in by_uid and uid not in claimed_user_ids:
            return by_uid[uid], "Tier 1 (DB)"

    # Tier 2: Exact Clean Nick / Global / Username
    for m in discord_members:
        uid = str(m["user"]["id"])
        if uid in claimed_user_ids:
            continue
        nick = clean_pilot_name(m.get("nick") or "").strip().lower()
        gname = clean_pilot_name(m["user"].get("global_name") or "").strip().lower()
        uname = clean_pilot_name(m["user"].get("username") or "").strip().lower()
        if clean_lower in (nick, gname, uname):
            return m, "Tier 2 (Clean Exact)"

    # Tier 3: Parenthesis / Bracket Extraction & Suffix stripping
    for m in discord_members:
        uid = str(m["user"]["id"])
        if uid in claimed_user_ids:
            continue
        names = [m.get("nick") or "", m["user"].get("global_name") or "", m["user"].get("username") or ""]
        for n in names:
            if not n:
                continue
            # Check inside brackets: Ahps(Kite) -> kite
            inside = re.findall(r"[\(\[\{]([^\)\]\}]+)[\)\]\}]", n)
            for b in inside:
                if clean_pilot_name(b).strip().lower() == clean_lower:
                    return m, "Tier 3 (Bracket Inside)"
            # Check outside brackets: [SSR] Kid -> kid
            outside = re.sub(r"[\(\[\{].*?[\)\]\}]", "", n).strip()
            if clean_pilot_name(outside).strip().lower() == clean_lower:
                return m, "Tier 3 (Bracket Prefix)"
            # Special gaming suffixes like trailing '神' (e.g. arte神 -> arte)
            clean_suffix = re.sub(r"[神👑⭐🌟🎖️]+$", "", n).strip().lower()
            if clean_suffix == clean_lower:
                return m, "Tier 3 (Suffix Stripped)"

    # Tier 4: Unicode / Symbol Normalization & Multilingual Subwords
    if len(norm_ign) >= 3:
        for m in discord_members:
            uid = str(m["user"]["id"])
            if uid in claimed_user_ids:
                continue
            names = [m.get("nick") or "", m["user"].get("global_name") or "", m["user"].get("username") or ""]
            for n in names:
                if not n:
                    continue
                if normalize_ign_string(n) == norm_ign:
                    return m, "Tier 4 (Normalized)"

    # Tier 5: Latin Subword Match for Multilingual / Chinese Hybrid Names (e.g., 薩綺Sacchi -> 薩基(Sacchi))
    ign_latin_words = [w.lower() for w in re.findall(r"[a-zA-Z]{4,}", ign)]
    if ign_latin_words:
        for m in discord_members:
            uid = str(m["user"]["id"])
            if uid in claimed_user_ids:
                continue
            names = [m.get("nick") or "", m["user"].get("global_name") or "", m["user"].get("username") or ""]
            for n in names:
                if not n:
                    continue
                n_lower = n.lower()
                for ilw in ign_latin_words:
                    if ilw in n_lower:
                        return m, "Tier 5 (Latin Subword)"

    return None, None


async def run_discord_role_sync(is_live: bool = False):
    """Orchestrates sheet reading, member matching, diff calculation, and role synchronization."""
    logger.info("=================================================================")
    logger.info(f"=== Starting Discord Role Sync from Google Sheets (LIVE={is_live}) ===")
    logger.info("=================================================================")

    # 1. Fetch data from sheets
    roster_list, stats = load_sheet_roster_and_classes()

    # 2. Fetch Discord members and verify roles
    bot_token = config.DISCORD_BOT_TOKEN
    headers = {
        "Authorization": f"Bot {bot_token}",
        "Content-Type": "application/json",
    }

    async with aiohttp.ClientSession(headers=headers) as session:
        logger.info(f"3. Fetching server roles for Guild {GUILD_ID}...")
        roles_res = await discord_api_request(
            session, "GET", f"https://discord.com/api/v10/guilds/{GUILD_ID}/roles"
        )
        if not roles_res.get("success"):
            raise RuntimeError(f"Failed to fetch guild roles: {roles_res.get('error')}")

        server_roles = {r["id"]: r for r in roles_res["data"]}
        logger.info(f"Verified {len(server_roles)} total roles in Discord server.")

        # Ensure all managed roles exist
        for role_id in ALL_MANAGED_ROLE_IDS:
            if role_id not in server_roles:
                role_name = ROLE_NAMES.get(role_id, "Unknown")
                logger.error(f"Managed role '{role_name}' (ID: {role_id}) not found on Discord server!")
                raise RuntimeError(f"Missing required role ID: {role_id}")

        logger.info("4. Fetching all server members from Discord REST API...")
        members_res = await discord_api_request(
            session, "GET", f"https://discord.com/api/v10/guilds/{GUILD_ID}/members?limit=1000"
        )
        if not members_res.get("success"):
            raise RuntimeError(f"Failed to fetch guild members: {members_res.get('error')}")

        discord_members = members_res["data"]
        logger.info(f"Fetched {len(discord_members)} members from Discord server.")

        # Load database mappings
        logger.info("5. Loading onboarding database member mappings...")
        ign_map = database.get_member_ign_map()

        # 6. Match members
        matched_actions = []
        unmatched_members = []
        claimed_user_ids = set()

        for sheet_m in roster_list:
            m, tier = match_member_to_discord(sheet_m, discord_members, ign_map, claimed_user_ids)
            if m:
                uid = str(m["user"]["id"])
                claimed_user_ids.add(uid)
                matched_actions.append({
                    "sheet": sheet_m,
                    "discord_member": m,
                    "match_tier": tier,
                })
            else:
                unmatched_members.append(sheet_m)

        logger.info(f"Matching Results: {len(matched_actions)} / {len(roster_list)} matched ({len(unmatched_members)} unmatched).")

        # 7. Calculate Role Diffs
        logger.info("6. Calculating Role Differences (Division & Class exclusivity)...")
        operations = []
        summary_adds = 0
        summary_removes = 0

        for action in matched_actions:
            sheet_m = action["sheet"]
            dm = action["discord_member"]
            user_id = str(dm["user"]["id"])
            current_roles = set(dm.get("roles", []))

            target_div = sheet_m["division"]
            target_div_role_id = DIVISION_ROLES[target_div]

            target_cls = sheet_m["class"]
            target_cls_role_id = CLASS_ROLES.get(target_cls.strip().lower())

            roles_to_add = set()
            roles_to_remove = set()

            # Division logic
            if target_div_role_id not in current_roles:
                roles_to_add.add(target_div_role_id)

            for div_id in ALL_DIVISION_ROLE_IDS:
                if div_id != target_div_role_id and div_id in current_roles:
                    roles_to_remove.add(div_id)

            # Class logic
            if target_cls_role_id:
                if target_cls_role_id not in current_roles:
                    roles_to_add.add(target_cls_role_id)

                for cls_id in ALL_CLASS_ROLE_IDS:
                    if cls_id != target_cls_role_id and cls_id in current_roles:
                        roles_to_remove.add(cls_id)

            if roles_to_add or roles_to_remove:
                operations.append({
                    "user_id": user_id,
                    "sheet_ign": sheet_m["ign"],
                    "discord_name": dm.get("nick") or dm["user"].get("global_name") or dm["user"]["username"],
                    "target_div": target_div,
                    "target_cls": target_cls,
                    "roles_to_add": list(roles_to_add),
                    "roles_to_remove": list(roles_to_remove),
                })
                summary_adds += len(roles_to_add)
                summary_removes += len(roles_to_remove)

        logger.info(
            f"Calculated Diff: {len(operations)} members require changes ({summary_adds} roles to add, {summary_removes} roles to remove)."
        )

        # 8. Print Audit Table
        print("\n" + "=" * 80)
        print("MEMBER ROLE ACTIONS PREVIEW")
        print("=" * 80)
        for op in operations:
            adds_str = ", ".join(f"+@{ROLE_NAMES.get(r, r)}" for r in op["roles_to_add"]) if op["roles_to_add"] else "None"
            rems_str = ", ".join(f"-@{ROLE_NAMES.get(r, r)}" for r in op["roles_to_remove"]) if op["roles_to_remove"] else "None"
            print(f"[{op['target_div']}] {op['sheet_ign']:16s} (Discord: {op['discord_name']})")
            print(f"      Add:    {adds_str}")
            print(f"      Remove: {rems_str}")

        if unmatched_members:
            print("\n" + "=" * 80)
            print("UNMATCHED SHEET MEMBERS (Not in Discord server or unlinked)")
            print("=" * 80)
            for um in unmatched_members:
                print(f"  [{um['division']}] {um['ign']:16s} | Class: {um['class']}")

        print("\n" + "=" * 80)
        print("EXECUTION SUMMARY")
        print("=" * 80)
        print(f"Total Sheet Lineup:      {len(roster_list)} (60 Elite, 87 Sub)")
        print(f"Successfully Matched:    {len(matched_actions)} / {len(roster_list)}")
        print(f"Unmatched Players:       {len(unmatched_members)}")
        print(f"Members Requiring Diffs: {len(operations)}")
        print(f"Total Role Additions:    {summary_adds}")
        print(f"Total Role Removals:     {summary_removes}")
        print(f"Execution Mode:          {'LIVE (Applying to Discord)' if is_live else 'DRY RUN (No changes made)'}")
        print("=" * 80 + "\n")

        # 9. Execute Live Modifications if requested
        if is_live:
            if not operations:
                logger.info("All member roles are already in 100% sync! Zero changes needed.")
                return

            logger.info(f"Executing {summary_adds + summary_removes} live role operations with rate-limit pacing (0.15s)...")
            executed_ops = 0
            failed_ops = 0

            for op in operations:
                uid = op["user_id"]
                ign = op["sheet_ign"]

                # 1. Removals
                for role_id in op["roles_to_remove"]:
                    role_name = ROLE_NAMES.get(role_id, role_id)
                    url = f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}/roles/{role_id}"
                    res = await discord_api_request(session, "DELETE", url)
                    if res.get("success"):
                        executed_ops += 1
                        logger.info(f"[-] Removed @{role_name} from {ign} ({uid})")
                    else:
                        failed_ops += 1
                        logger.error(f"[!] FAILED removing @{role_name} from {ign} ({uid}): {res.get('error')}")
                    await asyncio.sleep(0.15)

                # 2. Additions
                for role_id in op["roles_to_add"]:
                    role_name = ROLE_NAMES.get(role_id, role_id)
                    url = f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}/roles/{role_id}"
                    res = await discord_api_request(session, "PUT", url)
                    if res.get("success"):
                        executed_ops += 1
                        logger.info(f"[+] Added @{role_name} to {ign} ({uid})")
                    else:
                        failed_ops += 1
                        logger.error(f"[!] FAILED adding @{role_name} to {ign} ({uid}): {res.get('error')}")
                    await asyncio.sleep(0.15)

            logger.info("=================================================================")
            logger.info(f"=== LIVE SYNC COMPLETE: {executed_ops} operations executed, {failed_ops} failed. ===")
            logger.info("=================================================================")
        else:
            logger.info("DRY RUN finished. Run with --live to execute these changes on the Discord server.")


def main():
    parser = argparse.ArgumentParser(description="Synchronize Discord roles from Master Roster Sheet")
    parser.add_argument(
        "--live",
        action="store_true",
        help="Execute live role changes on Discord (Default is dry-run)",
    )
    args = parser.parse_args()

    asyncio.run(run_discord_role_sync(is_live=args.live))


if __name__ == "__main__":
    main()
