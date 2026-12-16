import os
import re
import logging
import asyncio
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any, Tuple

import discord
from discord import app_commands
from discord.ext import commands

import config
import database
import services.sheets as sheets_service
from services.supabase_service import (
    sync_member_profile_to_supabase,
    get_pg_connection,
    get_guild_id,
    find_existing_member_by_ign,
    link_existing_member_discord_id_sql
)

logger = logging.getLogger("LunarisOnboarding")

# Supported Classes for LUNARIS titles
RONW_CLASSES = [
    "Lord Knight", "Paladin", "High Wizard", "Professor",
    "Druid", "High Priest", "Champion", "Whitesmith",
    "Creator", "Sniper", "Bard", "Gypsy",
    "Assassin Cross", "Stalker", "Rebel"
]

ROMC_CLASSES = [
    "Knight / Lord Knight", "Crusader / Paladin",
    "Wizard / High Wizard", "Sage / Professor",
    "Priest / High Priest", "Monk / Champion",
    "Blacksmith / Whitesmith", "Alchemist / Creator",
    "Hunter / Sniper", "Bard", "Dancer",
    "Assassin / SinX", "Rogue / Stalker"
]

# Official LUNARIS Custom Guild Emojis
LUNARIS_CLASS_EMOJIS = {
    "lord knight": ("knight", 1556167006279962695),
    "knight": ("knight", 1556167006279962695),
    "paladin": ("crusader", 1556167007815204935),
    "crusader": ("crusader", 1556167007815204935),
    "high wizard": ("wizard", 1556167010222739477),
    "wizard": ("wizard", 1556167010222739477),
    "professor": ("prof", 1558548705374634045),
    "prof": ("prof", 1558548705374634045),
    "sage": ("prof", 1558548705374634045),
    "druid": ("kanos", 1556167012097589340),
    "high priest": ("priest", 1556167014488346634),
    "priest": ("priest", 1556167014488346634),
    "champion": ("monk", 1556167016803733525),
    "monk": ("monk", 1556167016803733525),
    "whitesmith": ("blacksmith", 1556167020431675403),
    "blacksmith": ("blacksmith", 1556167020431675403),
    "creator": ("alchemist", 1556167022558187522),
    "alchemist": ("alchemist", 1556167022558187522),
    "sniper": ("hunter", 1556167024848412672),
    "hunter": ("hunter", 1556167024848412672),
    "clown": ("bard", 1556167026752618496),
    "bard": ("bard", 1556167026752618496),
    "gypsy": ("dancer", 1556167029814202388),
    "dancer": ("dancer", 1556167029814202388),
    "assassin cross": ("assassin", 1556167031756165152),
    "assassin": ("assassin", 1556167031756165152),
    "sinx": ("assassin", 1556167031756165152),
    "stalker": ("stalker", 1558548709657022575),
    "rogue": ("stalker", 1558548709657022575),
    "rebel": ("rebel", 1556167033706774641),
    "gunslinger": ("rebel", 1556167033706774641),
}


def get_class_partial_emoji(class_name: str) -> Optional[discord.PartialEmoji]:
    """Resolves class name to its custom discord.PartialEmoji for select menus."""
    if not class_name:
        return None
    c_low = class_name.lower().strip()
    for key, (e_name, e_id) in LUNARIS_CLASS_EMOJIS.items():
        if key in c_low or c_low in key:
            return discord.PartialEmoji(name=e_name, id=e_id)
    return None


def get_class_emoji_str(class_name: str) -> str:
    """Returns custom Discord emoji markdown string <:name:id> for embeds."""
    pe = get_class_partial_emoji(class_name)
    if pe and pe.id:
        return f"<:{pe.name}:{pe.id}>"
    return "🧙"


def is_recruiter_or_officer(member: Any) -> bool:
    """Checks if a Discord member has Recruiter, Officer, or Admin permissions using unified Role ID verification."""
    from services.discord_utils import is_officer
    return is_officer(member)


async def assign_applicant_roles(
    guild: discord.Guild,
    member: discord.Member,
    game: str,
    class_name: str,
    ign: str
) -> List[str]:
    """
    Authoritatively assigns Game Member role + Class role, and updates Discord nickname.
    Returns list of readable assigned role names.
    """
    roles_added = []

    def can_assign_role(r: Any) -> bool:
        if not guild or not r:
            return False
        bot_member = getattr(guild, "me", None)
        if not bot_member:
            return True
        perms = getattr(bot_member, "guild_permissions", None)
        if perms is not None and getattr(perms, "manage_roles", None) is False:
            logger.warning(f"Bot lacks manage_roles permission to assign {r.name} to {member}")
            return False
        top_role = getattr(bot_member, "top_role", None)
        if top_role is not None and r != top_role:
            try:
                r_pos = getattr(r, "position", None)
                t_pos = getattr(top_role, "position", None)
                if isinstance(r_pos, (int, float)) and isinstance(t_pos, (int, float)):
                    if r_pos >= t_pos:
                        logger.warning(f"Bot hierarchy prevents assigning {r.name} (position {r_pos} >= {t_pos})")
                        return False
                elif r >= top_role:
                    logger.warning(f"Bot hierarchy prevents assigning {r.name} (role >= bot top role)")
                    return False
            except (TypeError, AttributeError):
                pass
        if getattr(r, "managed", False) is True:
            logger.warning(f"Cannot assign managed integration role {r.name}")
            return False
        return True

    # 1. Game Member Role
    game_upper = (game or "").upper()
    role_to_add = None
    if "ROMC" in game_upper:
        romc_role_id = getattr(config, "MEMBER_ROMC_ROLE_ID", 1340143822113476650)
        role_to_add = guild.get_role(romc_role_id)
    else:  # Default RONW
        ronw_role_id = getattr(config, "MEMBER_RONW_ROLE_ID", 1526892371487227924)
        role_to_add = guild.get_role(ronw_role_id)

    if role_to_add and role_to_add not in member.roles:
        if can_assign_role(role_to_add):
            try:
                await member.add_roles(role_to_add, reason=f"LUNARIS Onboarding Approved ({game})")
                roles_added.append(role_to_add.name)
            except Exception as e:
                logger.warning(f"Could not assign game role {role_to_add.name} to {member}: {e}")

    # 2. Class Role (B09-F08: Game-scoped mapping & hierarchy checks)
    c_lower = class_name.lower().strip()
    is_romc = "ROMC" in game_upper
    class_role = None

    # Step A: Check configured class role mappings
    try:
        profiles = database.get_all_game_profiles()
        target_prof_id = None
        for p in profiles:
            p_name = p.get("name", "").upper()
            if is_romc and "ROMC" in p_name:
                target_prof_id = p.get("id")
                break
            elif not is_romc and "ROMC" not in p_name:
                target_prof_id = p.get("id")
                break
        if target_prof_id:
            mappings = database.get_class_role_mappings(target_prof_id)
            if c_lower in mappings:
                class_role = guild.get_role(mappings[c_lower])
    except Exception as e_map:
        logger.debug(f"Could not check configured class role mapping: {e_map}")

    # Step B: Scoped guild roles scan
    if not class_role:
        search_terms = [c_lower]
        if "/" in c_lower:
            search_terms.extend([part.strip() for part in c_lower.split("/")])

        scoped_patterns = []
        if is_romc:
            for term in search_terms:
                scoped_patterns.extend([
                    f"{term} - romc",
                    f"{term} (romc)",
                    f"{term} [romc]",
                    f"romc - {term}",
                ])
        else:
            for term in search_terms:
                scoped_patterns.extend([
                    f"{term} - ronw",
                    f"{term} - row",
                    f"{term} (ronw)",
                    f"{term} (row)",
                    f"ronw - {term}",
                    f"row - {term}",
                ])

        excluded_tokens = ["ronw", "row"] if is_romc else ["romc"]
        member_role_ids = {
            getattr(config, "MEMBER_RONW_ROLE_ID", 0),
            getattr(config, "MEMBER_ROMC_ROLE_ID", 0),
            getattr(config, "MEMBER_ROLE_ID", 0),
        }

        # 1. Match explicit game-scoped patterns first
        for r in guild.roles:
            if r.id in member_role_ids or getattr(r, "managed", False) is True:
                continue
            r_name_low = r.name.lower().strip()
            if any(p == r_name_low for p in scoped_patterns):
                class_role = r
                break

        # 2. Match exact canonical class name (strictly rejecting opposite game tokens)
        if not class_role:
            for r in guild.roles:
                if r.id in member_role_ids or getattr(r, "managed", False) is True:
                    continue
                r_name_low = r.name.lower().strip()
                if any(tok in r_name_low for tok in excluded_tokens):
                    continue
                if any(term == r_name_low for term in search_terms):
                    class_role = r
                    break

    if class_role and class_role not in member.roles:
        if can_assign_role(class_role):
            try:
                await member.add_roles(class_role, reason=f"LUNARIS Onboarding Class Grant ({class_name})")
                roles_added.append(class_role.name)
            except Exception as e:
                logger.warning(f"Could not assign class role {class_role.name} to {member}: {e}")

    # 3. Server Nickname update
    if ign:
        try:
            await member.edit(nick=ign, reason="LUNARIS Onboarding IGN Sync")
        except discord.Forbidden:
            logger.info(f"Bot hierarchy prevented updating nickname for {member} (likely owner or higher role).")
        except Exception as e:
            logger.warning(f"Failed to set nickname for {member}: {e}")

    return roles_added


def build_ronw_welcome_dm_embed_and_view(ign: str, class_name: str) -> Tuple[discord.Embed, Optional[discord.ui.View]]:
    """
    Constructs the canonical RONW 3-step Website & Channel Quick-Start Tutorial embed
    and 'Open LUNARIS Website' link button view.
    """
    stats_channel_id = getattr(config, "STATS_CHECK_CHANNEL_ID", 1562141810204082348)
    portal_channel_id = getattr(config, "MEMBER_PORTAL_CHANNEL_ID", 1564007896180592740)
    auction_channel_id = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
    cz_channel_id = getattr(config, "CALAMITY_ZONE_CHANNEL_ID", 1567819500416536678)
    loa_channel_id = getattr(config, "LOA_CHANNEL_ID", 1556059862306259025)
    job_change_channel_id = getattr(config, "JOB_AND_NAME_CHANGE_CHANNEL_ID", 1556069573168726096)
    web_url = (getattr(config, "WEB_URL", "") or "https://www.lunaris-guild.online").rstrip("/")

    dm_embed = discord.Embed(
        title="🌙 Welcome to LUNARIS Guild! (RONW)",
        description=(
            f"Congratulations **{ign}**! Your application to **LUNARIS** for "
            f"**Ragnarok: New World (RONW)** has been approved!\n\n"
            f"⚔️ **Assigned Role**: `@Member - RONW`\n"
            f"🧙 **Class**: {get_class_emoji_str(class_name)} `{class_name}`\n"
            f"🏷️ **IGN**: `{ign}`\n\n"
            f"### 🌐 Step 1: Register & Sign In on the LUNARIS Website\n"
            f"We have an official guild web portal at **{web_url}**!\n"
            f"• Go to <#{portal_channel_id}> and click **`🌐 1-Click Login / PIN`** (or **`🔐 Set Web Password`** to set permanent credentials), **OR**\n"
            f"• Open **{web_url}** and click **`Login with Discord`**.\n\n"
            f"### 📊 Mandatory Next Step: Stat Registration\n"
            f"Add and keep your character stats updated using either method:\n"
            f"1. **On the Website (`Stats` Tab)**: Upload your in-game Character Info screenshots (our AI OCR auto-fills your stats!), toggle **Ultimate Skill / Hydra Card / Skel Worker Card**, and click **Save**.\n"
            f"2. **In Discord (<#{stats_channel_id}>)**: Drag & drop your stat screenshots into <#{stats_channel_id}> for automatic OCR roster logging.\n\n"
            f"### ⚔️ Step 3: Guild Tools & Essential Channels\n"
            f"• **War Deployment**: Check your WoE / Guild League squad & party assignment on the website's **Deployment** tab.\n"
            f"• **Guild Auction**: Bid on boss drops at **{web_url}/auction** or <#{auction_channel_id}>.\n"
            f"• **Calamity Zone**: Join carry queues at **{web_url}/cz** or <#{cz_channel_id}>.\n"
            f"• **LOA & IGN / Job Changes**: Submit via the website or in <#{loa_channel_id}> & <#{job_change_channel_id}>."
        ),
        color=0x2ecc71
    )
    dm_embed.set_footer(text="LUNARIS Guild • Ragnarok: The New World")

    dm_view: Optional[discord.ui.View] = None
    try:
        dm_view = discord.ui.View()
        dm_view.add_item(
            discord.ui.Button(
                label="Open LUNARIS Website",
                style=discord.ButtonStyle.link,
                url=web_url,
            )
        )
    except Exception:
        dm_view = None

    return dm_embed, dm_view


async def purge_bot_dms_for_user(
    bot: Any,
    user_id: int,
    guild: Optional[discord.Guild] = None,
    limit: int = 50,
    reason: str = "",
) -> int:
    """
    Deletes all messages authored by this bot inside the user's DM channel when a member leaves the guild.
    Strictly skips deletion if the user currently holds @Member - RONW, @ROMC Member, or any Officer role.
    """
    if not bot or not user_id:
        return 0

    try:
        uid = int(user_id)
    except (ValueError, TypeError):
        return 0

    try:
        target_guild = guild or (
            bot.get_guild(getattr(config, "GUILD_ID", 1313387745241989181))
            if hasattr(bot, "get_guild")
            else None
        )
        if target_guild and hasattr(target_guild, "get_member"):
            live_member = target_guild.get_member(uid)
            if live_member and hasattr(live_member, "roles"):
                protected_role_ids = {
                    getattr(config, "MEMBER_RONW_ROLE_ID", 1526892371487227924),
                    getattr(config, "MEMBER_ROLE_ID", 1526892371487227924),
                    getattr(config, "MEMBER_ROMC_ROLE_ID", 1340143822113476650),
                    getattr(config, "OFFICER_ROLE_ID", 1313389172643463209),
                    getattr(config, "RECRUITER_ROLE_ID", 1559808903665946634),
                    getattr(config, "BOT_MODERATOR_ROLE_ID", 1559809488637268029),
                    1527203718595088434,
                    1533493352043909395,
                    1556059862348202077,
                }
                held_ids = {getattr(r, "id", 0) for r in live_member.roles}
                if held_ids & protected_role_ids:
                    logger.info(
                        f"Skipping Bot DM purge for user {uid}: still holds active/protected guild role(s)."
                    )
                    return 0

        user = bot.get_user(uid) if hasattr(bot, "get_user") else None
        if not user and hasattr(bot, "fetch_user"):
            try:
                user = await bot.fetch_user(uid)
            except Exception:
                user = None
        if not user:
            return 0

        dm_ch = getattr(user, "dm_channel", None)
        if not dm_ch and hasattr(user, "create_dm"):
            dm_ch = await user.create_dm()
        if not dm_ch or not hasattr(dm_ch, "history"):
            return 0

        bot_uid = getattr(getattr(bot, "user", None), "id", None)
        deleted = 0
        async for msg in dm_ch.history(limit=limit):
            author_id = getattr(getattr(msg, "author", None), "id", None)
            is_bot_msg = (author_id == bot_uid) if bot_uid else bool(getattr(getattr(msg, "author", None), "bot", False))
            if is_bot_msg and hasattr(msg, "delete"):
                try:
                    await msg.delete()
                    deleted += 1
                    await asyncio.sleep(0.25)
                except (discord.NotFound, discord.Forbidden):
                    pass
                except Exception as e_del:
                    logger.debug(f"Could not delete bot DM message {getattr(msg, 'id', '?')} for {uid}: {e_del}")

        if deleted > 0:
            logger.info(f"🧹 Purged {deleted} bot DM message(s) for departed user {uid} (reason={reason or 'left_guild'}).")
        return deleted
    except Exception as e:
        logger.debug(f"Bot DM purge skipped/failed for user {uid}: {e}")
        return 0


async def notify_recruit_via_dm_or_channel(
    guild: Optional[discord.Guild],
    member: Optional[discord.Member],
    game: str,
    ign: str,
    class_name: str,
    ticket_channel: Optional[discord.abc.Messageable] = None,
    interaction: Optional[discord.Interaction] = None,
    app_id: Optional[int] = None
) -> dict:
    """
    Sends personalized welcome DM with instructions for #stats-check.
    If recruit's DMs are disabled (403 Forbidden / HTTPException):
    - NEVER post in #stats-check, #welcome, or other public channels.
    - If member has an accessible private onboarding ticket/thread, notify them there.
    - If no suitable private member-facing channel exists, notify the approving administrator
      privately through the active interaction (ephemeral) or existing staff review workflow.
    - Accurately reports whether the recruit was directly contacted.
    """
    stats_channel_id = getattr(config, "STATS_CHECK_CHANNEL_ID", 1562141810204082348)
    welcome_channel_id = getattr(config, "WELCOME_CHANNEL_ID", 1340005803934875648)
    mgmt_channel_id = getattr(config, "GUILD_MANAGEMENT_CHANNEL_ID", 1556057601622544415)
    portal_channel_id = getattr(config, "MEMBER_PORTAL_CHANNEL_ID", 1564007896180592740)
    web_url = (getattr(config, "WEB_URL", "") or "https://www.lunaris-guild.online").rstrip("/")
    is_romc = "ROMC" in (game or "").upper()

    result = {
        "success": False,
        "dm_sent": False,
        "ticket_notified": False,
        "admin_notified": False,
        "contact_status": "undelivered"
    }

    if not member:
        logger.warning(f"Cannot notify recruit '{ign}': member object is None.")
        result["contact_status"] = "member_missing"
        if interaction and hasattr(interaction, "followup") and hasattr(interaction.followup, "send"):
            try:
                await interaction.followup.send(
                    f"⚠️ **Notice**: The applicant **{ign}** is no longer in this Discord server.",
                    ephemeral=True
                )
                result["admin_notified"] = True
            except Exception as e_warn:
                logger.debug(f"Could not deliver applicant-missing notice: {e_warn}")
        return result

    dm_view: Optional[discord.ui.View] = None
    if is_romc:
        dm_embed = discord.Embed(
            title="🌙 Welcome to LUNARIS Guild! (ROMC)",
            description=(
                f"Congratulations **{ign}**! Your application to **LUNARIS** for "
                f"**Ragnarok Origin: Classic (ROMC)** has been approved by the leadership team!\n\n"
                f"🛡️ **Assigned Role**: `@Member - ROMC`\n"
                f"🧙 **Class**: {get_class_emoji_str(class_name)} `{class_name}`\n"
                f"🏷️ **IGN**: `{ign}`\n\n"
                f"Welcome to the family! Feel free to introduce yourself in guild chat and join our upcoming events."
            ),
            color=0x3498db
        )
        dm_embed.set_footer(text="LUNARIS Guild • Ragnarok Origin: Classic")
    else:
        dm_embed, dm_view = build_ronw_welcome_dm_embed_and_view(ign=ign, class_name=class_name)

    # 1. Attempt private DM first
    try:
        send_kwargs: Dict[str, Any] = {"embed": dm_embed}
        if dm_view is not None:
            send_kwargs["view"] = dm_view
        await member.send(**send_kwargs)
        logger.info(f"📨 Sent welcome DM to {member} ({ign}).")
        result["success"] = True
        result["dm_sent"] = True
        result["contact_status"] = "dm_sent"
        return result
    except (discord.Forbidden, discord.HTTPException) as e_dm:
        logger.info(f"User {member} has DMs closed or unreachable ({e_dm}). Checking fallback options.")

    # 2. Case B Fallback 1: Check for accessible private onboarding ticket or thread
    resolved_ticket_ch = ticket_channel
    if not resolved_ticket_ch and app_id and guild:
        try:
            app_record = database.get_application_by_id(app_id)
            if app_record and app_record.get("ticket_channel_id"):
                raw_t_id = app_record["ticket_channel_id"]
                try:
                    t_id = int(raw_t_id)
                    if t_id > 0:
                        resolved_ticket_ch = guild.get_channel(t_id) or guild.get_thread(t_id)
                        if not resolved_ticket_ch and hasattr(guild, "fetch_channel"):
                            try:
                                resolved_ticket_ch = await guild.fetch_channel(t_id)
                            except Exception:
                                pass
                except (ValueError, TypeError):
                    pass
        except Exception as e_lookup:
            logger.debug(f"Could not resolve ticket channel for app #{app_id}: {e_lookup}")

    # Validate that resolved_ticket_ch is a legitimate private ticket/thread and NEVER stats/welcome/management/portal
    forbidden_channel_ids = {stats_channel_id, welcome_channel_id, mgmt_channel_id, portal_channel_id}
    if resolved_ticket_ch and getattr(resolved_ticket_ch, "id", None) not in forbidden_channel_ids:
        # Verify recruit has access to this ticket channel
        has_access = False
        try:
            if hasattr(resolved_ticket_ch, "permissions_for"):
                perms = resolved_ticket_ch.permissions_for(member)
                has_access = getattr(perms, "view_channel", False) or getattr(perms, "read_messages", False)
            elif hasattr(resolved_ticket_ch, "members"):
                has_access = member in resolved_ticket_ch.members
            else:
                has_access = True
        except Exception:
            has_access = False

        if has_access and hasattr(resolved_ticket_ch, "send"):
            try:
                if is_romc:
                    ticket_msg = (
                        f"🎉 Welcome {member.mention}! Your application for **LUNARIS ({game})** has been approved!"
                    )
                else:
                    ticket_msg = (
                        f"🎉 Welcome {member.mention}! Your application for **LUNARIS ({game})** has been approved!\n"
                        f"*(Note: Your Discord DMs are closed! Visit <#{portal_channel_id}> or **{web_url}** to sign in to the LUNARIS Website, and upload your character stats on the website's **Stats** tab or in <#{stats_channel_id}>!)*"
                    )
                await resolved_ticket_ch.send(ticket_msg)
                logger.info(f"Notified recruit {member} in private ticket channel {resolved_ticket_ch.id}.")
                result["success"] = True
                result["ticket_notified"] = True
                result["contact_status"] = "ticket_notified"
                return result
            except Exception as e_t:
                logger.warning(f"Could not send notification to private ticket channel {resolved_ticket_ch}: {e_t}")

    # 3. Case B Fallback 2: No private ticket channel exists -> Notify approving admin privately
    result["contact_status"] = "dms_closed"
    if interaction and hasattr(interaction, "followup") and hasattr(interaction.followup, "send"):
        try:
            admin_notice = (
                f"⚠️ **DM Delivery Notice**: {member.mention}'s Discord DMs are closed. "
                f"They could not be contacted automatically by DM.\n"
                f"Please manually remind them to sign in via <#{portal_channel_id}> (`{web_url}`) and upload their character profile screenshots on the website or in <#{stats_channel_id}>."
            )
            await interaction.followup.send(admin_notice, ephemeral=True)
            result["admin_notified"] = True
            logger.info(f"Notified approving admin {interaction.user} via ephemeral interaction that {member}'s DMs are closed.")
        except Exception as e_ephem:
            logger.warning(f"Could not send ephemeral admin notice: {e_ephem}")

    return result


# ==============================================================================
# UI COMPONENTS: WELCOME DESK & ONBOARDING FORM
# ==============================================================================

class LunarisWelcomeDeskView(discord.ui.View):
    """
    Persistent View deployed in #welcome (1340005803934875648).
    Renders the Join LUNARIS Guild entry button.
    """
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Join LUNARIS Guild",
        style=discord.ButtonStyle.primary,
        custom_id="lunaris_welcome_join_btn",
        emoji="🌙"
    )
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        # Open game selection modal / view (ephemeral)
        view = GameSelectionView()
        embed = discord.Embed(
            title="🌙 Welcome to LUNARIS Guild Onboarding",
            description=(
                "Please select the Ragnarok title you are joining:\n\n"
                "• ⚔️ **Ragnarok: New World (RONW)**\n"
                "• 🛡️ **Ragnarok Origin: Classic (ROMC)**"
            ),
            color=0x5865F2
        )
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class GameSelectionView(discord.ui.View):
    """Ephemeral View for selecting RONW or ROMC."""
    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.button(
        label="Ragnarok: New World (RONW)",
        style=discord.ButtonStyle.success,
        emoji="⚔️",
        custom_id="lunaris_game_ronw"
    )
    async def ronw_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = ClassSelectionView(game="RONW", classes_list=RONW_CLASSES)
        embed = discord.Embed(
            title="⚔️ RONW Onboarding — Select Your Class",
            description="Choose your primary character class from the dropdown menu below:",
            color=0x2ecc71
        )
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(
        label="Ragnarok Origin: Classic (ROMC)",
        style=discord.ButtonStyle.primary,
        emoji="🛡️",
        custom_id="lunaris_game_romc"
    )
    async def romc_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = ClassSelectionView(game="ROMC", classes_list=ROMC_CLASSES)
        embed = discord.Embed(
            title="🛡️ ROMC Onboarding — Select Your Class",
            description="Choose your primary character class from the dropdown menu below:",
            color=0x3498db
        )
        await interaction.response.edit_message(embed=embed, view=view)


class ClassSelect(discord.ui.Select):
    """Dropdown menu for character class."""
    def __init__(self, game: str, classes_list: List[str]):
        options = [
            discord.SelectOption(
                label=cls_name,
                value=cls_name,
                emoji=get_class_partial_emoji(cls_name) or "⚔️"
            )
            for cls_name in classes_list[:25]
        ]
        super().__init__(placeholder="Select your character class...", min_values=1, max_values=1, options=options)
        self.game = game

    async def callback(self, interaction: discord.Interaction):
        selected_class = self.values[0]
        modal = LunarisIgnModal(game=self.game, selected_class=selected_class)
        await interaction.response.send_modal(modal)


class ClassSelectionView(discord.ui.View):
    """View housing the class dropdown."""
    def __init__(self, game: str, classes_list: List[str]):
        super().__init__(timeout=180)
        self.add_item(ClassSelect(game=game, classes_list=classes_list))


class LunarisIgnModal(discord.ui.Modal):
    """Modal to capture applicant's In-Game Name (IGN)."""
    ign_input = discord.ui.TextInput(
        label="In-Game Name (IGN)",
        placeholder="Enter your exact character name in-game",
        min_length=2,
        max_length=24,
        required=True
    )

    def __init__(self, game: str, selected_class: str):
        super().__init__(title=f"LUNARIS {game} — Enter IGN")
        self.game = game
        self.selected_class = selected_class

    async def on_submit(self, interaction: discord.Interaction):
        # 1. Prompt interaction deferral to prevent 3s timeout (B09-F05)
        await interaction.response.defer(ephemeral=True)

        ign = self.ign_input.value.strip()

        # Resolve configured profile ID if exists
        bound_prof_id = None
        try:
            for p in database.get_all_game_profiles():
                if self.game.upper() in p.get("name", "").upper():
                    bound_prof_id = p.get("id")
                    break
        except Exception:
            pass

        # 2. Persist application before dispatching notifications
        app_id = database.save_application(
            user_id=interaction.user.id,
            username=str(interaction.user),
            ign=ign,
            current_class=self.selected_class,
            alt_class="N/A",
            title="N/A",
            gears="N/A",
            ticket_channel_id=0,
            game_profile_name=self.game,
            field_data={"game": self.game, "ign": ign, "class": self.selected_class},
            profile_id=bound_prof_id
        )

        # 3. Notify Recruiter Review Channel with authorized API fetch fallback
        mgmt_channel_id = getattr(config, "GUILD_MANAGEMENT_CHANNEL_ID", 1556057601622544415)
        recruiter_role_id = getattr(config, "RECRUITER_ROLE_ID", 1559808903665946634)
        mgmt_channel = interaction.guild.get_channel(mgmt_channel_id) if interaction.guild else None

        if mgmt_channel is None and interaction.guild and hasattr(interaction.guild, "fetch_channel"):
            try:
                mgmt_channel = await interaction.guild.fetch_channel(mgmt_channel_id)
            except Exception as e_fetch:
                logger.warning(f"Could not fetch recruiter review channel {mgmt_channel_id}: {e_fetch}")

        delivery_success = False
        if mgmt_channel:
            try:
                review_embed = discord.Embed(
                    title=f"🌙 LUNARIS GUILD — NEW RECRUIT APPLICATION",
                    description=(
                        f"A new recruit has submitted their application!\n\n"
                        f"👤 **Applicant**: {interaction.user.mention} (`{interaction.user}`)\n"
                        f"🎮 **Game**: **{self.game}**\n"
                        f"🏷️ **IGN**: **{ign}**\n"
                        f"🧙 **Class**: {get_class_emoji_str(self.selected_class)} `{self.selected_class}`\n"
                        f"🕒 **Submitted**: <t:{int(datetime.now(timezone.utc).timestamp())}:R>"
                    ),
                    color=0xe67e22 if self.game == "RONW" else 0x3498db
                )
                review_embed.set_footer(text=f"Application ID: {app_id} • Game: {self.game}")

                review_view = LunarisRecruiterReviewView(
                    app_id=app_id,
                    applicant_id=interaction.user.id,
                    game=self.game,
                    ign=ign,
                    class_name=self.selected_class
                )

                recruiter_mention = f"<@&{recruiter_role_id}>"
                await mgmt_channel.send(content=f"🔔 {recruiter_mention} New recruit application received:", embed=review_embed, view=review_view)
                delivery_success = True
            except Exception as e_send:
                logger.error(f"Failed to dispatch application #{app_id} to management channel {mgmt_channel_id}: {e_send}")

        # 4. Accurate applicant feedback (preserving application on failure)
        if delivery_success:
            await interaction.followup.send(
                f"✅ **Application Submitted!**\n\n"
                f"Thank you, **{ign}**! Your request to join **LUNARIS ({self.game})** as a `{self.selected_class}` "
                f"has been dispatched to our recruiters (<@&{recruiter_role_id}>). You will be notified once reviewed!",
                ephemeral=True
            )
        else:
            await interaction.followup.send(
                f"⚠️ **Application Saved (ID: #{app_id})**, but automated delivery to our recruiter review channel failed "
                f"due to a Discord channel or permissions error.\n\n"
                f"Please notify a recruiter (<@&{recruiter_role_id}>) directly with your Application ID (`#{app_id}`) so an officer can review your application.",
                ephemeral=True
            )


# ==============================================================================
# RECRUITER REVIEW & 150-MEMBER ROSTER REPLACEMENT ENGINE
# ==============================================================================

class LunarisRecruiterReviewView(discord.ui.View):
    """
    Review Card View in #guild-management with [ Approve ] and [ Reject ].
    """
    def __init__(self, app_id: int = 0, applicant_id: int = 0, game: str = "RONW", ign: str = "", class_name: str = ""):
        super().__init__(timeout=None)
        self.app_id = app_id
        self.applicant_id = applicant_id
        self.game = game
        self.ign = ign
        self.class_name = class_name

    def _extract_application(self, interaction: discord.Interaction) -> Optional[dict]:
        """Dynamically parses and fetches the exact application record from the message embed."""
        try:
            if interaction.message and interaction.message.embeds:
                emb = interaction.message.embeds[0]
                footer_text = (emb.footer.text or "") if emb.footer else ""
                m = re.search(r"Application ID:\s*(\d+)", footer_text)
                if m:
                    app_id = int(m.group(1))
                    row = database.execute_query("SELECT * FROM applications WHERE id = ?", (app_id,), fetch_one=True)
                    if row:
                        return {
                            "app_id": app_id,
                            "applicant_id": int(row.get("user_id") or 0),
                            "ign": str(row.get("ign") or ""),
                            "class_name": str(row.get("current_class") or ""),
                            "game": str(row.get("game_profile_name") or "RONW")
                        }
        except Exception as e:
            logger.warning(f"Failed to extract application data in LunarisRecruiterReviewView: {e}")
        return None

    @discord.ui.button(label="Approve Application", style=discord.ButtonStyle.success, emoji="✅", custom_id="lunaris_btn_approve")
    async def approve_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_recruiter_or_officer(interaction.user):
            await interaction.response.send_message("❌ **Access Denied**: Only Recruiters or Officers can approve applications.", ephemeral=True)
            return

        app_data = self._extract_application(interaction)
        if not app_data:
            if self.app_id and self.applicant_id and self.ign:
                app_data = {
                    "app_id": self.app_id,
                    "applicant_id": self.applicant_id,
                    "ign": self.ign,
                    "class_name": self.class_name,
                    "game": self.game
                }
            else:
                await interaction.response.send_message("❌ Could not locate application record in database.", ephemeral=True)
                return

        app_id = app_data["app_id"]
        applicant_id = app_data["applicant_id"]
        ign = app_data["ign"]
        class_name = app_data["class_name"]
        game = app_data["game"]

        applicant_member = interaction.guild.get_member(applicant_id)
        if not applicant_member:
            await interaction.response.send_message("⚠️ The applicant is no longer in this Discord server.", ephemeral=True)
            return

        # Atomically claim pending status with reviewer_id and claim_token
        officer_id = 1
        try:
            raw_oid = getattr(interaction.user, "id", 1)
            officer_id = int(raw_oid) if int(raw_oid) > 0 else 1
        except Exception:
            officer_id = 1
        officer_name = str(interaction.user)

        claimed = database.claim_application_for_review(app_id, reviewer_id=officer_id, officer_name=officer_name)
        if not claimed:
            curr = database.get_application_by_id(app_id)
            c_status = curr.get("status") if curr else "unknown"
            if c_status == "reviewing":
                msg = f"⚠️ Application #{app_id} is currently being processed by another officer."
            elif c_status == "approved":
                msg = f"ℹ️ Application #{app_id} has already been approved."
            elif c_status == "rejected":
                msg = f"ℹ️ Application #{app_id} has already been rejected."
            else:
                msg = f"❌ Application #{app_id} is not in a pending state."
            for item in self.children:
                item.disabled = True
            try:
                await interaction.response.edit_message(view=self)
            except Exception:
                pass
            if not interaction.response.is_done():
                await interaction.response.send_message(msg, ephemeral=True)
            else:
                await interaction.followup.send(msg, ephemeral=True)
            return

        claim_token = claimed.get("claim_token", "")

        # Snapshot member pre-existing roles
        pre_existing_role_ids = set()
        if applicant_member and hasattr(applicant_member, "roles"):
            pre_existing_role_ids = {r.id for r in getattr(applicant_member, "roles", []) if hasattr(r, "id")}

        # -------------------------------------------------------------
        # CASE 1: ROMC (Role-Only Onboarding — Zero Google Sheet Touch)
        # -------------------------------------------------------------
        if "ROMC" in game.upper():
            if not interaction.response.is_done():
                await interaction.response.defer(ephemeral=True)
            try:
                assigned_roles = await assign_applicant_roles(
                    guild=interaction.guild,
                    member=applicant_member,
                    game=game,
                    class_name=class_name,
                    ign=ign
                )
                final_app = database.finalize_application_approval(app_id, reviewer_id=officer_id, claim_token=claim_token, officer_name=officer_name)
                if not final_app:
                    raise database.DatabaseError("Failed to finalize approval in database.")
            except Exception as e_romc:
                # Rollback any newly added roles
                for r in list(getattr(applicant_member, "roles", [])):
                    if hasattr(r, "id") and r.id not in pre_existing_role_ids:
                        try:
                            await applicant_member.remove_roles(r, reason="Rollback failed onboarding approval")
                        except Exception:
                            pass
                database.release_application_claim(app_id, reviewer_id=officer_id, claim_token=claim_token)
                logger.error(f"Failed to assign roles for ROMC app #{app_id}: {e_romc}")
                await interaction.followup.send(f"❌ Error during role assignment: {e_romc}. Newly assigned roles rolled back; application returned to pending.", ephemeral=True)
                return

            dm_result = await notify_recruit_via_dm_or_channel(
                guild=interaction.guild,
                member=applicant_member,
                game=game,
                ign=ign,
                class_name=class_name,
                interaction=interaction,
                app_id=app_id
            )

            # Update Review Card
            for item in self.children:
                item.disabled = True
            updated_embed = interaction.message.embeds[0]
            updated_embed.color = 0x2ecc71
            updated_embed.title = "🎉 APPLICATION APPROVED — LUNARIS (ROMC)"
            contact_str = "📨 Sent to member (DM)" if dm_result.get("dm_sent") else (
                "🎫 Sent in ticket" if dm_result.get("ticket_notified") else
                "⚠️ DMs closed (Notify manually)"
            )
            updated_embed.add_field(
                name="📋 Approval Summary",
                value=f"• Approved by: {interaction.user.mention}\n• Roles: {', '.join(assigned_roles) if assigned_roles else 'None'}\n• Mode: **ROMC Role-Only**\n• Member Contact: {contact_str}",
                inline=False
            )
            await interaction.message.edit(embed=updated_embed, view=self)
            await interaction.followup.send(f"✅ Successfully approved **{ign}** for ROMC (Role-Only).", ephemeral=True)
            return

        # -------------------------------------------------------------
        # CASE 2: RONW (Full Roster Lifecycle — 150 Member Check)
        # -------------------------------------------------------------
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        try:
            # ---------------------------------------------------------
            # EXISTING MEMBER SAFEGUARD (Identity Confirmation Gate)
            # ---------------------------------------------------------
            existing_match = find_existing_member_by_ign(ign)
            if existing_match.get("is_ambiguous"):
                database.release_application_claim(app_id, reviewer_id=officer_id, claim_token=claim_token)
                await interaction.followup.send(
                    f"❌ **Ambiguous Identity**: Multiple existing member records match IGN '**{ign}**'. "
                    f"Automatic approval is blocked to prevent data corruption. Application #{app_id} kept pending for officer review.",
                    ephemeral=True
                )
                return

            if existing_match.get("found") and existing_match.get("member"):
                existing_member = existing_match["member"]
                # Retain review claim while confirmation view is active to prevent race conditions
                confirm_view = ExistingMemberConfirmationView(
                    parent_review_msg=interaction.message,
                    app_id=app_id,
                    applicant_member=applicant_member,
                    game=game,
                    ign=ign,
                    class_name=class_name,
                    existing_member=existing_member,
                    officer=interaction.user,
                    claim_token=claim_token,
                    officer_id=officer_id
                )

                slot_num = existing_member.get("slot_number")
                db_row = existing_member.get("db_row")
                if slot_num is not None:
                    slot_info = f"Slot #{slot_num} (DB Row {db_row})" if db_row is not None else f"Slot #{slot_num}"
                else:
                    slot_info = "Unassigned"
                existing_did_val = str(existing_member.get("discord_id") or "").strip()
                applicant_did_val = str(getattr(applicant_member, "id", "") or "").strip()
                discord_info = f"<@{existing_did_val}> (`{existing_did_val}`)" if existing_did_val else "*(Unlinked)*"
                rebind_note = (
                    f"Replaces previous Discord link <@{existing_did_val}> (`{existing_did_val}`) with {applicant_member.mention} (`{applicant_did_val}`), and preserves existing UUID, slot, class, stats, and history."
                    if (existing_did_val and existing_did_val != applicant_did_val)
                    else f"Link this Discord account to existing member `{existing_member['id']}`. Preserves existing UUID, slot, class, stats, and history."
                )

                warn_embed = discord.Embed(
                    title="🔍 Existing SQL Member Detected — Identity Confirmation Required",
                    description=(
                        f"Applicant {applicant_member.mention} entered IGN '**{ign}**' (`{class_name}`), which matches an existing member in the production database.\n\n"
                        f"**Existing Member Record:**\n"
                        f"• **IGN**: `{existing_member['ign']}`\n"
                        f"• **UUID**: `{existing_member['id']}`\n"
                        f"• **Class / Role**: `{existing_member.get('class')}` ({existing_member.get('role')})\n"
                        f"• **Status**: `{existing_member.get('status') or 'Active'}`\n"
                        f"• **Current Discord Link**: {discord_info}\n"
                        f"• **Roster Slot**: {slot_info}\n\n"
                        f"**Incoming Applicant:**\n"
                        f"• **Discord User**: {applicant_member.mention} (`{applicant_member.id}`)\n"
                        f"• **Applicant IGN**: `{ign}`\n\n"
                        f"⚠️ **Please confirm identity before proceeding:**\n"
                        f"• **YES — Same Player**: {rebind_note} Zero duplicate Sheets or SQL rows.\n"
                        f"• **NO — Different Player**: Block duplicate creation. Application remains pending for review.\n"
                        f"• **CANCEL**: Abort with zero changes."
                    ),
                    color=0xf1c40f
                )
                await interaction.followup.send(embed=warn_embed, view=confirm_view, ephemeral=True)
                return

            occupancy = await sheets_service.get_roster_occupancy_async()
            if not occupancy.get("success"):
                database.release_application_claim(app_id, reviewer_id=officer_id, claim_token=claim_token)
                await interaction.followup.send(f"❌ Error accessing guild roster: {occupancy.get('error')}. Application returned to pending.", ephemeral=True)
                return

            # Sub-case A: Vacant capacity available (< 150 members)
            if not occupancy.get("is_full") and occupancy.get("first_empty_row"):
                target_row = occupancy["first_empty_row"]
                res = await sheets_service.add_new_roster_member_at_row_async(
                    target_row=target_row,
                    new_member_data={"ign": ign, "class": class_name},
                    officer_name=str(interaction.user)
                )
                if not res.get("success"):
                    database.release_application_claim(app_id, reviewer_id=officer_id, claim_token=claim_token)
                    await interaction.followup.send(f"❌ Error adding recruit to guild roster: {res.get('error')}. Application returned to pending.", ephemeral=True)
                    return

                try:
                    assigned_roles = await assign_applicant_roles(
                        guild=interaction.guild,
                        member=applicant_member,
                        game=game,
                        class_name=class_name,
                        ign=ign
                    )
                    final_app = database.finalize_application_approval(app_id, reviewer_id=officer_id, claim_token=claim_token, officer_name=officer_name)
                    if not final_app:
                        raise database.DatabaseError("Failed to finalize approval in database.")
                except Exception as e_ronw_roles:
                    for r in list(getattr(applicant_member, "roles", [])):
                        if hasattr(r, "id") and r.id not in pre_existing_role_ids:
                            try:
                                await applicant_member.remove_roles(r, reason="Rollback failed onboarding approval")
                            except Exception:
                                pass
                    database.release_application_claim(app_id, reviewer_id=officer_id, claim_token=claim_token)
                    await interaction.followup.send(f"❌ Error during role assignment: {e_ronw_roles}. Roles rolled back; application returned to pending.", ephemeral=True)
                    return

                # Dual-write recruit to Supabase PostgreSQL (public.members)
                try:
                    sync_member_profile_to_supabase(
                        ign=ign,
                        profile_data={"class": class_name, "role": "DPS"},
                        discord_id=str(applicant_member.id),
                        discord_name=applicant_member.name,
                        activate_member=True,
                    )
                    logger.info(f"Dual-wrote approved recruit '{ign}' ({applicant_member.id}) to Supabase.")
                except Exception as e_sup:
                    logger.warning(f"Could not dual-write recruit '{ign}' to Supabase: {e_sup}")

                try:
                    from services.roster_reconciliation import trigger_roster_sync_event
                    asyncio.create_task(trigger_roster_sync_event("applicant_approved", {"ign": ign, "class": class_name, "row": target_row}))
                except Exception as e_ev:
                    logger.debug(f"Could not trigger event-driven roster sync: {e_ev}")

                dm_result = await notify_recruit_via_dm_or_channel(
                    guild=interaction.guild,
                    member=applicant_member,
                    game=game,
                    ign=ign,
                    class_name=class_name,
                    interaction=interaction,
                    app_id=app_id
                )

                # Update Review Card
                for item in self.children:
                    item.disabled = True
                updated_embed = interaction.message.embeds[0]
                updated_embed.color = 0x2ecc71
                updated_embed.title = "🎉 APPLICATION APPROVED — LUNARIS (RONW)"
                contact_str = "📨 Sent to member (DM)" if dm_result.get("dm_sent") else (
                    "🎫 Sent in ticket" if dm_result.get("ticket_notified") else
                    "⚠️ DMs closed (Notify manually)"
                )
                updated_embed.add_field(
                    name="📋 Approval Summary",
                    value=f"• Approved by: {interaction.user.mention}\n• Roster Slot: #{target_row}\n• Roles: {', '.join(assigned_roles)}\n• Member Contact: {contact_str}",
                    inline=False
                )
                await interaction.message.edit(embed=updated_embed, view=self)
                await interaction.followup.send(f"✅ Approved **{ign}**! Added to Master Roster (Slot #{target_row}).", ephemeral=True)
                return

            # Sub-case B: Roster is FULL (150/150 Occupied) ➔ Prompt Member Replacement
            # Release claim back to pending so that it can be locked upon confirmation or retried
            database.release_application_claim(app_id, reviewer_id=officer_id, claim_token=claim_token)
            selector_view = RosterReplacementSelectorView(
                parent_review_msg=interaction.message,
                app_id=app_id,
                applicant_member=applicant_member,
                game=game,
                new_ign=ign,
                new_class=class_name,
                occupancy=occupancy
            )
            warn_embed = discord.Embed(
                title="⚠️ Master Roster Maximum Capacity Reached (150/150)",
                description=(
                    f"The **LUNARIS Master Roster** is currently at maximum capacity (**150/150 members**).\n\n"
                    f"To approve **{ign}** (`{class_name}`), you must select an existing member to **remove and replace**.\n\n"
                    f"• **Option 1**: Select an active Discord member from the `@UserSelect` menu below.\n"
                    f"• **Option 2**: If the departed member already left Discord, click **Type Name Manually**."
                ),
                color=0xf39c12
            )
            await interaction.followup.send(embed=warn_embed, view=selector_view, ephemeral=True)
        except Exception as e_ronw:
            database.release_application_claim(app_id, reviewer_id=officer_id, claim_token=claim_token)
            logger.error(f"Error during RONW onboarding for app #{app_id}: {e_ronw}")
            await interaction.followup.send(f"❌ Error during approval: {e_ronw}. Application returned to pending.", ephemeral=True)

    @discord.ui.button(label="Reject Application", style=discord.ButtonStyle.danger, emoji="❌", custom_id="lunaris_btn_reject")
    async def reject_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_recruiter_or_officer(interaction.user):
            await interaction.response.send_message("❌ **Access Denied**: Only Recruiters or Officers can reject applications.", ephemeral=True)
            return

        app_data = self._extract_application(interaction)
        app_id = app_data["app_id"] if app_data else self.app_id
        if not app_id:
            await interaction.response.send_message("❌ Could not locate application record in database.", ephemeral=True)
            return

        officer_id = 1
        try:
            raw_oid = getattr(interaction.user, "id", 1)
            officer_id = int(raw_oid) if int(raw_oid) > 0 else 1
        except Exception:
            officer_id = 1

        rejected = database.reject_application_by_id(app_id, reviewer_id=officer_id, rejected_by=str(interaction.user))
        if not rejected:
            curr = database.get_application_by_id(app_id)
            c_status = curr.get("status") if curr else "unknown"
            if c_status == "approved":
                msg = f"ℹ️ Application #{app_id} has already been approved."
            elif c_status == "rejected":
                msg = f"ℹ️ Application #{app_id} has already been rejected."
            elif c_status == "reviewing":
                msg = f"⚠️ Application #{app_id} is currently being processed by another officer."
            else:
                msg = f"❌ Application #{app_id} is no longer pending."
            await interaction.response.send_message(msg, ephemeral=True)
            return

        for item in self.children:
            item.disabled = True

        updated_embed = interaction.message.embeds[0]
        updated_embed.color = 0x95a5a6
        updated_embed.title = "❌ APPLICATION REJECTED"
        updated_embed.add_field(name="Decision", value=f"Rejected by {interaction.user.mention}", inline=False)
        await interaction.response.edit_message(embed=updated_embed, view=self)


# ==============================================================================
# EXISTING MEMBER IDENTITY CONFIRMATION VIEW (SAFEGUARD AGAINST DUPLICATES)
# ==============================================================================

class ExistingMemberConfirmationView(discord.ui.View):
    """
    Authorized officer confirmation view presented when an applicant's IGN matches
    an existing member record in the production SQL database.

    Guards against:
    1. Duplicate Google Sheets and SQL row allocation.
    2. Overwriting or merging without identity verification.
    3. Conflicting Discord ID takeovers.
    4. Concurrency race conditions (holds review claim until resolved or timed out).
    """
    def __init__(
        self,
        parent_review_msg: discord.Message,
        app_id: int,
        applicant_member: discord.Member,
        game: str,
        ign: str,
        class_name: str,
        existing_member: Dict[str, Any],
        officer: discord.User,
        claim_token: Optional[str] = None,
        officer_id: Optional[int] = None
    ):
        super().__init__(timeout=300)
        self.parent_review_msg = parent_review_msg
        self.app_id = app_id
        self.applicant_member = applicant_member
        self.game = game
        self.ign = ign
        self.class_name = class_name
        self.existing_member = existing_member
        self.officer = officer
        self.claim_token = claim_token
        self.officer_id = officer_id or getattr(officer, "id", 0)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_recruiter_or_officer(interaction.user):
            await interaction.response.send_message(
                "❌ **Access Denied**: Only Recruiters or Officers can confirm this action.",
                ephemeral=True
            )
            return False
        if self.officer_id and interaction.user.id != self.officer_id:
            await interaction.response.send_message(
                "❌ **Action Reserved**: This confirmation view is bound to the reviewing officer who initiated it.",
                ephemeral=True
            )
            return False
        return True

    async def on_timeout(self):
        """Release the review claim back to pending on timeout."""
        if self.claim_token and self.officer_id:
            try:
                released = database.release_application_claim(
                    self.app_id, reviewer_id=self.officer_id, claim_token=self.claim_token
                )
                if released:
                    logger.info(f"Released application claim on timeout for app #{self.app_id}")
            except Exception as e:
                logger.warning(f"Failed to release claim on timeout for app #{self.app_id}: {e}")

    @discord.ui.button(label="YES — Same Player", style=discord.ButtonStyle.success, emoji="✅", custom_id="lunaris_confirm_same_player")
    async def confirm_same_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        officer_id = self.officer_id or getattr(interaction.user, "id", 1)
        officer_name = str(interaction.user)

        # 1. Concurrency check at write boundary: verify active claim is still held
        curr_app = database.get_application_by_id(self.app_id)
        if not curr_app or curr_app.get("status") != "reviewing" or (self.claim_token and curr_app.get("claim_token") != self.claim_token):
            for item in self.children:
                item.disabled = True
            try:
                await interaction.edit_original_response(view=self)
            except Exception:
                pass
            c_status = curr_app.get("status") if curr_app else "unknown"
            await interaction.followup.send(
                f"⚠️ Application #{self.app_id} is no longer locked under your review (status: {c_status}). Action aborted.",
                ephemeral=True
            )
            return

        claim_token = self.claim_token or curr_app.get("claim_token", "")

        # 2. Bind strictly to applicant Discord user ID stored in application
        stored_user_id = str(curr_app.get("user_id") or "").strip()
        applicant_did = str(getattr(self.applicant_member, "id", "")).strip()
        if not stored_user_id or stored_user_id != applicant_did:
            if claim_token:
                database.release_application_claim(self.app_id, reviewer_id=officer_id, claim_token=claim_token)
            await interaction.followup.send(
                f"❌ **Applicant Verification Mismatch**: Stored application Discord user ID (`{stored_user_id}`) does not match interacting applicant ID (`{applicant_did}`). Action aborted.",
                ephemeral=True
            )
            return

        # Snapshot member roles for safe rollback of newly added roles only
        pre_existing_role_ids = set()
        if self.applicant_member and hasattr(self.applicant_member, "roles"):
            pre_existing_role_ids = {r.id for r in getattr(self.applicant_member, "roles", []) if hasattr(r, "id")}

        # 3. Check if applicant Discord ID is already linked to a DIFFERENT member UUID
        from services.supabase_service import get_member_by_discord_id
        existing_for_user = get_member_by_discord_id(applicant_did)
        if existing_for_user and str(existing_for_user.get("id")) != str(self.existing_member.get("id")):
            if claim_token:
                database.release_application_claim(self.app_id, reviewer_id=officer_id, claim_token=claim_token)
            await interaction.followup.send(
                f"❌ **Identity Conflict Blocked**: Applicant {self.applicant_member.mention} is already linked to another member '{existing_for_user.get('ign')}' ({existing_for_user.get('id')}). "
                f"Cannot link to '{self.ign}'. Application #{self.app_id} returned to pending for officer review.",
                ephemeral=True
            )
            return

        # 4. Atomic database linking (explicit officer confirmation permits replacing prior Discord ID and reactivating Inactive members)
        existing_did_clean = str(self.existing_member.get("discord_id") or "").strip()
        needs_rebind = bool(existing_did_clean and existing_did_clean != applicant_did)
        existing_status_clean = str(self.existing_member.get("status") or "").strip().lower()
        needs_reactivate = existing_status_clean in ("inactive", "retired")

        link_kwargs: Dict[str, Any] = {
            "member_id": self.existing_member["id"],
            "discord_id": applicant_did,
            "discord_name": self.applicant_member.name,
            "guild_id": self.existing_member.get("guild_id"),
        }
        if needs_rebind:
            link_kwargs["allow_rebind"] = True
        if needs_reactivate:
            link_kwargs["reactivate_status"] = "Active"

        link_res = link_existing_member_discord_id_sql(**link_kwargs)
        if not link_res.get("success"):
            if claim_token:
                database.release_application_claim(self.app_id, reviewer_id=officer_id, claim_token=claim_token)
            err_msg = link_res.get("error", "Failed to update member discord_id in database")
            await interaction.followup.send(
                f"❌ **Identity Linking Failed**: {err_msg}. Application #{self.app_id} returned to pending. Zero changes committed.",
                ephemeral=True
            )
            return

        target_ign_for_map = str(self.existing_member.get("ign") or self.ign).strip()
        if applicant_did.isdigit() and target_ign_for_map:
            try:
                database.set_setting(f"user_ign_map_{applicant_did}", target_ign_for_map)
            except Exception as map_err:
                logger.debug(f"Non-fatal user_ign_map setting warning for {applicant_did}: {map_err}")

        if needs_reactivate or self.existing_member.get("slot_number") is None:
            try:
                from services.supabase_service import assign_roster_slot_sql
                slot_res = assign_roster_slot_sql(
                    self.existing_member.get("guild_id"),
                    str(self.existing_member["id"]),
                )
                if isinstance(slot_res, dict) and slot_res.get("success"):
                    if slot_res.get("slot_number") is not None:
                        self.existing_member["slot_number"] = slot_res.get("slot_number")
                    if slot_res.get("sheet_row") is not None:
                        self.existing_member["db_row"] = slot_res.get("sheet_row")
            except Exception as slot_err:
                logger.warning(f"Non-fatal slot allocation warning for '{target_ign_for_map}': {slot_err}")

        # If rebinding from an old Discord ID, migrate local SQLite caches & deprovision old Discord account roles if still in server
        if needs_rebind and existing_did_clean.isdigit() and applicant_did.isdigit():
            old_uid_int = int(existing_did_clean)
            new_uid_int = int(applicant_did)
            target_ign_str = self.existing_member.get("ign") or self.ign
            try:
                database.execute_query(
                    "UPDATE auction_requests SET user_id = ? WHERE (user_id = ? OR LOWER(TRIM(ign)) = LOWER(TRIM(?))) AND status = 'Pending'",
                    (new_uid_int, old_uid_int, target_ign_str),
                    commit=True,
                )
                existing_new_prof = database.execute_query(
                    "SELECT user_id FROM member_profiles WHERE user_id = ?",
                    (new_uid_int,),
                    fetch_one=True,
                )
                if not existing_new_prof:
                    database.execute_query(
                        "UPDATE member_profiles SET user_id = ? WHERE user_id = ? AND LOWER(TRIM(ign)) = LOWER(TRIM(?))",
                        (new_uid_int, old_uid_int, target_ign_str),
                        commit=True,
                    )
            except Exception as sq_rebind_err:
                logger.warning(f"Non-fatal SQLite migration warning while rebinding '{target_ign_str}' ({old_uid_int} -> {new_uid_int}): {sq_rebind_err}")

            if interaction.guild:
                try:
                    old_discord_member = interaction.guild.get_member(old_uid_int)
                    bot_top_role = getattr(getattr(interaction.guild, "me", None), "top_role", None)
                    if (
                        old_discord_member
                        and old_discord_member.id != new_uid_int
                        and not is_recruiter_or_officer(old_discord_member)
                    ):
                        roles_to_strip = [
                            r for r in getattr(old_discord_member, "roles", [])
                            if getattr(r, "name", "") != "@everyone"
                            and (bot_top_role is None or r < bot_top_role)
                        ]
                        if roles_to_strip:
                            await old_discord_member.remove_roles(
                                *roles_to_strip,
                                reason=f"Discord identity migrated to {new_uid_int} by {officer_name}",
                            )
                except Exception as old_role_err:
                    logger.warning(f"Non-fatal role strip warning for old Discord account {old_uid_int}: {old_role_err}")

        # 5. Assign applicant roles safely (decoupled: failure preserves SQL link, partial completion recorded)
        target_class = self.existing_member.get("class") or self.class_name
        target_ign = self.existing_member.get("ign") or self.ign
        assigned_roles = []
        try:
            assigned_roles = await assign_applicant_roles(
                guild=interaction.guild,
                member=self.applicant_member,
                game=self.game,
                class_name=target_class,
                ign=target_ign
            )
            final_app = database.finalize_application_approval(
                self.app_id,
                reviewer_id=officer_id,
                claim_token=claim_token,
                officer_name=officer_name
            )
            if not final_app:
                raise database.DatabaseError("Failed to finalize approval in database.")
        except Exception as e_roles:
            logger.error(f"Role assignment or approval finalization failed for app #{self.app_id}: {e_roles}")
            # Roll back only newly assigned roles, leaving pre-existing roles untouched
            for r in list(getattr(self.applicant_member, "roles", [])):
                if hasattr(r, "id") and r.id not in pre_existing_role_ids:
                    try:
                        await self.applicant_member.remove_roles(r, reason="Rollback failed onboarding approval")
                    except Exception:
                        pass

            # Record partial completion in officer notes
            try:
                database.update_officer_notes(
                    self.app_id,
                    f"[PARTIAL ONBOARDING] SQL member {self.existing_member['id']} linked to Discord {applicant_did}. Discord role assignment failed: {e_roles}. Safe for idempotent retry."
                )
            except Exception:
                pass

            # Release application claim back to pending for safe retry
            if claim_token:
                database.release_application_claim(self.app_id, reviewer_id=officer_id, claim_token=claim_token)

            await interaction.followup.send(
                f"⚠️ **Partial Onboarding Completion**: SQL member **{target_ign}** ({self.existing_member['id']}) was successfully linked to Discord account {self.applicant_member.mention}.\n"
                f"However, Discord role assignment or approval finalization failed: `{e_roles}`.\n"
                f"• The SQL identity link was **preserved**.\n"
                f"• Pre-existing roles were not modified.\n"
                f"• Application #{self.app_id} was returned to **Pending** for safe idempotent retry.",
                ephemeral=True
            )
            return

        try:
            from services.roster_reconciliation import trigger_roster_sync_event
            asyncio.create_task(
                trigger_roster_sync_event(
                    "existing_member_linked",
                    {"ign": target_ign, "member_id": str(self.existing_member["id"])},
                )
            )
        except Exception as e_ev:
            logger.debug(f"Could not trigger event-driven roster sync: {e_ev}")

        # 6. Notify recruit via DM or channel
        dm_result = await notify_recruit_via_dm_or_channel(
            guild=interaction.guild,
            member=self.applicant_member,
            game=self.game,
            ign=target_ign,
            class_name=target_class,
            interaction=interaction,
            app_id=self.app_id
        )

        # 7. Update Parent Review Card
        slot_num = self.existing_member.get("slot_number")
        db_row = self.existing_member.get("db_row")
        if slot_num is not None:
            slot_info = f"Slot #{slot_num} (DB Row {db_row})" if db_row is not None else f"Slot #{slot_num}"
        else:
            slot_info = "Preserved"

        try:
            if self.parent_review_msg and self.parent_review_msg.embeds:
                updated_embed = self.parent_review_msg.embeds[0]
                updated_embed.color = 0x2ecc71
                updated_embed.title = "🎉 APPLICATION APPROVED — LUNARIS (EXISTING MEMBER LINKED)"
                contact_str = "📨 Sent to member (DM)" if dm_result.get("dm_sent") else (
                    "🎫 Sent in ticket" if dm_result.get("ticket_notified") else
                    "⚠️ DMs closed (Notify manually)"
                )
                updated_embed.add_field(
                    name="📋 Approval Summary",
                    value=(
                        f"• Approved by: {interaction.user.mention}\n"
                        f"• Existing Member: **{target_ign}** (UUID: `{self.existing_member['id']}`)\n"
                        f"• Linked Discord: {self.applicant_member.mention}\n"
                        f"• Roster Slot: {slot_info}\n"
                        f"• Roles: {', '.join(assigned_roles) if assigned_roles else 'None'}\n"
                        f"• Member Contact: {contact_str}"
                    ),
                    inline=False
                )
                parent_view = discord.ui.View.from_message(self.parent_review_msg)
                if parent_view:
                    for child in parent_view.children:
                        child.disabled = True
                    await self.parent_review_msg.edit(embed=updated_embed, view=parent_view)
                else:
                    await self.parent_review_msg.edit(embed=updated_embed)
        except Exception as e_card:
            logger.warning(f"Could not update parent review card for app #{self.app_id}: {e_card}")

        for item in self.children:
            item.disabled = True
        try:
            await interaction.edit_original_response(view=self)
        except Exception:
            pass

        self.stop()
        await interaction.followup.send(
            f"✅ **Identity Confirmed & Linked**: Successfully linked Discord account {self.applicant_member.mention} to existing member **{target_ign}** (UUID: `{self.existing_member['id']}`).\n"
            f"• Roster Slot: {slot_info}\n"
            f"• Preserved existing UUID, roster slot, class, scores, and attendance history.\n"
            f"• Zero duplicate Google Sheets rows or SQL member records created.",
            ephemeral=True
        )

    @discord.ui.button(label="NO — Different Player", style=discord.ButtonStyle.danger, emoji="⛔", custom_id="lunaris_confirm_diff_player")
    async def confirm_diff_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.claim_token and self.officer_id:
            try:
                database.release_application_claim(self.app_id, reviewer_id=self.officer_id, claim_token=self.claim_token)
            except Exception as e:
                logger.warning(f"Failed to release claim in confirm_diff_btn for app #{self.app_id}: {e}")

        for item in self.children:
            item.disabled = True
        try:
            await interaction.response.edit_message(view=self)
        except Exception:
            pass

        self.stop()
        await interaction.followup.send(
            f"⛔ **Duplicate Creation Blocked**: Applicant {self.applicant_member.mention} entered IGN '**{self.ign}**', which matches existing member record `{self.existing_member['id']}`, but was designated as a **different player**.\n\n"
            f"Application #{self.app_id} remains in **Pending** status for manual review and resolution by leadership.\n"
            f"Zero duplicate records created.",
            ephemeral=True
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="↩️", custom_id="lunaris_confirm_cancel")
    async def cancel_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.claim_token and self.officer_id:
            try:
                database.release_application_claim(self.app_id, reviewer_id=self.officer_id, claim_token=self.claim_token)
            except Exception as e:
                logger.warning(f"Failed to release claim in cancel_btn for app #{self.app_id}: {e}")

        for item in self.children:
            item.disabled = True
        try:
            await interaction.response.edit_message(view=self)
        except Exception:
            pass

        self.stop()
        await interaction.followup.send(
            f"↩️ Approval confirmation cancelled for application #{self.app_id}. Application remains in **Pending** status with zero changes made.",
            ephemeral=True
        )

# ==============================================================================
# DISPLACED MEMBER SELECTION (STRICT IDENTITY RESOLUTION & MODAL)
# ==============================================================================

def resolve_displaced_member_from_user(
    selected_user: discord.Member,
    occupancy_members: List[dict]
) -> Tuple[Optional[dict], Optional[str]]:
    """
    Authoritative, strict resolution from a selected Discord User to an active roster member.
    Enforces:
    1. Verified Discord ID resolution (SQLite profiles, approved applications, Supabase).
    2. Exact, unambiguous IGN match on active roster (no substrings, no fuzzy matching on Discord users).
    3. Conflicting Discord ID detection (if an active roster member has a different recorded Discord ID,
       they cannot be displaced by an unrelated Discord user).
    Returns (matched_member_dict, error_message).
    """
    user_id = getattr(selected_user, "id", None)
    if not user_id:
        return None, "Invalid Discord user selection: missing user ID."

    # Index active occupancy members by normalized IGN
    occupancy_by_ign = {m["ign"].lower().strip(): m for m in occupancy_members if m.get("ign")}

    # 1. Authoritative resolution via SQLite member_profiles
    try:
        profile = database.get_member_profile(user_id)
        if profile and profile.get("ign"):
            p_ign = profile["ign"].lower().strip()
            if p_ign in occupancy_by_ign:
                return occupancy_by_ign[p_ign], None
    except Exception as e_prof:
        logger.debug(f"Error checking profile for {user_id}: {e_prof}")

    # 2. Authoritative resolution via SQLite applications (approved)
    try:
        app_row = database.execute_query(
            "SELECT ign FROM applications WHERE user_id = ? AND status = 'approved' ORDER BY id DESC LIMIT 1",
            (user_id,),
            fetch_one=True
        )
        if app_row and isinstance(app_row, dict) and app_row.get("ign"):
            a_ign = str(app_row["ign"]).lower().strip()
            if a_ign in occupancy_by_ign:
                return occupancy_by_ign[a_ign], None
    except Exception as e_app:
        logger.debug(f"Error checking application for {user_id}: {e_app}")

    # 3. Authoritative resolution via Supabase public.members
    try:
        p_conn = None
        try:
            p_conn = get_pg_connection()
            p_cur = p_conn.cursor()
            p_cur.execute(
                "SELECT ign FROM public.members WHERE discord_id = %s AND status = 'Active' LIMIT 1;",
                (str(user_id),)
            )
            r_sb = p_cur.fetchone()
            if r_sb and r_sb[0]:
                s_ign = str(r_sb[0]).lower().strip()
                if s_ign in occupancy_by_ign:
                    return occupancy_by_ign[s_ign], None
            p_cur.close()
        finally:
            if p_conn:
                p_conn.close()
    except Exception as e_sb:
        logger.debug(f"Error checking Supabase for {user_id}: {e_sb}")

    # 4. Strict exact full-string match on display_name or username (NO substrings)
    user_nick = selected_user.display_name.lower().strip()
    user_name = selected_user.name.lower().strip()

    candidate = occupancy_by_ign.get(user_nick) or occupancy_by_ign.get(user_name)
    if candidate:
        cand_ign = candidate["ign"]
        conflicting_uid = None

        # Cross-identity safeguard: Check if candidate roster member is registered to a DIFFERENT Discord ID!
        try:
            app_other = database.execute_query(
                "SELECT user_id FROM applications WHERE LOWER(TRIM(ign)) = LOWER(TRIM(?)) AND status = 'approved' ORDER BY id DESC LIMIT 1",
                (cand_ign,),
                fetch_one=True
            )
            if app_other and app_other.get("user_id"):
                raw_other_uid = int(app_other["user_id"])
                if raw_other_uid != user_id:
                    conflicting_uid = raw_other_uid
        except Exception:
            pass

        if not conflicting_uid:
            try:
                prof_other = database.execute_query(
                    "SELECT user_id FROM member_profiles WHERE LOWER(TRIM(ign)) = LOWER(TRIM(?)) LIMIT 1",
                    (cand_ign,),
                    fetch_one=True
                )
                if prof_other and prof_other.get("user_id"):
                    raw_prof_uid = int(prof_other["user_id"])
                    if raw_prof_uid != user_id:
                        conflicting_uid = raw_prof_uid
            except Exception:
                pass

        if not conflicting_uid:
            try:
                p_conn = None
                try:
                    p_conn = get_pg_connection()
                    p_cur = p_conn.cursor()
                    p_cur.execute(
                        "SELECT discord_id FROM public.members WHERE LOWER(TRIM(ign)) = LOWER(TRIM(%s)) AND discord_id IS NOT NULL LIMIT 1;",
                        (cand_ign,)
                    )
                    r_sb_c = p_cur.fetchone()
                    if r_sb_c and r_sb_c[0]:
                        raw_sb_uid = str(r_sb_c[0]).strip()
                        if raw_sb_uid.isdigit() and int(raw_sb_uid) != user_id:
                            conflicting_uid = int(raw_sb_uid)
                    p_cur.close()
                finally:
                    if p_conn:
                        p_conn.close()
            except Exception:
                pass

        if conflicting_uid:
            return None, (
                f"❌ **Identity Conflict**: Roster member **'{cand_ign}'** (Row #{candidate['row']}) is registered "
                f"to a different Discord account (<@{conflicting_uid}>). Selected user {selected_user.mention} cannot displace this row."
            )

        return candidate, None

    # Substring matching and fuzzy matching on Discord users are strictly prohibited
    return None, (
        f"❌ Could not find an active roster entry verified for {selected_user.mention} "
        f"(Account: `{selected_user}`, Display Name: `{selected_user.display_name}`).\n\n"
        f"• If this member has already left Discord or their Discord ID is unlinked, please use the **Type Name Manually** button below."
    )


class DisplacedUserSelect(discord.ui.UserSelect):
    """Native Discord UserSelect component to choose member to displace with strict identity validation."""
    def __init__(self):
        super().__init__(placeholder="Select active Discord member to replace...", min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction):
        selected_user: discord.Member = self.values[0]
        view: RosterReplacementSelectorView = self.view

        # Strict Authoritative Discord ID -> Active Roster Member resolution
        matched_member, err_msg = resolve_displaced_member_from_user(selected_user, view.occupancy.get("members", []))
        if not matched_member:
            await interaction.response.send_message(
                err_msg or (
                    f"❌ Could not find a roster entry matching {selected_user.mention} (Display Name: `{selected_user.display_name}`). "
                    f"Please use the **Type Name Manually** button."
                ),
                ephemeral=True
            )
            return

        # Show Anti-Misclick Double Confirmation Card
        confirm_view = AntiMisclickConfirmationView(
            parent_review_msg=view.parent_review_msg,
            app_id=view.app_id,
            applicant_member=view.applicant_member,
            game=view.game,
            new_ign=view.new_ign,
            new_class=view.new_class,
            displaced_ign=matched_member["ign"],
            displaced_row=matched_member["row"],
            displaced_class=matched_member.get("class", "Unknown"),
            displaced_member_obj=selected_user,
            selector_view=view,
            displaced_discord_id=selected_user.id
        )
        embed = confirm_view.build_confirmation_embed()
        await interaction.response.edit_message(embed=embed, view=confirm_view)


class RosterReplacementSelectorView(discord.ui.View):
    """View presenting @UserSelect and Manual Input for displaced member."""
    def __init__(
        self,
        parent_review_msg: discord.Message,
        app_id: int,
        applicant_member: discord.Member,
        game: str,
        new_ign: str,
        new_class: str,
        occupancy: dict
    ):
        super().__init__(timeout=300)
        self.parent_review_msg = parent_review_msg
        self.app_id = app_id
        self.applicant_member = applicant_member
        self.game = game
        self.new_ign = new_ign
        self.new_class = new_class
        self.occupancy = occupancy

        self.add_item(DisplacedUserSelect())

    @discord.ui.button(
        label="Type Name Manually (Member Left Discord)",
        style=discord.ButtonStyle.secondary,
        emoji="✏️",
        row=1
    )
    async def manual_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        modal = ManualDisplacedMemberModal(selector_view=self)
        await interaction.response.send_modal(modal)

    @discord.ui.button(label="Cancel Approval", style=discord.ButtonStyle.danger, emoji="❌", row=1)
    async def cancel_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="❌ Member replacement cancelled. No changes were made.", embed=None, view=None)


class ManualDisplacedMemberModal(discord.ui.Modal):
    """Modal for manual text entry when a member already left Discord."""
    ign_input = discord.ui.TextInput(
        label="Displaced Member's IGN",
        placeholder="Enter name (typos tolerated, e.g. Koreanimport)",
        min_length=2,
        max_length=30,
        required=True
    )

    def __init__(self, selector_view: RosterReplacementSelectorView):
        super().__init__(title="Search Member to Replace")
        self.selector_view = selector_view

    async def on_submit(self, interaction: discord.Interaction):
        query = self.ign_input.value.strip()
        matches = await sheets_service.fuzzy_match_roster_member_async(query)

        if not matches:
            await interaction.response.send_message(
                f"❌ No roster member found matching **'{query}'**. Please check spelling.",
                ephemeral=True
            )
            return

        # If high-confidence single match (exact or >= 0.85 score)
        if len(matches) == 1 or matches[0]["score"] >= 0.90:
            target = matches[0]
            confirm_view = AntiMisclickConfirmationView(
                parent_review_msg=self.selector_view.parent_review_msg,
                app_id=self.selector_view.app_id,
                applicant_member=self.selector_view.applicant_member,
                game=self.selector_view.game,
                new_ign=self.selector_view.new_ign,
                new_class=self.selector_view.new_class,
                displaced_ign=target["ign"],
                displaced_row=target["row"],
                displaced_class=target.get("class", "Unknown"),
                displaced_member_obj=None,
                selector_view=self.selector_view
            )
            embed = confirm_view.build_confirmation_embed()
            await interaction.response.edit_message(embed=embed, view=confirm_view)
        else:
            # Present fuzzy candidate selector view
            cand_view = FuzzyCandidateSelectorView(
                candidates=matches,
                selector_view=self.selector_view
            )
            cand_embed = discord.Embed(
                title="🔍 Close Matches Found — Pick Intended Member",
                description=f"Multiple potential roster matches found for **'{query}'**. Click the intended member:",
                color=0xf39c12
            )
            for idx, c in enumerate(matches, 1):
                cand_embed.add_field(
                    name=f"Candidate #{idx}: {c['ign']}",
                    value=f"• Row: `{c['row']}`\n• Class: `{c.get('class', 'Unknown')}`\n• Match Score: `{int(c['score']*100)}%`",
                    inline=True
                )
            await interaction.response.edit_message(embed=cand_embed, view=cand_view)


class FuzzyCandidateSelectorView(discord.ui.View):
    """Presents top 3 candidate buttons for misspelled names."""
    def __init__(self, candidates: List[dict], selector_view: RosterReplacementSelectorView):
        super().__init__(timeout=180)
        self.selector_view = selector_view
        for idx, c in enumerate(candidates[:3], 1):
            cls_name = c.get("class", "")
            btn = discord.ui.Button(
                label=f"#{idx} {c['ign']} (Row {c['row']})",
                style=discord.ButtonStyle.primary,
                emoji=get_class_partial_emoji(cls_name) or "🧙",
                custom_id=f"cand_select_{idx}"
            )
            btn.callback = self.make_callback(c)
            self.add_item(btn)

        back_btn = discord.ui.Button(label="↩️ Back", style=discord.ButtonStyle.secondary, row=1)
        back_btn.callback = self.back_callback
        self.add_item(back_btn)

    def make_callback(self, candidate: dict):
        async def callback(interaction: discord.Interaction):
            confirm_view = AntiMisclickConfirmationView(
                parent_review_msg=self.selector_view.parent_review_msg,
                app_id=self.selector_view.app_id,
                applicant_member=self.selector_view.applicant_member,
                game=self.selector_view.game,
                new_ign=self.selector_view.new_ign,
                new_class=self.selector_view.new_class,
                displaced_ign=candidate["ign"],
                displaced_row=candidate["row"],
                displaced_class=candidate.get("class", "Unknown"),
                displaced_member_obj=None,
                selector_view=self.selector_view
            )
            embed = confirm_view.build_confirmation_embed()
            await interaction.response.edit_message(embed=embed, view=confirm_view)
        return callback

    async def back_callback(self, interaction: discord.Interaction):
        warn_embed = discord.Embed(
            title="⚠️ Master Roster Maximum Capacity Reached (150/150)",
            description="Select a member to remove and replace:",
            color=0xf39c12
        )
        await interaction.response.edit_message(embed=warn_embed, view=self.selector_view)


# ==============================================================================
# ANTI-MISCLICK DOUBLE CONFIRMATION VIEW
# ==============================================================================

class AntiMisclickConfirmationView(discord.ui.View):
    """
    Mandatory two-step double confirmation screen.
    Eliminates misclicks by forcing an explicit review of who is displaced vs who is added.
    """
    def __init__(
        self,
        parent_review_msg: discord.Message,
        app_id: int,
        applicant_member: discord.Member,
        game: str,
        new_ign: str,
        new_class: str,
        displaced_ign: str,
        displaced_row: int,
        displaced_class: str,
        displaced_member_obj: Optional[discord.Member],
        selector_view: RosterReplacementSelectorView,
        displaced_discord_id: Optional[int] = None
    ):
        super().__init__(timeout=300)
        self.parent_review_msg = parent_review_msg
        self.app_id = app_id
        self.applicant_member = applicant_member
        self.game = game
        self.new_ign = new_ign
        self.new_class = new_class
        self.displaced_ign = displaced_ign
        self.displaced_row = displaced_row
        self.displaced_class = displaced_class
        self.displaced_member_obj = displaced_member_obj
        self.selector_view = selector_view
        self.displaced_discord_id = displaced_discord_id

    def build_confirmation_embed(self) -> discord.Embed:
        disc_mention = self.displaced_member_obj.mention if self.displaced_member_obj else "*(Member already left server / Unlinked)*"
        disc_id_str = f"`{self.displaced_discord_id}`" if self.displaced_discord_id else (
            f"`{self.displaced_member_obj.id}`" if self.displaced_member_obj else "*(None)*"
        )
        embed = discord.Embed(
            title="🚨 CRITICAL CONFIRMATION: Replace Roster Member?",
            description=(
                "Please verify the details below before proceeding. **This action will update the Master Roster.**\n\n"
                f"### 🔴 MEMBER TO BE REMOVED:\n"
                f"• **IGN**: **{self.displaced_ign}**\n"
                f"• **Roster position**: Row `{self.displaced_row}`\n"
                f"• **Current Class**: {get_class_emoji_str(self.displaced_class)} `{self.displaced_class}`\n"
                f"• **Discord Account**: {disc_mention}\n"
                f"• **Verified Discord ID**: {disc_id_str}\n\n"
                f"**🛡️ Operational Safety Actions**:\n"
                f"1. Archive the supported member fields before replacement. Stop if the archive fails.\n"
                f"2. Old stats & gear rating wiped to prevent ghost stats.\n"
                f"3. Displaced member cleared from GL Lineups & Auction bids.\n"
                f"4. Discord role demoted to `@Visitor`.\n\n"
                f"### 🟢 NEW RECRUIT TO BE ADDED:\n"
                f"• **IGN**: **{self.new_ign}**\n"
                f"• **Discord**: {self.applicant_member.mention} (ID: `{self.applicant_member.id}`)\n"
                f"• **Class**: {get_class_emoji_str(self.new_class)} `{self.new_class}`\n"
                f"• **Game**: **{self.game}**"
            ),
            color=0xe74c3c
        )
        embed.set_footer(text="Click 'Yes, Confirm' to execute, or 'No' to choose a different member.")
        return embed

    @discord.ui.button(
        label="Yes, Confirm & Replace Member",
        style=discord.ButtonStyle.danger,
        emoji="🚨",
        row=0
    )
    async def confirm_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)

        officer_id = 1
        try:
            raw_oid = getattr(interaction.user, "id", 1)
            officer_id = int(raw_oid) if int(raw_oid) > 0 else 1
        except Exception:
            officer_id = 1
        officer_name = str(interaction.user)

        # 0. Atomically claim review before executing any Sheets or Discord side-effects
        claimed = database.claim_application_for_review(self.app_id, reviewer_id=officer_id, officer_name=officer_name)
        if not claimed:
            curr = database.get_application_by_id(self.app_id)
            c_status = curr.get("status") if curr else "unknown"
            if c_status == "reviewing":
                msg = f"⚠️ Application #{self.app_id} is currently being processed by another officer."
            elif c_status == "approved":
                msg = (
                    f"ℹ️ **Replacement Already Completed**: Application #{self.app_id} for **{self.new_ign}** "
                    f"has already been approved and finalized in the Master Roster (Slot #{self.displaced_row}). "
                    f"No duplicate replacement was executed."
                )
            elif c_status == "rejected":
                msg = f"ℹ️ Application #{self.app_id} has already been rejected."
            else:
                msg = f"❌ Application #{self.app_id} is no longer pending."

            for item in self.children:
                item.disabled = True
            try:
                await interaction.edit_original_response(view=self)
            except Exception:
                pass
            await interaction.followup.send(msg, ephemeral=True)
            return

        claim_token = claimed.get("claim_token", "")

        # Pre-replacement concurrency safety check: Verify Sheet Row still contains displaced_ign
        try:
            curr_occ = await sheets_service.get_roster_occupancy_async()
            curr_members = {m["row"]: m["ign"].lower().strip() for m in curr_occ.get("members", [])}
            curr_ign_at_row = curr_members.get(self.displaced_row)
            if curr_ign_at_row and curr_ign_at_row != self.displaced_ign.lower().strip():
                msg_conflict = (
                    f"❌ **Concurrent Modification Detected**: Row #{self.displaced_row} in Master Roster currently "
                    f"contains **'{curr_ign_at_row}'**, not expected **'{self.displaced_ign}'**. Replacement aborted."
                )
                logger.warning(msg_conflict)
                database.release_application_claim(self.app_id, reviewer_id=officer_id, claim_token=claim_token)
                await interaction.edit_original_response(content=msg_conflict, embed=None, view=None)
                return
        except Exception as e_pre_check:
            logger.warning(f"Pre-replacement concurrency check warning: {e_pre_check}")

        # Snapshot pre-existing roles
        pre_existing_role_ids = set()
        if self.applicant_member and hasattr(self.applicant_member, "roles"):
            pre_existing_role_ids = {r.id for r in getattr(self.applicant_member, "roles", []) if hasattr(r, "id")}

        # 1. Authoritative atomic replacement in Google Sheets (Archive, GL/Auction scrub, DB overwrite)
        res = await sheets_service.replace_roster_member_async(
            old_ign=self.displaced_ign,
            target_row=self.displaced_row,
            new_member_data={"ign": self.new_ign, "class": self.new_class},
            officer_name=str(interaction.user)
        )

        if not res.get("success"):
            database.release_application_claim(self.app_id, reviewer_id=officer_id, claim_token=claim_token)
            await interaction.followup.send(f"❌ Error during roster replacement: {res.get('error')}. Application returned to pending.", ephemeral=True)
            return

        # Snapshot displaced member pre-existing roles (resolving member strictly by verified Discord ID)
        displaced_obj = self.displaced_member_obj
        verified_uid = None
        if interaction.guild:
            try:
                row = database.execute_query(
                    "SELECT user_id FROM member_profiles WHERE LOWER(TRIM(ign)) = LOWER(TRIM(?)) LIMIT 1",
                    (self.displaced_ign,),
                    fetch_one=True
                )
                if row and isinstance(row, dict) and row.get("user_id"):
                    raw_uid = str(row["user_id"]).strip()
                    if raw_uid.isdigit() and int(raw_uid) > 0:
                        verified_uid = int(raw_uid)
            except Exception as e_lookup:
                logger.debug(f"Could not resolve displaced user from SQLite member_profiles: {e_lookup}")

            if not verified_uid:
                try:
                    app_row = database.execute_query(
                        "SELECT user_id FROM applications WHERE LOWER(TRIM(ign)) = LOWER(TRIM(?)) AND status = 'approved' ORDER BY id DESC LIMIT 1",
                        (self.displaced_ign,),
                        fetch_one=True
                    )
                    if app_row and isinstance(app_row, dict) and app_row.get("user_id"):
                        raw_uid = str(app_row["user_id"]).strip()
                        if raw_uid.isdigit() and int(raw_uid) > 0:
                            verified_uid = int(raw_uid)
                except Exception as e_app_lookup:
                    logger.debug(f"Could not resolve displaced user from SQLite applications: {e_app_lookup}")

            if not verified_uid:
                try:
                    p_conn = None
                    try:
                        p_conn = get_pg_connection()
                        p_cur = p_conn.cursor()
                        p_cur.execute(
                            "SELECT discord_id FROM public.members WHERE LOWER(TRIM(ign)) = LOWER(TRIM(%s)) AND discord_id IS NOT NULL LIMIT 1;",
                            (self.displaced_ign,)
                        )
                        r_d = p_cur.fetchone()
                        if r_d and isinstance(r_d, (tuple, list)) and len(r_d) > 0 and r_d[0] is not None:
                            raw_uid = str(r_d[0]).strip()
                            if raw_uid.isdigit() and int(raw_uid) > 0:
                                verified_uid = int(raw_uid)
                        p_cur.close()
                    finally:
                        if p_conn:
                            p_conn.close()
                except Exception as e_sup_lookup:
                    logger.debug(f"Could not resolve displaced user from Supabase: {e_sup_lookup}")

            # Cross-identity validation: If displaced_obj was selected in UI, ensure its ID matches verified_uid
            if displaced_obj and verified_uid and displaced_obj.id != verified_uid:
                logger.error(
                    f"CRITICAL CROSS-IDENTITY MISMATCH: UI selected user {displaced_obj} ({displaced_obj.id}) "
                    f"does not match verified Discord ID {verified_uid} for displaced member '{self.displaced_ign}'! "
                    "Halting role demotion on mismatched Discord account."
                )
                displaced_obj = None

            if not displaced_obj and verified_uid:
                try:
                    displaced_obj = interaction.guild.get_member(verified_uid)
                    if not displaced_obj and hasattr(interaction.guild, "fetch_member"):
                        try:
                            displaced_obj = await interaction.guild.fetch_member(verified_uid)
                        except discord.NotFound:
                            logger.info(f"Displaced member '{self.displaced_ign}' (Discord ID: {verified_uid}) has left the server.")
                            displaced_obj = None
                        except Exception as e_fetch:
                            logger.warning(f"Could not fetch displaced member {verified_uid}: {e_fetch}")
                            displaced_obj = None
                except Exception as e_mem:
                    logger.warning(f"Error fetching displaced member {verified_uid}: {e_mem}")
                    displaced_obj = None
            elif not displaced_obj and not verified_uid:
                logger.warning(
                    f"No verified Discord ID found for displaced member '{self.displaced_ign}'. "
                    "Skipping Discord role demotion to prevent identity mismatch or ambiguous member demotion."
                )

        displaced_had_ronw = False
        displaced_had_visitor = False
        ronw_role = None
        visitor_role = None
        if displaced_obj and interaction.guild:
            ronw_role_id = getattr(config, "MEMBER_RONW_ROLE_ID", 0) or 1526892371487227924
            visitor_role_id = getattr(config, "VISITOR_ROLE_ID", 0) or 1356638905910296749
            ronw_role = interaction.guild.get_role(ronw_role_id)
            visitor_role = interaction.guild.get_role(visitor_role_id)
            if ronw_role and hasattr(displaced_obj, "roles"):
                displaced_had_ronw = ronw_role in displaced_obj.roles
            if visitor_role and hasattr(displaced_obj, "roles"):
                displaced_had_visitor = visitor_role in displaced_obj.roles

        # 2. Demote displaced member in Discord (if verified and still in server)
        displaced_demoted = False
        displaced_role_note = "Archived (Not in server / No verified Discord ID)"
        if displaced_obj:
            try:
                if ronw_role and displaced_had_ronw:
                    await displaced_obj.remove_roles(ronw_role, reason=f"Replaced in LUNARIS Roster by {self.new_ign}")
                    if hasattr(displaced_obj, "roles") and ronw_role in displaced_obj.roles:
                        try:
                            displaced_obj.roles.remove(ronw_role)
                        except Exception:
                            pass
                if visitor_role and not displaced_had_visitor:
                    await displaced_obj.add_roles(visitor_role, reason=f"Demoted to Visitor after replacement by {self.new_ign}")
                    if hasattr(displaced_obj, "roles") and visitor_role not in displaced_obj.roles:
                        try:
                            displaced_obj.roles.append(visitor_role)
                        except Exception:
                            pass
                displaced_demoted = True
                displaced_role_note = "Demoted to @Visitor / Archived"
            except discord.Forbidden as e_forb:
                displaced_role_note = f"⚠️ Role update failed: Bot lacks role hierarchy permission ({e_forb})"
                logger.warning(f"Could not update displaced member roles: {displaced_role_note}")
            except Exception as e_role:
                displaced_role_note = f"⚠️ Role update failed: {e_role}"
                logger.warning(f"Could not update displaced member roles: {displaced_role_note}")

        # 3. Grant roles & nickname to incoming recruit with rollback protection
        try:
            assigned_roles = await assign_applicant_roles(
                guild=interaction.guild,
                member=self.applicant_member,
                game=self.game,
                class_name=self.new_class,
                ign=self.new_ign
            )
            final_app = database.finalize_application_approval(self.app_id, reviewer_id=officer_id, claim_token=claim_token, officer_name=officer_name)
            if not final_app:
                raise database.DatabaseError("Failed to finalize application approval in database.")
        except Exception as e_recruit_roles:
            # Compensating rollback on recruit roles
            for r in list(getattr(self.applicant_member, "roles", [])):
                if hasattr(r, "id") and r.id not in pre_existing_role_ids:
                    try:
                        await self.applicant_member.remove_roles(r, reason="Rollback failed onboarding approval")
                    except Exception:
                        pass
            # Compensating restoration on displaced member roles
            if displaced_obj and displaced_demoted:
                try:
                    if ronw_role and displaced_had_ronw:
                        await displaced_obj.add_roles(ronw_role, reason="Rollback unfinalized member replacement")
                    if visitor_role and not displaced_had_visitor:
                        await displaced_obj.remove_roles(visitor_role, reason="Rollback unfinalized member replacement")
                except Exception as e_disp_rest:
                    logger.error(f"Failed to restore displaced member roles during rollback: {e_disp_rest}")
            # Critical: Master Roster was modified in Sheets; do NOT mark pending to prevent inconsistent state
            logger.error(f"Error finalizing recruit roles on app #{self.app_id} after roster replacement: {e_recruit_roles}")
            await interaction.followup.send(
                f"⚠️ Error finalizing approval after roster modification: {e_recruit_roles}. "
                "Discord roles were compensated, but Master Roster was already modified. "
                "Application strictly remains in 'reviewing' state for officer/admin investigation.",
                ephemeral=True
            )
            return

        # 4b. Sync replacement to Supabase PostgreSQL (public.members & public.roster_slots)
        try:
            p_conn = None
            try:
                p_conn = get_pg_connection()
                p_conn.autocommit = True
                p_cur = p_conn.cursor()
                guild_uuid = get_guild_id(p_cur)

                # Mark displaced member as Inactive (PascalCase enum)
                p_cur.execute("""
                    UPDATE public.members
                    SET status = 'Inactive', main_team_assignment = 'Inactive', updated_at = now()
                    WHERE guild_id = %s AND LOWER(TRIM(ign)) = LOWER(TRIM(%s))
                    RETURNING id;
                """, (guild_uuid, self.displaced_ign))
                disp_row = p_cur.fetchone()
                displaced_uuid = str(disp_row[0]) if disp_row else None

                # Cleanly vacate tactical roster slots previously occupied by displaced member
                if displaced_uuid:
                    p_cur.execute("""
                        UPDATE public.roster_slots
                        SET member_id = NULL, assigned_role = NULL, score = NULL
                        WHERE member_id = %s;
                    """, (displaced_uuid,))
                    logger.info(f"Vacated tactical roster slots previously held by {self.displaced_ign} ({displaced_uuid})")

                # Upsert incoming recruit with verified Discord ID on Bench
                sync_member_profile_to_supabase(
                    ign=self.new_ign,
                    profile_data={"class": self.new_class, "role": "DPS", "main_team_assignment": "Bench"},
                    discord_id=str(self.applicant_member.id),
                    discord_name=self.applicant_member.name,
                    activate_member=True,
                )
                logger.info(f"Enrolled new recruit {self.new_ign} into Supabase as Active on Bench.")

                p_cur.close()
            finally:
                if p_conn:
                    p_conn.close()
        except Exception as e_sup_replace:
            logger.warning(f"Could not dual-write replacement to Supabase: {e_sup_replace}")

        try:
            from services.roster_reconciliation import trigger_roster_sync_event
            asyncio.create_task(trigger_roster_sync_event("member_replaced", {"old_ign": self.displaced_ign, "new_ign": self.new_ign, "row": self.displaced_row}))
        except Exception as e_ev:
            logger.debug(f"Could not trigger event-driven roster sync: {e_ev}")

        # 4c. Auto-purge bot DMs for the displaced member if verified Discord ID is known
        if verified_uid:
            try:
                asyncio.create_task(
                    purge_bot_dms_for_user(
                        interaction.client,
                        int(verified_uid),
                        guild=interaction.guild,
                        reason=f"replaced_by_{self.new_ign}",
                    )
                )
            except Exception as e_dm_purge:
                logger.debug(f"Could not schedule bot DM purge for displaced member {verified_uid}: {e_dm_purge}")

        # 5. Send DM / Channel Welcome to incoming recruit
        dm_result = await notify_recruit_via_dm_or_channel(
            guild=interaction.guild,
            member=self.applicant_member,
            game=self.game,
            ign=self.new_ign,
            class_name=self.new_class,
            interaction=interaction,
            app_id=self.app_id
        )

        # 6. Disable buttons and update review embed
        for item in self.children:
            item.disabled = True

        contact_str = "📨 Sent to member (DM)" if dm_result.get("dm_sent") else (
            "🎫 Sent in ticket" if dm_result.get("ticket_notified") else
            "⚠️ DMs closed (Notify manually)"
        )
        done_embed = discord.Embed(
            title="✅ MEMBER REPLACEMENT & ONBOARDING COMPLETE",
            description=(
                f"**Roster Slot #{self.displaced_row} Updated Successfully!**\n\n"
                f"• **Removed Member**: `{self.displaced_ign}` ({displaced_role_note})\n"
                f"• **New Recruit**: **{self.new_ign}** ({self.applicant_member.mention})\n"
                f"• **Class**: {get_class_emoji_str(self.new_class)} `{self.new_class}`\n"
                f"• **Approved By**: {interaction.user.mention}\n"
                f"• **Assigned Roles**: {', '.join(assigned_roles)}\n"
                f"• **Member Contact**: {contact_str}"
            ),
            color=0x2ecc71
        )

        # Update ephemeral confirmation view safely
        try:
            await interaction.edit_original_response(embed=done_embed, view=self)
        except Exception as e_orig:
            logger.debug(f"edit_original_response fallback on confirmation card: {e_orig}")
            try:
                if interaction.message:
                    await interaction.message.edit(embed=done_embed, view=self)
            except Exception as e_msg:
                logger.warning(f"Could not edit confirmation view: {e_msg}")

        # Update parent review card in #guild-management
        if self.parent_review_msg:
            try:
                parent_embed = discord.Embed(
                    title="🎉 APPLICATION APPROVED — LUNARIS (RONW REPLACEMENT)",
                    description=(
                        f"**Roster Slot #{self.displaced_row} Replacement Complete**\n\n"
                        f"• **Removed Member**: `{self.displaced_ign}` ({displaced_role_note})\n"
                        f"• **New Recruit**: **{self.new_ign}** ({self.applicant_member.mention})\n"
                        f"• **Class**: {get_class_emoji_str(self.new_class)} `{self.new_class}`\n"
                        f"• **Approved By**: {interaction.user.mention}\n"
                        f"• **Assigned Roles**: {', '.join(assigned_roles)}\n"
                        f"• **Member Contact**: {contact_str}"
                    ),
                    color=0x2ecc71
                )
                parent_embed.set_footer(text=f"Application ID: {self.app_id} • Game: {self.game}")
                await self.parent_review_msg.edit(embed=parent_embed, view=None)
            except Exception as e_parent:
                logger.warning(f"Could not update parent review card for app #{self.app_id}: {e_parent}")

        # Deliver success notice to the approving officer
        try:
            await interaction.followup.send(
                f"🎉 Successfully replaced `{self.displaced_ign}` with **{self.new_ign}** in the Master Roster (Row #{self.displaced_row})!",
                ephemeral=True
            )
        except Exception as e_follow:
            logger.warning(f"Could not send success followup: {e_follow}")
    @discord.ui.button(
        label="No, Choose a Different Member",
        style=discord.ButtonStyle.secondary,
        emoji="↩️",
        row=0
    )
    async def cancel_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        # Abort and return to selector view without modifying anything
        warn_embed = discord.Embed(
            title="⚠️ Master Roster Maximum Capacity Reached (150/150)",
            description=(
                f"Replacement aborted. Please select the correct member to replace for **{self.new_ign}**:\n\n"
                f"• **Option 1**: Select from `@UserSelect`\n"
                f"• **Option 2**: Click **Type Name Manually**"
            ),
            color=0xf39c12
        )
        await interaction.response.edit_message(embed=warn_embed, view=self.selector_view)


# ==============================================================================
# DISCORD COG & SLASH COMMANDS
# ==============================================================================

class LunarisOnboardingCog(commands.Cog):
    """LUNARIS Multi-Game Onboarding & Roster Management Cog."""
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        # Register persistent views so buttons continue working across bot restarts
        self.bot.add_view(LunarisWelcomeDeskView())
        self.bot.add_view(LunarisRecruiterReviewView())

    @app_commands.command(
        name="setup_welcome_desk",
        description="Deploy or repost the official LUNARIS Guild Welcome Desk in #welcome."
    )
    @app_commands.describe(channel="Target channel to post the Welcome Desk (default #welcome)")
    async def setup_welcome_desk(
        self,
        interaction: discord.Interaction,
        channel: Optional[discord.TextChannel] = None
    ):
        if not is_recruiter_or_officer(interaction.user):
            await interaction.response.send_message("❌ **Access Denied**: Only Recruiters or Officers can run this command.", ephemeral=True)
            return

        target_ch = channel or interaction.guild.get_channel(getattr(config, "WELCOME_CHANNEL_ID", 1340005803934875648)) or interaction.channel

        embed = discord.Embed(
            title="🌙 WELCOME TO LUNARIS GUILD",
            description=(
                "Greetings adventurer! Welcome to the official Discord home of **LUNARIS**.\n\n"
                "We currently support 2 active guild divisions:\n"
                "• ⚔️ **Ragnarok: New World (RONW)**\n"
                "• 🛡️ **Ragnarok Origin: Classic (ROMC)**\n\n"
                "### 📋 How to Join:\n"
                "1. Click the **Join LUNARIS Guild** button below.\n"
                "2. Choose your game division and character class.\n"
                "3. Enter your In-Game Name (IGN).\n"
                "4. Our recruitment team (<@&1559808903665946634>) will review your application!"
            ),
            color=0x5865F2
        )
        embed.set_thumbnail(url="https://cdn.discordapp.com/icons/1313387745241989181/a_123456789.png")
        embed.set_footer(text="LUNARIS • United Under the Moon")

        view = LunarisWelcomeDeskView()
        msg = await target_ch.send(embed=embed, view=view)
        await interaction.response.send_message(f"✅ LUNARIS Welcome Desk successfully posted to {target_ch.mention} ([Jump to Message]({msg.jump_url}))!", ephemeral=True)

    @app_commands.command(
        name="sync_sheets",
        description="Mirror authoritative PostgreSQL roster state to Google Sheets (Admin/Officer only)."
    )
    @app_commands.describe(dry_run="If True, only simulates changes without modifying the spreadsheet.")
    async def sync_sheets_command(
        self,
        interaction: discord.Interaction,
        dry_run: bool = False
    ):
        if not is_recruiter_or_officer(interaction.user):
            await interaction.response.send_message("❌ **Access Denied**: Only Officers or Administrators can run this command.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        start_time = time.time()
        try:
            from services.roster_reconciliation import get_roster_reconciler
            reconciler = get_roster_reconciler()
            writes_enabled = getattr(config, "ENABLE_SHEETS_SYNC_WRITES", False)
            effective_dry_run = dry_run or (not writes_enabled)

            result = await reconciler.reconcile_sql_to_sheets_async(dry_run=effective_dry_run)
            elapsed = time.time() - start_time
            status = result.get("status", "unknown")
            active_sql = result.get("active_sql_count", 0)
            sheet_occupied = result.get("sheet_occupied_count", 0)
            changes_applied = result.get("changes_applied", 0)
            planned = result.get("planned_actions", [])

            color = 0x10B981 if status == "in_sync" else 0xF59E0B
            mode_label = "🔍 Dry-Run (Read-Only)" if effective_dry_run else "⚡ Live Sync (Mirror Updated)"
            if not writes_enabled and not dry_run:
                mode_label += " *(Forced dry-run: ENABLE_SHEETS_SYNC_WRITES is False)*"

            embed = discord.Embed(
                title=f"📊 Google Sheets Mirror Reconciliation: {status.upper()}",
                description=f"Mode: **{mode_label}**\nExecution Time: **{elapsed:.2f}s**",
                color=color
            )
            embed.add_field(name="Active SQL Members", value=f"`{active_sql}`", inline=True)
            embed.add_field(name="Sheet Occupied Rows", value=f"`{sheet_occupied}`", inline=True)
            embed.add_field(name="Changes Applied", value=f"`{changes_applied}`", inline=True)

            if planned:
                diff_summary = "\n".join(
                    f"• {a.get('type')}: {a.get('ign')} (Row {a.get('row')})"
                    for a in planned[:6]
                )
                if len(planned) > 6:
                    diff_summary += f"\n... and {len(planned) - 6} more"
                embed.add_field(name=f"Planned Operations ({len(planned)})", value=f"```{diff_summary}```", inline=False)

            embed.set_footer(text="LUNARIS • PostgreSQL Authoritative Mirror Engine")
            await interaction.followup.send(embed=embed, ephemeral=True)
        except Exception as e:
            logger.error(f"Error executing sync_sheets command: {e}", exc_info=True)
            await interaction.followup.send(f"❌ **Reconciliation Error**: `{e}`", ephemeral=True)


async def setup(bot: commands.Bot):
    cog = LunarisOnboardingCog(bot)
    await bot.add_cog(cog)
    try:
        from services.roster_reconciliation import (
            run_periodic_reconciliation_loop,
            run_on_demand_sync_listener,
            run_war_window_lineup_mirror_loop,
        )
        bot.loop.create_task(run_periodic_reconciliation_loop(bot, interval_seconds=1800))
        bot.loop.create_task(run_on_demand_sync_listener(bot, poll_interval_seconds=15))
        bot.loop.create_task(run_war_window_lineup_mirror_loop(bot, step_minutes=5))
    except Exception as e_recon:
        logger.debug(f"Could not initialize periodic roster reconciliation: {e_recon}")


# Backward-compatible alias for 150-member replacement confirmation view
ConfirmReplacementView = AntiMisclickConfirmationView
