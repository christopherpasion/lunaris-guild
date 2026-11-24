import re
import time
import uuid
import logging
import asyncio
import unicodedata
from datetime import datetime, timezone, timedelta
from typing import Any, NamedTuple, Optional, List, Dict, Set, Tuple, Union


import discord
from discord import app_commands
from discord.ext import commands, tasks

import config
import database
import services.sheets as sheets_service
from services.discord_utils import (
    is_officer,
    is_commander_or_officer,
    enforce_bot_channel,
    EphemeralAutoCloseView,
    UserEphemeralManager,
    sanitize_input_string,
    format_attendance_event_summary,
    dispatch_attendance_notice,
    get_attachment_size_bytes,
)

logger = logging.getLogger("AttendanceCog")

# Active sync lock to prevent double-spawn / concurrent execution issues
sync_lock = asyncio.Lock()
active_syncs = set()

# Bounded OCR concurrency semaphore to prevent host CPU starvation & gateway heartbeat disconnects
ATTENDANCE_OCR_SEMAPHORE = asyncio.Semaphore(2)


def normalize_unicode_name(text: str) -> str:
    """Normalizes fancy stylized unicode fonts/symbols to clean ASCII string."""
    if not text:
        return ""
    norm = unicodedata.normalize("NFKD", text)
    ascii_str = norm.encode("ascii", "ignore").decode("utf-8").strip()
    return ascii_str if ascii_str else text.strip()


class SignupStatusSpec(NamedTuple):
    canonical: str
    sheet_value: Union[bool, str]
    pg_status: str
    penalty: int
    preserve_excused: bool = False


def resolve_signup_status_contract(status_val: Any) -> SignupStatusSpec:
    """
    Canonical signup & participation status mapping contract (B07-F01).
    Maps supported Discord signup states and explicit participation tokens to valid
    PostgreSQL `public.attendance_status` enum literals ('RSVP', 'Confirmed', 'Late',
    'Excused', 'Unavailable', 'No Show', 'AFK') and sheet representations.
    Raises ValueError on unknown, empty, or non-boolean/non-string status inputs
    instead of silently defaulting to punitive 'No Show'.
    """
    if isinstance(status_val, bool):
        if status_val is True:
            return SignupStatusSpec("YES", True, "Confirmed", 0, False)
        return SignupStatusSpec("NO", "NO", "No Show", 20, True)

    if not isinstance(status_val, str):
        raise ValueError(f"Unsupported signup status type: {type(status_val).__name__}")

    token = re.sub(r"[\s\-]+", "_", status_val.strip().upper())
    if not token:
        raise ValueError("Empty signup status cannot be mapped.")

    if token in ("YES", "TRUE", "CONFIRMED", "PRESENT", "ATTENDING"):
        return SignupStatusSpec("YES", True, "Confirmed", 0, False)
    if token in ("MAYBE", "TENTATIVE", "RSVP", "UNDECIDED"):
        return SignupStatusSpec("MAYBE", "MAYBE", "RSVP", 0, False)
    if token in ("NO", "FALSE"):
        return SignupStatusSpec("NO", "NO", "No Show", 20, True)
    if token == "LATE":
        return SignupStatusSpec("LATE", True, "Late", 5, False)
    if token in ("EXCUSED", "LOA"):
        return SignupStatusSpec("EXCUSED", "NO", "Excused", 0, False)
    if token == "UNAVAILABLE":
        return SignupStatusSpec("UNAVAILABLE", "NO", "Unavailable", 0, False)
    if token == "AFK":
        return SignupStatusSpec("AFK", "NO", "AFK", 15, False)
    if token in ("NO_SHOW", "NOSHOW", "ABSENT", "AWOL"):
        return SignupStatusSpec("NO_SHOW", "NO", "No Show", 20, False)

    raise ValueError(f"Invalid or unsupported signup status: {status_val!r}")


def resolve_verified_member_record(user_id: Union[int, str]) -> Optional[Dict[str, Any]]:
    """
    Resolves a Discord user's verified guild member record strictly by Discord user_id (B07-F03).
    Never falls back to unverified Discord display_name or nickname, and guards against
    numeric IGN/username collisions in `database.get_member_ign_map()` as well as non-approved statuses.
    """
    uid_str = str(user_id if user_id is not None else "").strip()
    if not uid_str.isdigit() or int(uid_str) <= 0:
        return None

    ign_map = database.get_member_ign_map() or {}
    entry = ign_map.get(uid_str)
    if not isinstance(entry, dict):
        return None

    if str(entry.get("user_id") or "").strip() != uid_str:
        return None

    status_str = str(entry.get("status", "approved") or "approved").strip().lower()
    if status_str != "approved":
        return None

    clean_ign = str(entry.get("ign") or "").strip()
    if not clean_ign:
        return None

    return {
        "user_id": int(uid_str),
        "ign": clean_ign,
        "class": str(entry.get("class") or "N/A"),
        "division": str(entry.get("division") or ""),
    }


def resolve_verified_member_ign(user_id: Union[int, str]) -> Optional[str]:
    """Returns the verified roster IGN for `user_id`, or None if unmapped/unverified (B07-F03)."""
    rec = resolve_verified_member_record(user_id)
    return rec["ign"] if rec else None


def _infer_pg_event_type(event_title: str, sheet_tab: str = "") -> str:
    """Maps an attendance panel title/division to a valid PostgreSQL `public.event_type` enum literal."""
    combined = f"{event_title or ''} {sheet_tab or ''}".lower()
    if "emperium" in combined or "overrun" in combined:
        return "Emperium Overrun"
    if "siege" in combined or "woe" in combined:
        return "WoE"
    if "pvp" in combined or "valkyrie" in combined or "5v5" in combined:
        return "PvP"
    if "raid" in combined or "polarity" in combined or "mirror" in combined:
        return "Raid"
    return "Guild League"


def create_attendance_panel_event_in_supabase(
    event_title: str,
    sheet_tab: str,
    event_date_utc7: str,
    start_time: str = "20:00 (8:00 PM)",
) -> Tuple[Optional[str], Optional[str]]:
    """
    Creates a concrete `public.events` record inside a Supabase transaction when launching
    an interactive attendance panel so concurrent Elite/Sub or repeated same-title panels
    bind to unambiguous `event_id` primary keys (B07-F02).
    Returns (event_uuid, guild_uuid) or (None, None) if PostgreSQL is unavailable.
    """
    p_conn = None
    try:
        from services.supabase_service import (
            get_pg_connection,
            get_guild_id,
            _db_transaction,
            reconcile_future_absences_for_event,
        )

        m_time = re.search(r"(\d{1,2}):(\d{2})", str(start_time or ""))
        hh = int(m_time.group(1)) if m_time else 20
        mm = int(m_time.group(2)) if m_time else 0
        hh = hh if 0 <= hh <= 23 else 20
        mm = mm if 0 <= mm <= 59 else 0

        base_dt = datetime.strptime(event_date_utc7, "%Y-%m-%d")
        starts_at_dt = datetime(
            base_dt.year,
            base_dt.month,
            base_dt.day,
            hh,
            mm,
            tzinfo=timezone(timedelta(hours=8)),
        )

        clean_tab = str(sheet_tab or "").strip()
        if clean_tab and clean_tab.lower() not in ("", "none", "n/a", "general", "all") and clean_tab.lower() not in event_title.lower():
            panel_name = f"{event_title} [{clean_tab}]"
        else:
            panel_name = event_title

        ev_type = _infer_pg_event_type(event_title, clean_tab)

        p_conn = get_pg_connection()
        with _db_transaction(p_conn):
            p_cur = p_conn.cursor()
            try:
                guild_uuid = get_guild_id(p_cur)
                p_cur.execute(
                    """
                    INSERT INTO public.events (guild_id, name, type, starts_at)
                    VALUES (%s, %s, %s::event_type, %s)
                    RETURNING id;
                    """,
                    (guild_uuid, panel_name, ev_type, starts_at_dt),
                )
                e_row = p_cur.fetchone()
                if not e_row:
                    return None, str(guild_uuid)
                event_uuid = str(e_row[0])
                try:
                    reconcile_future_absences_for_event(event_uuid, str(guild_uuid), event_date_utc7, panel_name)
                except Exception as r_err:
                    logger.debug(f"Future absence reconciliation notice for event {event_uuid}: {r_err}")
                return event_uuid, str(guild_uuid)
            finally:
                p_cur.close()
    except Exception as exc:
        logger.warning(f"Could not pre-create Supabase event for attendance panel '{event_title}': {exc}")
        return None, None
    finally:
        if p_conn:
            try:
                p_conn.close()
            except Exception:
                pass

CLASS_ROLE_MAPPING = {
    "sinx": "Assassin Cross (SinX)",
    "sin x": "Assassin Cross (SinX)",
    "assassin": "Assassin Cross (SinX)",
    "assassin x": "Assassin Cross (SinX)",
    "assassin cross": "Assassin Cross (SinX)",
    "guillotine": "Guillotine Cross",
    "druid": "Druid",
    "hw": "High Wizard (HW)",
    "wiz": "Wizard",
    "wizard": "Wizard",
    "high wizard": "High Wizard (HW)",
    "warlock": "Warlock",
    "lk": "Lord Knight (LK)",
    "knight": "Knight",
    "lord knight": "Lord Knight (LK)",
    "rune knight": "Rune Knight",
    "sader": "Crusader",
    "crusader": "Crusader",
    "pala": "Paladin",
    "paladin": "Paladin",
    "royal guard": "Royal Guard",
    "hp": "High Priest (HP)",
    "priest": "Priest",
    "high priest": "High Priest (HP)",
    "arch bishop": "Arch Bishop",
    "bishop": "Arch Bishop",
    "ws": "Whitesmith (WS)",
    "bs": "Blacksmith",
    "blacksmith": "Blacksmith",
    "whitesmith": "Whitesmith (WS)",
    "mechanic": "Mechanic",
    "alchemist": "Alchemist",
    "creator": "Creator",
    "biochemist": "Creator",
    "geneticist": "Geneticist",
    "sniper": "Sniper",
    "hunter": "Hunter",
    "ranger": "Ranger",
    "prof": "Professor (Prof)",
    "professor": "Professor (Prof)",
    "sage": "Sage",
    "sorcerer": "Sorcerer",
    "champ": "Champion (Champ)",
    "champion": "Champion (Champ)",
    "monk": "Monk",
    "sura": "Sura",
    "stalker": "Stalker",
    "rogue": "Rogue",
    "shadow chaser": "Shadow Chaser",
    "clown": "Bard",
    "bard": "Bard",
    "minstrel": "Minstrel",
    "gypsy": "Gypsy",
    "dancer": "Dancer",
    "wanderer": "Wanderer",
    "ninja": "Ninja",
    "kagerou": "Kagerou",
    "oboro": "Oboro",
    "gunslinger": "Gunslinger",
    "rebellion": "Rebellion",
    "taekwon": "Taekwon",
    "soul linker": "Soul Linker",
    "star gladiator": "Star Gladiator",
    "doram": "Doram"
}

VALID_GAME_CLASSES = {
    "wizard": "Wizard",
    "high wizard": "High Wizard",
    "hw": "High Wizard",
    "warlock": "Warlock",
    "archer": "Archer",
    "hunter": "Hunter",
    "sniper": "Sniper",
    "ranger": "Ranger",
    "knight": "Knight",
    "lord knight": "Lord Knight",
    "lk": "Lord Knight",
    "rune knight": "Rune Knight",
    "crusader": "Crusader",
    "sader": "Crusader",
    "paladin": "Paladin",
    "pala": "Paladin",
    "royal guard": "Royal Guard",
    "priest": "Priest",
    "high priest": "High Priest",
    "hp": "High Priest",
    "arch bishop": "Arch Bishop",
    "bishop": "Arch Bishop",
    "blacksmith": "Blacksmith",
    "bs": "Blacksmith",
    "whitesmith": "Whitesmith",
    "ws": "Whitesmith",
    "mechanic": "Mechanic",
    "alchemist": "Alchemist",
    "creator": "Creator",
    "biochemist": "Creator",
    "geneticist": "Geneticist",
    "assassin": "SinX",
    "assassin x": "SinX",
    "assassin cross": "SinX",
    "sinx": "SinX",
    "sin x": "SinX",
    "guillotine": "Guillotine Cross",
    "rogue": "Rogue",
    "stalker": "Stalker",
    "shadow chaser": "Shadow Chaser",
    "monk": "Monk",
    "champion": "Champion",
    "champ": "Champion",
    "sura": "Sura",
    "bard": "Bard",
    "clown": "Bard",
    "minstrel": "Minstrel",
    "dancer": "Dancer",
    "gypsy": "Gypsy",
    "wanderer": "Wanderer",
    "mage": "Mage",
    "sage": "Sage",
    "professor": "Professor",
    "prof": "Professor",
    "sorcerer": "Sorcerer",
    "ninja": "Ninja",
    "gunslinger": "Gunslinger",
    "rebel": "Rebel",
    "rebellion": "Rebellion",
    "taekwon": "Taekwon",
    "soul linker": "Soul Linker",
    "star gladiator": "Star Gladiator",
    "druid": "Druid"
}

# Canonical list of 15 Ragnarok classes matching Master Roster DB tab & ProfileCog
CANONICAL_CLASSES = [
    "Lord Knight", "Paladin", "High Wizard", "Professor", "Druid",
    "High Priest", "Champion", "Whitesmith", "Creator", "Sniper",
    "Bard", "Dancer", "Assassin X", "Stalker", "Rebel"
]

def get_member_class_role(member: discord.Member) -> str:
    if not isinstance(member, discord.Member):
        return "N/A"
    matched = []
    for role in member.roles:
        r_name = role.name.strip()
        base = re.sub(r"[\-_]\s*(row|roo)$", "", r_name, flags=re.I).strip()
        
        # Check for dual/multi class roles separated by slash or ampersand
        parts = [p.strip() for p in re.split(r"[/&]", base) if p.strip()]
        role_classes = []
        for part in parts:
            p_lower = part.lower()
            if p_lower in VALID_GAME_CLASSES:
                cls_name = VALID_GAME_CLASSES[p_lower]
                if cls_name not in role_classes:
                    role_classes.append(cls_name)
                    
        if role_classes:
            comb = " / ".join(role_classes)
            if comb not in matched:
                matched.append(comb)
    return ", ".join(matched) if matched else "N/A"







def parse_raid_helper_embed(embed: discord.Embed, guild: Optional[discord.Guild] = None) -> dict:

    """
    Parses Raid-Helper embeds (e.g. GUILD LEAGUE ATTENDANCE) to extract:
    - Event Title & Date/Time
    - Host
    - Accepted List, Maybe List, Declined List
    """
    event_title = embed.title or (embed.author.name if embed.author else "Guild Event")
    description = embed.description or ""
    
    host = "Unknown Host"
    date_str = ""

    desc_lines = description.split("\n")
    for line in desc_lines:
        line_s = line.strip()
        if "Tito" in line_s or "Host" in line_s or "Leader" in line_s:
            host = line_s
        if " August " in line_s or " July " in line_s or " 2026" in line_s or " 2025" in line_s:
            date_str = line_s

    accepted_list = []
    maybe_list = []
    declined_list = []

    all_fields = []
    for f in embed.fields:
        all_fields.append((f.name, f.value))


    current_section = "accepted"
    for field_name, field_value in all_fields:
        name_lower = field_name.lower()
        # B07-F17: check negative / declined / absent headers BEFORE positive 'attending'
        if "not attending" in name_lower or "declined" in name_lower or "❌" in name_lower or "absent" in name_lower or "bench" in name_lower or "late" in name_lower:
            current_section = "declined"
        elif "maybe" in name_lower or "❓" in name_lower or "tentative" in name_lower:
            current_section = "maybe"
        elif "accepted" in name_lower or "✅" in name_lower or "attending" in name_lower or "yes" in name_lower:
            current_section = "accepted"

        lines = field_value.split("\n")
        for line in lines:
            line_clean = line.strip()
            if not line_clean:
                continue

            line_lower = line_clean.lower()
            if "not attending" in line_lower or "declined (" in line_lower or "❌ declined" in line_lower or "absent (" in line_lower:
                current_section = "declined"
                continue
            elif "maybe (" in line_lower or "❓ maybe" in line_lower or "tentative (" in line_lower:
                current_section = "maybe"
                continue
            elif "accepted (" in line_lower or "✅ accepted" in line_lower or "attending (" in line_lower:
                current_section = "accepted"
                continue

            # Strip custom Discord emojis (<:name:id> or <a:name:id>)
            clean_text = re.sub(r"<a?:[\w_]+:\d+>", "", line_clean).strip()
            
            # Strip user mentions (<@!?(\d+)>) and fetch display name or registered IGN if possible
            m_user = re.search(r"<@!?(\d+)>", clean_text)
            if m_user:
                m_id = int(m_user.group(1))
                g_member = guild.get_member(m_id) if guild else None
                if g_member:
                    user_name = g_member.display_name
                else:
                    ign_map = database.get_member_ign_map() if database else {}
                    mapped_entry = ign_map.get(str(m_id)) if ign_map else None
                    if mapped_entry and isinstance(mapped_entry, dict) and mapped_entry.get("ign"):
                        user_name = mapped_entry["ign"]
                    else:
                        user_name = clean_text
            else:
                # Match numbered lines: e.g. "1. ShadowGaming", "1: ShadowGaming", "1 ShadowGaming"
                match = re.match(r"^(?:\d+[\.\:\-\s]+)?([^\n\r]+)$", clean_text)
                if match:
                    user_name = match.group(1).strip()
                else:
                    user_name = clean_text

            # Clean outer formatting markdown (*, `, ~) while preserving internal underscores in IGNs (B07-F17)
            user_name = re.sub(r"[\*`~]", "", user_name).strip()
            user_name = user_name.strip("_").strip()

            # Skip header or metadata text
            if user_name.lower().startswith(("class", "host:", "date:", "time:", "leader:")):
                continue

            if user_name:
                if current_section == "accepted":
                    accepted_list.append(user_name)
                elif current_section == "maybe":
                    maybe_list.append(user_name)
                elif current_section == "declined":
                    declined_list.append(user_name)

    return {
        "event_title": event_title,
        "host": host,
        "date_str": date_str,
        "accepted": accepted_list,
        "maybe": maybe_list,
        "declined": declined_list
    }


class CustomEventModal(discord.ui.Modal):
    def __init__(self, setup_view):
        super().__init__(title="Custom Event Setup")
        self.setup_view = setup_view
        self.event_name_input = discord.ui.TextInput(
            label="Custom Event Name",
            placeholder="e.g. War of Emperium, 08 Aug League",
            required=True,
            max_length=60
        )
        self.start_time_input = discord.ui.TextInput(
            label="Event Start Time (Optional)",
            placeholder="e.g. 20:00 (8:00 PM) or Today at 8:30 PM",
            required=False,
            max_length=50
        )
        self.add_item(self.event_name_input)
        self.add_item(self.start_time_input)

    async def on_submit(self, interaction: discord.Interaction):
        c_name = self.event_name_input.value.strip()
        c_time = self.start_time_input.value.strip() or "20:00 (8:00 PM)"
        self.setup_view.selected_event = c_name
        self.setup_view.selected_start_time = c_time
        await interaction.response.send_message(f"✅ Event Name set to **'{c_name}'** (Start Time: `{c_time}`)!", ephemeral=True)


def is_attendance_panel_expired(
    event_date_utc7: Optional[str],
    close_time_str: Optional[str],
    now_dt: Optional[datetime] = None,
) -> bool:
    """Checks whether an attendance panel has passed its scheduled close_time (B07-F21)."""
    if not event_date_utc7 or not close_time_str:
        return False
    try:
        import re
        from datetime import timezone, timedelta

        tz_utc7 = timezone(timedelta(hours=7))
        tz_utc8 = timezone(timedelta(hours=8))
        effective_tz = tz_utc8 if ("gmt+8" in close_time_str.lower() or "utc+8" in close_time_str.lower()) else tz_utc7

        if now_dt is None:
            now_dt = datetime.now(effective_tz)
        elif now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=effective_tz)

        # 1. Try ISO timestamp
        try:
            iso_dt = datetime.fromisoformat(close_time_str.replace("Z", "+00:00"))
            if iso_dt.tzinfo is None:
                iso_dt = iso_dt.replace(tzinfo=effective_tz)
            return now_dt > iso_dt
        except Exception:
            pass

        # 2. Extract HH:MM
        m = re.search(r"(\b\d{1,2}):(\d{2})\b", close_time_str)
        if m:
            hh = int(m.group(1))
            mm = int(m.group(2))
            lower_str = close_time_str.lower()
            if "pm" in lower_str and hh < 12:
                hh += 12
            elif "am" in lower_str and hh == 12:
                hh = 0

            close_dt = datetime.strptime(f"{event_date_utc7} {hh:02d}:{mm:02d}", "%Y-%m-%d %H:%M").replace(tzinfo=effective_tz)
            return now_dt > close_dt
    except Exception:
        pass
    return False


def format_embed_member_list(members: Set[str], max_len: int = 1000) -> str:
    """Formats a sorted list of members for embed fields within a character bound (B07-F18)."""
    if not members:
        return "*None*"
    sorted_m = sorted(members)
    lines = []
    current_len = 0
    total = len(sorted_m)
    for idx, name in enumerate(sorted_m):
        line = f"• {name}"
        remaining = total - idx
        overflow_suffix = f"\n*...and {remaining} more*"
        if current_len + len(line) + len(overflow_suffix) + 1 > max_len:
            lines.append(f"*...and {remaining} more*")
            break
        lines.append(line)
        current_len += len(line) + 1
    return "\n".join(lines)


class InteractiveAttendanceView(discord.ui.View):
    def __init__(
        self,
        event_title: str,
        host_mention: str,
        sheet_tab: str,
        start_time: str = "20:00 (8:00 PM)",
        close_time: str = "21:00 (9:00 PM)",
        event_id: Optional[str] = None,
        event_key: Optional[str] = None,
        guild_uuid: Optional[str] = None,
        discord_guild_id: Optional[int] = None,
        event_date_utc7: Optional[str] = None,
    ):
        super().__init__(timeout=None)
        self.event_title = event_title
        self.host_mention = host_mention
        self.sheet_tab = sheet_tab
        self.start_time = start_time
        self.close_time = close_time
        self.event_id = str(event_id).strip() if event_id else None
        self.event_key = str(event_key).strip() if event_key else (self.event_id or None)
        self.guild_uuid = str(guild_uuid).strip() if guild_uuid else None
        self.discord_guild_id = int(discord_guild_id) if discord_guild_id is not None else None
        self.event_date_utc7 = str(event_date_utc7).strip() if event_date_utc7 else None
        self.is_closed = False

        self.yes_members = set()
        self.maybe_members = set()
        self.no_members = set()
        self._user_signup_state: Dict[int, str] = {}
        self._user_seq: Dict[int, int] = {}
        self._user_locks: Dict[int, asyncio.Lock] = {}
        self._pending_sync_tasks: Set[asyncio.Task] = set()
        self._debounced_refresh_task: Optional[asyncio.Task] = None
        self._last_embed_edit_time: float = 0.0

    def _schedule_debounced_embed_refresh(self, message: Optional[discord.Message]) -> None:
        if not message:
            return
        if self._debounced_refresh_task and not self._debounced_refresh_task.done():
            return

        async def _worker():
            try:
                await asyncio.sleep(1.5)
                await message.edit(embed=self.get_embed(), view=self)
                self._last_embed_edit_time = time.monotonic()
            except Exception as exc:
                logger.debug(f"Debounced attendance embed refresh skipped: {exc}")

        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(_worker())
            self._debounced_refresh_task = task
        except RuntimeError:
            pass

    def get_embed(self) -> discord.Embed:
        closed = self.is_closed or is_attendance_panel_expired(self.event_date_utc7, self.close_time)
        status_text = "🟢 **OPEN FOR ATTENDANCE SIGNUPS**" if not closed else "🔴 **ATTENDANCE CLOSED**"
        color = discord.Color.green() if not closed else discord.Color.dark_gray()


        yes_str = format_embed_member_list(self.yes_members)
        maybe_str = format_embed_member_list(self.maybe_members)
        no_str = format_embed_member_list(self.no_members)

        target_roster_line = ""
        if self.sheet_tab and str(self.sheet_tab).strip().lower() not in ("", "none", "n/a", "general", "all"):
            target_roster_line = f"**Target Roster**: `{self.sheet_tab} Tab`\n"

        embed = discord.Embed(
            title=f"⚔️ GUILD ATTENDANCE — {self.event_title}",
            description=(
                f"**Host**: {self.host_mention}\n"
                f"{target_roster_line}"
                f"🕒 **Event Start Time**: `{self.start_time}`\n"
                f"⏳ **Attendance Close Time**: `{self.close_time}`\n"
                f"**Status**: {status_text}\n\n"
                f"Click the buttons below to mark your attendance. Changes auto-sync to guild records in real-time!"
            ),
            color=color
        )

        embed.add_field(name=f"👥 Attending (Yes) [{len(self.yes_members)}]", value=yes_str, inline=False)
        embed.add_field(name=f"❓ Maybe [{len(self.maybe_members)}]", value=maybe_str, inline=True)
        embed.add_field(name=f"❌ Absent (No) [{len(self.no_members)}]", value=no_str, inline=True)
        embed.set_footer(text="LUNARIS Attendance System • Real-Time Records Sync")
        return embed

    async def _handle_signup_interaction(self, interaction: discord.Interaction, raw_status: Any) -> None:
        spec = resolve_signup_status_contract(raw_status)

        if self.is_closed or is_attendance_panel_expired(self.event_date_utc7, self.close_time):
            if not self.is_closed:
                self.is_closed = True
                if self.event_key:
                    try:
                        database.close_attendance_signup_panel(self.event_key, self.discord_guild_id)
                    except Exception:
                        pass
            await interaction.response.send_message("❌ Attendance for this event is closed.", ephemeral=True)
            return

        if self.discord_guild_id is not None:
            inter_gid = getattr(interaction, "guild_id", None) or getattr(getattr(interaction, "guild", None), "id", None)
            if inter_gid is None or int(inter_gid) != int(self.discord_guild_id):
                await interaction.response.send_message(
                    "❌ Guild mismatch: This attendance panel is bound to a different server.",
                    ephemeral=True,
                )
                return

        uid = int(interaction.user.id)
        mapped_ign = resolve_verified_member_ign(uid)
        if not mapped_ign:
            await interaction.response.send_message(
                "❌ Your Discord account is not mapped to an approved guild member IGN. Please contact an Officer to verify your roster mapping.",
                ephemeral=True,
            )
            return

        lock = self._user_locks.setdefault(uid, asyncio.Lock())
        async with lock:
            if self.is_closed or is_attendance_panel_expired(self.event_date_utc7, self.close_time):
                if not self.is_closed:
                    self.is_closed = True
                    if self.event_key:
                        try:
                            database.close_attendance_signup_panel(self.event_key, self.discord_guild_id)
                        except Exception:
                            pass
                await interaction.response.send_message("❌ Attendance for this event is closed.", ephemeral=True)
                return

            if self._user_signup_state.get(uid) == spec.canonical:
                await interaction.response.send_message(
                    f"ℹ️ Your attendance for **{self.event_title}** is already recorded as **{spec.canonical}**.",
                    ephemeral=True,
                )
                return

            prev_seq = self._user_seq.get(uid, 0)
            next_seq = prev_seq + 1

            if self.event_key and self.discord_guild_id is not None:
                try:
                    db_res = database.record_attendance_event_signup(
                        event_key=self.event_key,
                        discord_guild_id=self.discord_guild_id,
                        user_id=uid,
                        ign=mapped_ign,
                        status=spec.canonical,
                        pg_status=spec.pg_status,
                        penalty=spec.penalty,
                        version_seq=next_seq,
                    )
                except (LookupError, PermissionError, RuntimeError, ValueError) as exc:
                    await interaction.response.send_message(f"❌ Cannot record attendance: {exc}", ephemeral=True)
                    return

                if db_res.get("stale"):
                    await interaction.response.send_message(
                        "ℹ️ A newer attendance update was already processed.",
                        ephemeral=True,
                    )
                    return
                if db_res.get("duplicate"):
                    self._user_signup_state[uid] = spec.canonical
                    await interaction.response.send_message(
                        f"ℹ️ Your attendance for **{self.event_title}** is already recorded as **{spec.canonical}**.",
                        ephemeral=True,
                    )
                    return

            self._user_seq[uid] = next_seq
            self._user_signup_state[uid] = spec.canonical

            if spec.canonical == "YES":
                self.yes_members.add(mapped_ign)
                self.maybe_members.discard(mapped_ign)
                self.no_members.discard(mapped_ign)
            elif spec.canonical == "MAYBE":
                self.maybe_members.add(mapped_ign)
                self.yes_members.discard(mapped_ign)
                self.no_members.discard(mapped_ign)
            else:
                self.no_members.add(mapped_ign)
                self.yes_members.discard(mapped_ign)
                self.maybe_members.discard(mapped_ign)

            sync_task = asyncio.create_task(self._sync_member_to_sheet(uid, mapped_ign, spec, next_seq))
            self._pending_sync_tasks.add(sync_task)
            sync_task.add_done_callback(self._pending_sync_tasks.discard)

            now_mono = time.monotonic()
            if now_mono - self._last_embed_edit_time < 1.2:
                msg = getattr(interaction, "message", None)
                self._schedule_debounced_embed_refresh(msg)
                if not interaction.response.is_done():
                    try:
                        await interaction.response.send_message(
                            f"✅ Attendance recorded as **{spec.canonical}**.",
                            ephemeral=True
                        )
                    except Exception:
                        pass
                else:
                    try:
                        await interaction.followup.send(
                            f"✅ Attendance recorded as **{spec.canonical}**.",
                            ephemeral=True
                        )
                    except Exception:
                        pass
            else:
                try:
                    await interaction.response.edit_message(embed=self.get_embed(), view=self)
                    self._last_embed_edit_time = time.monotonic()
                except Exception as edit_err:
                    logger.warning(f"Failed to edit attendance message embed: {edit_err}")
                    msg = getattr(interaction, "message", None)
                    self._schedule_debounced_embed_refresh(msg)
                    if not interaction.response.is_done():
                        try:
                            await interaction.response.send_message(
                                f"✅ Attendance recorded as **{spec.canonical}**.",
                                ephemeral=True
                            )
                        except Exception:
                            pass
                    else:
                        try:
                            await interaction.followup.send(
                                f"✅ Attendance recorded as **{spec.canonical}**.",
                                ephemeral=True
                            )
                        except Exception:
                            pass

    @discord.ui.button(label="✅ Yes / Attending", style=discord.ButtonStyle.success, custom_id="att_btn_yes", row=0)
    async def yes_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_signup_interaction(interaction, True)

    @discord.ui.button(label="❓ Maybe", style=discord.ButtonStyle.secondary, custom_id="att_btn_maybe", row=0)
    async def maybe_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_signup_interaction(interaction, "MAYBE")

    @discord.ui.button(label="❌ No / Absent", style=discord.ButtonStyle.danger, custom_id="att_btn_no", row=0)
    async def no_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_signup_interaction(interaction, "NO")

    @discord.ui.button(label="⏹️ End Event & Report", style=discord.ButtonStyle.primary, custom_id="att_btn_end", row=1)
    async def end_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Access Denied: Only Officers can manage attendance events.", ephemeral=True)
            return

        if self.discord_guild_id is not None:
            inter_gid = getattr(interaction, "guild_id", None) or getattr(getattr(interaction, "guild", None), "id", None)
            if inter_gid is None or int(inter_gid) != int(self.discord_guild_id):
                await interaction.response.send_message(
                    "❌ Guild mismatch: This attendance panel is bound to a different server.",
                    ephemeral=True,
                )
                return

        if self.event_key:
            try:
                database.close_attendance_signup_panel(self.event_key, self.discord_guild_id)
            except Exception as exc_close:
                logger.warning(f"Failed closing SQLite signup panel {self.event_key}: {exc_close}")

        self.is_closed = True
        for child in self.children:
            child.disabled = True

        await interaction.response.edit_message(embed=self.get_embed(), view=self)

        rep_embed = discord.Embed(
            title=f"📋 ATTENDANCE ENDED — {self.event_title}",
            description=(
                f"**Attending (Yes)**: `{len(self.yes_members)}` | "
                f"**Maybe**: `{len(self.maybe_members)}` | "
                f"**Absent (No)**: `{len(self.no_members)}`\n\n"
                f"✅ **Event signups are now closed.** Check the save result below for any responses that need retrying (`{self.sheet_tab}`)."
            ),
            color=discord.Color.gold()
        )
        await interaction.followup.send(embed=rep_embed)


    @discord.ui.button(label="🌐 Open Guild Portal", style=discord.ButtonStyle.secondary, custom_id="att_btn_sheet", row=1)
    async def open_sheet_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Access Denied: Only Officers can view the Guild Portal records link.", ephemeral=True)
            return

        web_url = getattr(config, "WEB_URL", "https://www.lunaris-guild.online").rstrip("/")
        await interaction.response.send_message(f"🌐 **Guild Records**: [LUNARIS Guild Portal]({web_url})", ephemeral=True)

    async def _sync_member_to_sheet(
        self,
        user_id: int,
        user_display_name: str,
        status_val: Any,
        seq: Optional[int] = None,
    ):
        try:
            spec = status_val if isinstance(status_val, SignupStatusSpec) else resolve_signup_status_contract(status_val)
            target_name = resolve_verified_member_ign(user_id)
            if not target_name:
                logger.warning(f"Blocked unverified attendance sync for Discord user_id={user_id} (B07-F03).")
                return

            uid = int(user_id)
            if seq is not None and seq < self._user_seq.get(uid, 0):
                return

            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                sheets_service.update_single_member_attendance_in_sheet,
                self.sheet_tab,
                target_name,
                spec.sheet_value,
                self.event_title
            )

            if seq is not None and seq < self._user_seq.get(uid, 0):
                return

            # Dual-write to Supabase PostgreSQL (public.attendance) strictly bound to self.event_id (B07-F02)
            def _sync_supabase():
                if not self.event_id:
                    logger.warning(
                        "Skipping Supabase attendance sync for '%s' (%s): panel has no bound event_id (B07-F02).",
                        target_name,
                        self.event_title,
                    )
                    return

                p_conn = None
                try:
                    from services.supabase_service import (
            get_pg_connection,
            get_guild_id,
            _db_transaction,
            reconcile_future_absences_for_event,
        )

                    has_approved_loa = False
                    if spec.preserve_excused:
                        ev_date = self.event_date_utc7
                        if not ev_date:
                            import services.loa_parser as loa_parser
                            ev_date = loa_parser.resolve_scheduled_event_date_utc7(self.event_title)
                        existing_loa = database.get_member_loa(target_name, ev_date, self.event_title)
                        if existing_loa and str(existing_loa.get("status") or "").strip().upper() in (
                            "EXCUSED",
                            "UNDECIDED",
                            "INCOMPLETE",
                        ):
                            has_approved_loa = True

                    p_conn = get_pg_connection()
                    with _db_transaction(p_conn):
                        p_cur = p_conn.cursor()
                        try:
                            guild_uuid = self.guild_uuid or get_guild_id(p_cur)

                            # 1. Verify bound event exists and belongs to this guild (never fallback to latest event — B07-F02)
                            p_cur.execute(
                                """
                                SELECT id FROM public.events
                                WHERE id = %s AND guild_id = %s
                                LIMIT 1;
                                """,
                                (self.event_id, guild_uuid),
                            )
                            e_row = p_cur.fetchone()
                            if not e_row:
                                raise LookupError(
                                    f"Bound Supabase event {self.event_id} missing or cross-guild mismatched for guild {guild_uuid}."
                                )
                            e_uuid = str(e_row[0])

                            # 2. Resolve member UUID without allowing cross-user IGN hijacking (B07-F03)
                            clean_ign = re.sub(r"[👑⭐\[\]\(\)\{\}]", "", target_name).strip()
                            p_cur.execute(
                                """
                                SELECT id FROM public.members
                                WHERE guild_id = %s
                                  AND (
                                      discord_id = %s
                                      OR (discord_id IS NULL AND LOWER(TRIM(ign)) = LOWER(TRIM(%s)))
                                  )
                                ORDER BY CASE WHEN discord_id = %s THEN 0 ELSE 1 END
                                LIMIT 1;
                                """,
                                (guild_uuid, str(user_id), clean_ign, str(user_id)),
                            )
                            m_row = p_cur.fetchone()
                            if not m_row:
                                return
                            m_uuid = str(m_row[0])

                            # 3. Map canonical status & preserve approved Excused status when member clicks No (B07-F01)
                            pg_status, pen = spec.pg_status, spec.penalty
                            if spec.preserve_excused:
                                if has_approved_loa:
                                    pg_status, pen = "Excused", 0
                                else:
                                    p_cur.execute(
                                        """
                                        SELECT status::text FROM public.attendance
                                        WHERE event_id = %s AND member_id = %s
                                        LIMIT 1;
                                        """,
                                        (e_uuid, m_uuid),
                                    )
                                    cur_att = p_cur.fetchone()
                                    if cur_att and str(cur_att[0]) == "Excused":
                                        pg_status, pen = "Excused", 0

                            p_cur.execute(
                                """
                                INSERT INTO public.attendance (
                                    event_id, member_id, status, penalty, note, updated_at
                                )
                                VALUES (%s, %s, %s::attendance_status, %s, %s, now())
                                ON CONFLICT (event_id, member_id) DO UPDATE SET
                                    status = EXCLUDED.status,
                                    penalty = EXCLUDED.penalty,
                                    note = EXCLUDED.note,
                                    updated_at = now();
                                """,
                                (e_uuid, m_uuid, pg_status, pen, f"Discord check-in: {spec.canonical}"),
                            )
                        finally:
                            p_cur.close()
                except Exception as e_sup:
                    logger.warning(f"Error dual-writing attendance to Supabase for {target_name}: {e_sup}")
                finally:
                    if p_conn:
                        p_conn.close()

            await loop.run_in_executor(None, _sync_supabase)
        except Exception as e:
            logger.error(f"Error auto-syncing member {user_display_name} to sheet: {e}")




class CustomStartTimeModal(discord.ui.Modal):
    def __init__(self, setup_view):
        super().__init__(title="Custom Start Time Setup")
        self.setup_view = setup_view
        self.start_time_input = discord.ui.TextInput(
            label="Event Start Time (GMT+8)",
            placeholder="e.g. 20:30 (8:30 PM GMT+8) or 19:45 GMT+8",
            required=True,
            max_length=60
        )
        self.add_item(self.start_time_input)

    async def on_submit(self, interaction: discord.Interaction):
        if hasattr(self.setup_view, "on_modal_submit"):
            self.setup_view.on_modal_submit()
        c_time = self.start_time_input.value.strip()
        if "GMT" not in c_time.upper() and "+8" not in c_time:
            c_time += " GMT+8"
        self.setup_view.selected_start_time = c_time
        await interaction.response.send_message(f"✅ Event Start Time set to **'{c_time}'**!", ephemeral=True)


class MemberHistoryLookupModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="Member Attendance History Search")
        self.member_input = discord.ui.TextInput(
            label="Member IGN or Discord Name",
            placeholder="e.g. Incenity, Meowi, @user",
            required=True,
            max_length=60
        )
        self.add_item(self.member_input)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        m_query = self.member_input.value.strip()

        ign_map = database.get_member_ign_map()
        target_name = m_query
        for k, v in ign_map.items():
            if m_query.lower() in (k, v.get("username", "").lower(), v.get("ign", "").lower()):
                target_name = v.get("ign") or m_query
                break

        loop = asyncio.get_event_loop()
        res = await loop.run_in_executor(None, sheets_service.get_member_multi_column_history, target_name)

        if not res.get("success"):
            await interaction.followup.send(f"❌ Could not locate member **'{m_query}'** in guild roster.", ephemeral=True)
            return

        m_name = res.get("member_name", target_name)
        tab_name = res.get("tab_name", "Roster")
        rate_pct = res.get("rate_pct", 0.0)
        attended_count = res.get("attended_count", 0)
        total_events = res.get("total_events", 0)
        logs = res.get("column_logs", [])

        log_lines = []
        for entry in logs:
            status_icon = "☑️ Attending" if entry["attended"] else "🔲 Absent"
            log_lines.append(f"• **{entry['event']}**: {status_icon}")

        desc_header = (
            f"**Roster Tab**: `{tab_name}`\n"
            f"📊 **Overall Attendance Rate**: `{rate_pct}%` ({attended_count}/{total_events} Events Attended)\n"
            f"❌ **Total Absences**: `{res.get('absent_count', 0)} Events Missed`\n\n"
            f"**Event Column Breakdown**:\n"
        )
        max_desc_len = 4000
        available_len = max_desc_len - len(desc_header) - 100

        truncated_count = 0
        kept_lines = []
        current_len = 0
        for idx, line in enumerate(log_lines):
            line_len = len(line) + 1
            if current_len + line_len > available_len:
                truncated_count = len(log_lines) - idx
                break
            kept_lines.append(line)
            current_len += line_len

        if truncated_count > 0:
            kept_lines.append(f"\n*...and {truncated_count} more events (truncated for length).*")

        history_str = "\n".join(kept_lines) if kept_lines else "*No event columns recorded yet.*"

        embed = discord.Embed(
            title=f"📜 ATTENDANCE HISTORY — {m_name}",
            description=f"{desc_header}{history_str}",
            color=discord.Color.green() if rate_pct >= 75 else discord.Color.orange()
        )
        embed.set_footer(text="AHC Multi-Column Attendance Engine • Real-Time Matrix Tracker")
        await interaction.followup.send(embed=embed, ephemeral=True)


class AttendanceSetupView(EphemeralAutoCloseView):
    def __init__(
        self,
        channel_id: int,
        guild: Optional[discord.Guild] = None,
        return_to_admin: bool = False,
        interaction: Optional[discord.Interaction] = None,
    ):
        super().__init__(timeout=60, interaction=interaction)
        self.channel_id = channel_id
        self.guild = guild
        self.return_to_admin = return_to_admin
        self.selected_event = "Guild League Tuesday"
        self.selected_tab = "auto"
        self.selected_start_time = "20:00 (8:00 PM GMT+8)"
        self.selected_close_time = "21:00 (9:00 PM GMT+8)"
        self.selected_target_channel_id = channel_id

        event_options = [
            discord.SelectOption(label="⚔️ Guild League Tuesday", value="Guild League Tuesday", description="Tuesday Guild League Event", default=True),
            discord.SelectOption(label="⚔️ Guild League Thursday", value="Guild League Thursday", description="Thursday Guild League Event"),
            discord.SelectOption(label="🏰 Siege / WOE Sunday", value="Siege", description="Sunday Siege / War of Emperium"),
            discord.SelectOption(label="✏️ Custom Event Name...", value="CUSTOM", description="Type a custom event title (War of Emperium, etc.)"),
            discord.SelectOption(label="🤖 Sync Raid-Helper Post", value="RAID_HELPER", description="Auto-scan Raid-Helper embed in channel")
        ]

        g_id = guild.id if guild else 0
        db_map = database.get_guild_division_roles(g_id)

        div1_name = db_map.get("div1_name", "Elite Field ROW")
        div1_tab = db_map.get("div1_tab", "Elite")
        div2_name = db_map.get("div2_name", "Sub Field ROW")
        div2_tab = db_map.get("div2_tab", "Sub")

        div1_count = 0
        div2_count = 0
        if guild:
            r1 = find_guild_role(guild, div1_name)
            r2 = find_guild_role(guild, div2_name)
            if r1:
                div1_count = len([m for m in guild.members if r1 in m.roles and not m.bot])
            if r2:
                div2_count = len([m for m in guild.members if r2 in m.roles and not m.bot])

        div_options = [
            discord.SelectOption(label="🤖 Auto-Detect (from Channel)", value="auto", description="Auto-detect by channel name", default=True),
            discord.SelectOption(label=f"⚔️ {div1_name[:32]} ({div1_count} Members)", value="Elite", description=f"Roster: '{div1_tab}'"),
            discord.SelectOption(label=f"🛡️ {div2_name[:32]} ({div2_count} Members)", value="Sub", description=f"Roster: '{div2_tab}'")
        ]

        start_time_options = [
            discord.SelectOption(label="🕒 19:00 (7:00 PM GMT+8)", value="19:00 (7:00 PM GMT+8)", description="Starts at 7:00 PM GMT+8"),
            discord.SelectOption(label="🕒 20:00 (8:00 PM GMT+8)", value="20:00 (8:00 PM GMT+8)", description="Starts at 8:00 PM GMT+8", default=True),
            discord.SelectOption(label="🕒 21:00 (9:00 PM GMT+8)", value="21:00 (9:00 PM GMT+8)", description="Starts at 9:00 PM GMT+8"),
            discord.SelectOption(label="🕒 22:00 (10:00 PM GMT+8)", value="22:00 (10:00 PM GMT+8)", description="Starts at 10:00 PM GMT+8"),
            discord.SelectOption(label="🕒 23:00 (11:00 PM GMT+8)", value="23:00 (11:00 PM GMT+8)", description="Starts at 11:00 PM GMT+8"),
            discord.SelectOption(label="✏️ Custom Start Time...", value="CUSTOM_TIME", description="Type custom time (20:30 GMT+8, etc.)")
        ]


        evt_select = discord.ui.Select(placeholder="📅 Select Event Type...", options=event_options, row=0)
        evt_select.callback = self.event_cb
        self.add_item(evt_select)

        div_select = discord.ui.Select(placeholder="🛡️ Select Roster Tab...", options=div_options, row=1)
        div_select.callback = self.div_cb
        self.add_item(div_select)

        time_select = discord.ui.Select(placeholder="🕒 Select Event Start Time...", options=start_time_options, row=2)
        time_select.callback = self.time_cb
        self.add_item(time_select)

    async def event_cb(self, interaction: discord.Interaction):
        val = interaction.data["values"][0]
        if val == "CUSTOM":
            self.selected_event = "CUSTOM"
            await interaction.response.send_modal(CustomEventModal(self))
        else:
            self.selected_event = val
            await interaction.response.defer()

    async def div_cb(self, interaction: discord.Interaction):
        self.selected_tab = interaction.data["values"][0]
        await interaction.response.defer()

    async def time_cb(self, interaction: discord.Interaction):
        val = interaction.data["values"][0]
        if val == "CUSTOM_TIME":
            self.selected_start_time = "CUSTOM_TIME"
            await self.on_modal_open(interaction, CustomStartTimeModal(self))
        else:
            self.selected_start_time = val
            await interaction.response.defer()

    @discord.ui.button(label="📜 View Member History", style=discord.ButtonStyle.secondary, row=3)
    async def view_history(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.on_modal_open(interaction, MemberHistoryLookupModal())

    @discord.ui.button(label="🚀 Launch Interactive Panel", style=discord.ButtonStyle.success, row=3)
    async def launch_panel(self, interaction: discord.Interaction, button: discord.ui.Button):

        if self.selected_event == "CUSTOM":
            await self.on_modal_open(interaction, CustomEventModal(self))
            return

        if self.selected_start_time == "CUSTOM_TIME":
            await self.on_modal_open(interaction, CustomStartTimeModal(self))
            return

        target_chan = (interaction.guild.get_channel(self.selected_target_channel_id) if interaction.guild else None) or interaction.channel

        sel_event = self.selected_event
        if "polarity" in sel_event.lower():
            sheet_tab = "Polarity Zone"
        elif self.selected_tab == "auto":
            sheet_tab = "Elite" if "sub" not in (getattr(target_chan, "name", "") or "").lower() else "Sub"
        else:
            sheet_tab = self.selected_tab

        if sel_event == "RAID_HELPER":
            await interaction.response.edit_message(content="⏳ **Scanning channel for latest Raid-Helper embed...**", embed=None, view=None)
            target_msg = None
            async for msg in target_chan.history(limit=50):
                if msg.embeds:
                    emb = msg.embeds[0]
                    emb_text = (str(emb.title or "") + " " + str(emb.author.name if emb.author else "") + " " + str(emb.description or "")).lower()
                    if "attendance" in emb_text or "accepted" in emb_text or "raid-helper" in str(getattr(msg.author, "name", "")).lower() or "accepted (" in emb_text:
                        target_msg = msg
                        break

            if not target_msg or not target_msg.embeds:
                await interaction.edit_original_response(content="❌ Could not find any recent Raid-Helper attendance post in this channel.")
                return

            target_embed = target_msg.embeds[0]
            parsed_data = parse_raid_helper_embed(target_embed, guild=interaction.guild)
            accepted_members = parsed_data.get("accepted", [])
            if not accepted_members:
                await interaction.edit_original_response(content="⚠️ No accepted members found in the specified Raid-Helper embed.")
                return

            embed = discord.Embed(
                title=f"🤖 RAID-HELPER POST FOUND: {parsed_data.get('event_title', 'Guild Event')}",
                description=(
                    f"**Date/Time**: {parsed_data.get('date_str') or 'N/A'}\n"
                    f"**Host**: {parsed_data.get('host', 'Unknown')}\n"
                    f"**Channel**: {target_chan.mention}\n"
                    f"**Accepted Count**: `{len(accepted_members)}`\n"
                    f"**Tentative / Maybe**: `{len(parsed_data.get('maybe', []))}`\n"
                    f"**Declined / Absent**: `{len(parsed_data.get('declined', []))}`\n\n"
                    f"✅ Scanned successfully! Use `/attendance` with the message link or column option to sync directly to sheets/database."
                ),
                color=discord.Color.green()
            )
            sample_accepted = accepted_members[:15]
            val = "\n".join(sample_accepted)
            if len(accepted_members) > 15:
                val += f"\n*...and {len(accepted_members) - 15} more members.*"
            embed.add_field(name="Accepted Members Sample", value=val[:1020], inline=False)
            await interaction.edit_original_response(content=None, embed=embed)
            return

        import services.loa_parser as loa_parser

        close_time_str = "21:00 (9:00 PM GMT+8)"
        event_date_utc7 = loa_parser.resolve_scheduled_event_date_utc7(sel_event)
        discord_guild_id = (
            interaction.guild.id
            if interaction.guild
            else int(getattr(config, "GUILD_ID", 0) or 0)
        )

        loop = asyncio.get_event_loop()
        pg_event_id, guild_uuid = await loop.run_in_executor(
            None,
            create_attendance_panel_event_in_supabase,
            sel_event,
            sheet_tab,
            event_date_utc7,
            self.selected_start_time,
        )
        event_key = pg_event_id or f"local:{uuid.uuid4().hex}"

        if discord_guild_id:
            database.register_attendance_signup_panel(
                event_key=event_key,
                discord_guild_id=discord_guild_id,
                event_title=sel_event,
                sheet_tab=sheet_tab,
                pg_event_id=pg_event_id,
                channel_id=getattr(target_chan, "id", None),
                event_date_utc7=event_date_utc7,
                start_time=self.selected_start_time,
                close_time=close_time_str,
            )

        view = InteractiveAttendanceView(
            event_title=sel_event,
            host_mention=interaction.user.mention,
            sheet_tab=sheet_tab,
            start_time=self.selected_start_time,
            close_time=close_time_str,
            event_id=pg_event_id,
            event_key=event_key,
            guild_uuid=guild_uuid,
            discord_guild_id=discord_guild_id or None,
            event_date_utc7=event_date_utc7,
        )
        embed = view.get_embed()

        sent_msg = await target_chan.send(embed=embed, view=view)
        if getattr(interaction, "client", None) and getattr(sent_msg, "id", None):
            try:
                interaction.client.add_view(view, message_id=sent_msg.id)
            except Exception:
                pass
        if discord_guild_id and getattr(sent_msg, "id", None):
            database.register_attendance_signup_panel(
                event_key=event_key,
                discord_guild_id=discord_guild_id,
                event_title=sel_event,
                sheet_tab=sheet_tab,
                pg_event_id=pg_event_id,
                channel_id=getattr(target_chan, "id", None),
                message_id=sent_msg.id,
                event_date_utc7=event_date_utc7,
                start_time=self.selected_start_time,
                close_time=close_time_str,
            )
        await interaction.response.edit_message(content=f"✅ Created Attendance Panel for **{sel_event}** in {target_chan.mention} (`{sheet_tab} Tab`)!", embed=None, view=None)






class AttendanceDashboardView(discord.ui.View):
    def __init__(self, result_data: dict, guild: Optional[discord.Guild] = None):
        super().__init__(timeout=86400)  # Active for 24 hours
        self.result_data = result_data
        # Dashboard view initialization

    @discord.ui.button(label="📩 Ping Officers", style=discord.ButtonStyle.primary, custom_id="att_ping_officers")
    async def ping_officers(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Only Officers can ping officers.", ephemeral=True)
            return

        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        missing_by_officer = self.result_data.get("missing_by_officer", {})
        if not missing_by_officer:
            await interaction.followup.send("✅ All officers have 100% squad attendance!", ephemeral=True)
            return

        # Map officer name strings to server members if possible
        pings = []
        for off_name, missing_list in missing_by_officer.items():
            if not missing_list:
                continue

            # Search member matching officer name
            target_mem = None
            if interaction.guild:
                for m in interaction.guild.members:
                    if m.name.lower() == off_name.lower() or m.display_name.lower() == off_name.lower():
                        target_mem = m
                        break

            mention = target_mem.mention if target_mem else f"**@{off_name}**"
            names = ", ".join(missing_list)
            pings.append(f"🛡️ {mention} — Please PM missing members: **{names}**")

        report_msg = "📢 **OFFICER REMINDER NOTIFICATION**\n" + "\n".join(pings)
        await interaction.channel.send(report_msg)
        await interaction.followup.send("✅ Officer reminders sent to channel!", ephemeral=True)

    @discord.ui.button(label="📜 View Member History", style=discord.ButtonStyle.secondary, custom_id="att_view_member_history")
    async def view_member_history(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(MemberHistoryLookupModal())

    @discord.ui.button(label="📈 Weekly Stats", style=discord.ButtonStyle.secondary, custom_id="att_weekly_stats")

    async def weekly_stats(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        synced = self.result_data.get("synced_count", 0)
        total = self.result_data.get("total_roster_count", 0)
        rate = round((synced / total * 100), 1) if total > 0 else 0

        embed = discord.Embed(
            title="📈 Guild Attendance Rate",
            description=f"**Current Event Rate**: `{rate}%` ({synced}/{total} Present)\n\n*Detailed historical analytics available in your guild attendance records.*",
            color=discord.Color.blue()
        )
        await interaction.followup.send(embed=embed, ephemeral=True)


def run_automap_for_guild(guild: discord.Guild, target_role: Optional[Union[discord.Role, discord.Object]] = None, progress_callback=None) -> dict:
    """Scans guild members (filtered by target_role if provided) and auto-matches them to Google Sheet IGNs."""
    try:
        roster_data = sheets_service.get_sheet_roster_divisions()
        roster_divisions = roster_data.get("divisions", {})

        all_sheet_igns = set()
        if isinstance(roster_divisions, dict):
            for k, v in roster_divisions.items():
                if isinstance(v, list):
                    all_sheet_igns.update(v)

        ign_lookup = {}
        for ign in all_sheet_igns:
            clean_ign = str(ign).strip()
            ign_lookup[clean_ign.lower()] = clean_ign
            p_clean = sheets_service.clean_pilot_name(clean_ign).strip().lower()
            if p_clean:
                ign_lookup[p_clean] = clean_ign
            norm_ign = normalize_unicode_name(clean_ign).lower()
            if norm_ign:
                ign_lookup[norm_ign] = clean_ign

        role_obj = None
        if target_role:
            t_id = getattr(target_role, "id", None)
            if t_id and guild:
                role_obj = guild.get_role(int(t_id))
            if not role_obj and isinstance(target_role, discord.Role):
                role_obj = target_role

        members_data_for_sheet = []

        if role_obj:
            target_members = [m for m in guild.members if not m.bot and role_obj in m.roles]
        else:
            db_map = database.get_guild_division_roles(guild.id)
            div1_name = db_map.get("div1_name", "Elite Field ROW")
            div2_name = db_map.get("div2_name", "Sub Field ROW")

            main_guild_role = (
                guild.get_role(config.MEMBER_ROLE_ID)
                or find_guild_role(guild, "Member - RONW")
                or find_guild_role(guild, "AHC - RO: The New World")
                or find_guild_role(guild, "AHC - ROW")
            )
            ign_map = database.get_member_ign_map()

            target_members = []
            for m in guild.members:

                if m.bot:
                    continue
                if main_guild_role and main_guild_role not in m.roles:
                    m_info = ign_map.get(str(m.id)) or {}
                    ign_v = m_info.get("ign") or m.display_name
                    cls_v = m_info.get("class") or get_member_class_role(m)
                    members_data_for_sheet.append({
                        "user_id": m.id,
                        "username": m.name,
                        "display_name": m.display_name,
                        "ign": ign_v,
                        "class_role": cls_v,
                        "status": "Left Guild"
                    })
                else:
                    target_members.append(m)

        mapped_count = 0
        mapped_list = []
        unmapped_list = []
        total_members = len(target_members)

        existing_sheet_map = {}
        if role_obj:
            tab_data = sheets_service.get_role_tab_member_map(role_obj.name)
            if tab_data.get("success"):
                existing_sheet_map = tab_data.get("id_to_ign", {})

        k_grid_map = sheets_service.get_k_grid_class_map()


        for idx, m in enumerate(target_members, start=1):

            if progress_callback and (idx % 10 == 0 or idx == total_members):
                try:
                    progress_callback(idx, total_members)
                except Exception:
                    pass

            disp_name = m.display_name.strip()
            user_name = m.name.strip()
            norm_disp = normalize_unicode_name(disp_name)

            # Extract bracket candidates e.g. Ahps(ekupSPICY) -> ["ekupSPICY", "Ahps"]
            bracket_match = re.search(r"([^\(\[\{]+)[\(\[\{]([^\)\]\}\}]+)[\)\]\}]", disp_name)
            candidates = [disp_name.lower(), norm_disp.lower(), sheets_service.clean_pilot_name(disp_name).lower(), user_name.lower()]

            extracted_ign = None
            if bracket_match:
                prefix = bracket_match.group(1).strip()
                inside = bracket_match.group(2).strip()
                extracted_ign = inside if len(inside) >= 2 and not inside.lower().startswith("pilot") else prefix
                candidates.insert(0, inside.lower())
                candidates.insert(1, prefix.lower())

            matched_ign = None

            # Check if officer typed a manual IGN directly in Google Sheets Column C
            manual_sheet_ign = existing_sheet_map.get(str(m.id))
            if manual_sheet_ign and manual_sheet_ign.lower() not in ("unmapped", "pending", disp_name.lower()):
                matched_ign = manual_sheet_ign
            else:
                for candidate in candidates:
                    if candidate in ign_lookup:
                        matched_ign = ign_lookup[candidate]
                        break

                if not matched_ign:
                    existing_map = database.get_member_mapping(m.id)
                    if existing_map and existing_map.get("ign"):
                        matched_ign = existing_map.get("ign")

            final_ign = matched_ign if matched_ign else (extracted_ign or disp_name)
            has_verified_ign = bool(matched_ign and str(matched_ign).strip() and str(matched_ign).strip().lower() not in ("unmapped", "pending", "n/a"))
            c_role = get_member_class_role(m)
            if not c_role or c_role.lower() in ("n/a", "none", ""):
                norm_dname = sheets_service.normalize_ign_string(disp_name)
                norm_mname = sheets_service.normalize_ign_string(user_name)
                norm_fign = sheets_service.normalize_ign_string(final_ign)
                c_role = (
                    k_grid_map.get(norm_fign) or
                    k_grid_map.get(norm_dname) or
                    k_grid_map.get(norm_mname) or
                    k_grid_map.get(final_ign.lower()) or
                    k_grid_map.get(disp_name.lower()) or
                    "N/A"
                )


            has_role = bool(c_role and c_role.lower() not in ("n/a", "none", ""))
            is_mapped = bool(has_verified_ign and has_role)

            if is_mapped:
                database.register_member_ign(user_id=m.id, ign=matched_ign, username=user_name)
                if c_role and c_role != "N/A":
                    database.update_member_class(m.id, c_role)
                mapped_count += 1
                mapped_list.append(f"• {m.mention} ➔ `{matched_ign}` (`{c_role}`)")
            else:
                unmapped_list.append(f"• {m.mention} (`{disp_name}`)")

            members_data_for_sheet.append({
                "user_id": m.id,
                "username": user_name,
                "display_name": disp_name,
                "ign": matched_ign if has_verified_ign else "Unmapped",
                "class_role": c_role,
                "status": "Mapped" if is_mapped else "Pending"
            })






        sheet_sync_res = sheets_service.sync_role_members_to_sheet("Mapping", members_data_for_sheet)


        return {
            "success": True,
            "target_role_name": role_obj.name if role_obj else None,
            "mapped_count": mapped_count,
            "mapped_list": mapped_list,
            "unmapped_list": unmapped_list,
            "total_scanned": total_members,
            "sheet_sync": sheet_sync_res
        }
    except Exception as e:
        logger.error(f"Error in run_automap_for_guild: {e}")
        return {"success": False, "error": str(e), "mapped_count": 0, "mapped_list": [], "unmapped_list": [], "total_scanned": 0}


class AutoMapRoleSelectView(discord.ui.View):
    def __init__(self, cog: "AttendanceCog", sync_classes: bool = False):
        super().__init__(timeout=180)
        self.cog = cog
        self.sync_classes = sync_classes
        self.selected_role = None

    @discord.ui.select(
        cls=discord.ui.RoleSelect,
        placeholder="Select Discord Role to Map & Sync to Guild Roster...",
        min_values=1,
        max_values=1,
        row=0
    )
    async def select_role_callback(self, interaction: discord.Interaction, select: discord.ui.RoleSelect):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Only Officers can run automap.", ephemeral=True)
            return

        self.selected_role = select.values[0]
        self.continue_btn.disabled = False

        embed = discord.Embed(
            title="⚡ Auto-Map Role Selector",
            description=f"Selected Role: {self.selected_role.mention}\n\n"
                        f"Click **`▶️ Continue & Start Auto-Map`** below to start, or select a different role if you misclicked.",
            color=discord.Color.blue()
        )
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="▶️ Continue & Start Auto-Map", style=discord.ButtonStyle.success, disabled=True, row=1)
    async def continue_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Only Officers can run automap.", ephemeral=True)
            return

        if not self.selected_role:
            await interaction.response.send_message("❌ Please select a role first.", ephemeral=True)
            return

        for item in self.children:
            item.disabled = True

        embed = discord.Embed(
            title="⚡ Auto-Mapping Initiated",
            description=f"Starting scan for {self.selected_role.mention}..." + ("\nClass role auto-map will follow automatically." if self.sync_classes else ""),
            color=discord.Color.green()
        )
        await interaction.response.edit_message(embed=embed, view=self)
        await self.cog.process_automap(interaction, self.selected_role)
        if self.sync_classes:
            cat_view = AutoMapCategorySelectView(self.cog)
            await cat_view.automap_classes(interaction, None)

async def build_lineup_embed(target_tab: str = "Elite") -> discord.Embed:
    """Builds the 5-man party lineup embed for Elite or Sub division."""
    res = await sheets_service.get_structured_party_layout_async(sheet_tab=target_tab)
    if not res.get("success"):
        err = res.get("error", "Unknown error")
        return discord.Embed(
            title=f"❌ Error Loading {target_tab.upper()} Lineup",
            description=f"Could not load party grid: {err}",
            color=discord.Color.red()
        )

    parties = res.get("parties", [])
    if not parties:
        return discord.Embed(
            title=f"⚠️ {target_tab.upper()} Lineup Empty",
            description="No party grid cards found in the roster database.",
            color=discord.Color.gold()
        )

    embed = discord.Embed(
        title=f"📋 GUILD LINEUP — {target_tab.upper()} DIVISION",
        description=f"**Lineup Division**: `{target_tab}` | **Total Parties**: `{len(parties)}` squads\n"
                    f"*Official 5-man party groups from Master Lineup*",
        color=discord.Color.blue() if target_tab == "Elite" else discord.Color.purple()
    )

    max_party_fields = 25
    if len(parties) > max_party_fields:
        parties_to_display = parties[:24]
        overflow_parties = parties[24:]
    else:
        parties_to_display = parties
        overflow_parties = []

    for p in parties_to_display:
        g_name = p["group"]
        members = p.get("members", [])

        if not members:
            m_text = "*Empty Party Slot*"
        else:
            lines = []
            for m in members:
                leader_flag = " 👑 *(Party Leader)*" if m["is_leader"] else ""
                icon_str = f"`{m['class_icon']}` " if m.get("class_icon") else ""
                lines.append(f"└ {icon_str}**{m['ign']}**{leader_flag}")
            m_text = "\n".join(lines)
            if len(m_text) > 1020:
                m_text = m_text[:1000] + "\n*...truncated*"

        embed.add_field(
            name=f"🛡️ **{g_name}** ({len(members)}/5)",
            value=m_text,
            inline=True
        )

    if overflow_parties:
        overflow_lines = []
        for p in overflow_parties:
            g_name = p.get("group", "Party")
            m_count = len(p.get("members", []))
            overflow_lines.append(f"• **{g_name}** ({m_count}/5)")
        overflow_text = "\n".join(overflow_lines)
        if len(overflow_text) > 1020:
            overflow_text = overflow_text[:1000] + "\n*...and more*"
        embed.add_field(
            name=f"🛡️ **Remaining Parties** ({len(overflow_parties)})",
            value=overflow_text,
            inline=False
        )

    embed.set_footer(text=f"AHC Attendance Bot • {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    return embed


class HelpLineupView(EphemeralAutoCloseView):
    def __init__(self):
        super().__init__(timeout=60)

    @discord.ui.button(label="🛡️ Elite Division", style=discord.ButtonStyle.primary, emoji="🛡️")
    async def elite_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        embed = await build_lineup_embed("Elite")
        await interaction.followup.send(embed=embed, ephemeral=True)

    @discord.ui.button(label="⚔️ Sub Division", style=discord.ButtonStyle.secondary, emoji="⚔️")
    async def sub_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        embed = await build_lineup_embed("Sub")
        await interaction.followup.send(embed=embed, ephemeral=True)


class HelpCategorySelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="1. Member Commands (/profile, /rank, /help)", value="1", emoji="👤", description="Check character stats, rank, and party lineup"),
            discord.SelectOption(label="2. Officer Roster Tools (/roster)", value="2", emoji="🛡️", description="Manage Elite vs Sub divisions, roles & mappings"),
            discord.SelectOption(label="3. Officer Admin & VC Audit (/vc, /admin)", value="3", emoji="🛠️", description="VC attendance audit, panels, and metrics")
        ]
        super().__init__(placeholder="📖 Select a Command Guide Section...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        page = int(self.values[0])
        self.view.current_page = page
        embed = self.view.build_embed(page)
        self.view.update_buttons()
        await interaction.response.edit_message(embed=embed, view=self.view)


class HelpPaginationView(EphemeralAutoCloseView):
    def __init__(self):
        super().__init__(timeout=60)
        self.current_page = 1
        self.total_pages = 3
        self.add_item(HelpCategorySelect())

    def update_buttons(self):
        self.prev_button.disabled = (self.current_page == 1)
        self.next_button.disabled = (self.current_page == self.total_pages)
        self.page_indicator.label = f"Page {self.current_page}/{self.total_pages}"

    def build_embed(self, page: int) -> discord.Embed:
        if page == 1:
            embed = discord.Embed(
                title="📖 LUNARIS BOT GUIDE — Page 1/3: 👤 Member Commands",
                description=(
                    "Clean, streamlined commands available to all guild members:\n\n"
                    "🔹 **`/profile`** — **Character Profile & Screenshot Scanner**\n"
                    "└ **Function**: View your combat profile card or attach up to 5 screenshots to auto-scan stats.\n"
                    "└ **Interactive Controls**: Click **Leaderboard** on your card to view Top 10 rankings, or use in-place edit buttons for Stats, Gear, Class, and Role.\n"
                    "└ **Self-Service**: Update your IGN or Job anytime via the buttons in `#character-settings`.\n\n"
                    "🔹 **`/rank`** — **Guild Level, Activity & EXP**\n"
                    "└ **Function**: Check your activity rank, voice hours, and total messages.\n"
                    "└ **Interactive Controls**: Click the **🏆 Guild Leaderboard** button to view the Top 10 most active members!\n\n"
                    "🔹 **`/help`** — **Interactive Command Manual**\n"
                    "└ **Function**: Displays this 3-page guide anytime.\n"
                    "└ **Quick Action**: Click **⚔️ View Guild Lineup** below to check Elite & Sub party squads!"
                ),
                color=discord.Color.blue()
            )
        elif page == 2:
            embed = discord.Embed(
                title="📖 LUNARIS BOT GUIDE — Page 2/3: 🛡️ Officer Roster Tools (`/roster`)",
                description=(
                    "Officer commands to manage members, roles, and event attendance:\n\n"
                    "🔹 **`/roster map`** — **Map Member IGN & Class**\n"
                    "└ **Parameters**: `member`, `ign`, `class_name`.\n"
                    "└ **Behavior**: Assigns matching class role, strips old class under 1-class exclusivity, and syncs guild records.\n\n"
                    "🔹 **`/roster automap`** — **Batch Auto-Match Server Members**\n"
                    "└ **Function**: Scans member nicknames and matches them to Guild Roster IGNs automatically.\n\n"
                    "🔹 **`/roster unmap`** — **Unmap Member & Mark Left Guild**\n"
                    "└ **Function**: Strips guild roles in Discord and updates status to `Left Guild` in Guild Roster.\n\n"
                    "🔹 **`/roster role`** — **Division & Class Role Dashboard**\n"
                    "└ **Function**: Opens mass role sync, conflict detection, and division transfer controls.\n\n"
                    "🔹 **`/roster attendance`** — **Raid-Helper Event Attendance Sync**\n"
                    "└ **Function**: Reads Raid-Helper event posts and syncs attendance to Guild Records with missing member alerts.\n\n"
                    "🔹 **`/roster sync`** — **Sync Member Names**\n"
                    "└ **Function**: Updates member names from the guild roster."
                ),
                color=discord.Color.purple()
            )
        else:
            embed = discord.Embed(
                title="📖 LUNARIS BOT GUIDE — Page 3/3: 🛠️ Admin & Voice Audit (`/vc` & `/admin`)",
                description=(
                    "Officer and administration tools:\n\n"
                    "🔹 **`/vc`** — **[STANDALONE] Voice Channel Attendance Audit**\n"
                    "└ **Function**: Spawns the interactive live voice channel attendance audit panel to cross-reference connected members against guild roster lists during WoE / raids.\n\n"
                    "🔹 **`/admin dashboard`** — **Officer & Admin Control Panel**\n"
                    "└ **Function**: Opens the control panel for onboarding settings, staff roles, and audit counters.\n\n"
                    "🔹 **`/admin panel`** — **Spawn Permanent Button Panels**\n"
                    "└ **Panels**: `Onboarding Ticket Panel`, `DPS Submissions Panel`, or `Utility Submissions Panel`.\n\n"
                    "🔹 **`/admin metrics`** — **Character Scanner Volume & Quota**\n"
                    "└ **Function**: Displays screenshot scan volume, quota usage, and duplicate cache metrics."
                ),
                color=discord.Color.gold()
            )
        embed.set_footer(text=f"LUNARIS Guild Bot • Page {page}/4 • Use ▶️ Next Page or Dropdown below to flip pages")
        return embed

    @discord.ui.button(label="◀️ Previous Page", style=discord.ButtonStyle.secondary, custom_id="help_prev_btn", disabled=True, row=1)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.current_page > 1:
            self.current_page -= 1
            self.update_buttons()
            embed = self.build_embed(self.current_page)
            await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Page 1/4", style=discord.ButtonStyle.primary, custom_id="help_page_indicator", disabled=True, row=1)
    async def page_indicator(self, interaction: discord.Interaction, button: discord.ui.Button):
        pass

    @discord.ui.button(label="▶️ Next Page", style=discord.ButtonStyle.secondary, custom_id="help_next_btn", row=1)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.current_page < self.total_pages:
            self.current_page += 1
            self.update_buttons()
            embed = self.build_embed(self.current_page)
            await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="⚔️ View Guild Lineup", style=discord.ButtonStyle.success, custom_id="help_lineup_btn", emoji="⚔️", row=2)
    async def lineup_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = HelpLineupView()
        await interaction.response.send_message(
            "📋 **Select Division Lineup to view** (Elite or Sub party squads):",
            view=view,
            ephemeral=True
        )


class AttendanceConfirmView(discord.ui.View):
    def __init__(self, column_label: str, cross_ref_data: dict):
        super().__init__(timeout=600)
        self.column_label = column_label
        self.cross_ref_data = cross_ref_data
        self.is_saved = False
        self._confirm_in_progress = False

    @discord.ui.button(label="✅ Confirm & Record Attendance", style=discord.ButtonStyle.success, custom_id="btn_confirm_att_sheet")
    async def confirm_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Only Officers can confirm attendance saves.", ephemeral=True)
            return

        if self.is_saved or self._confirm_in_progress:
            await interaction.response.send_message("ℹ️ This attendance scan has already been processed or is currently saving.", ephemeral=True)
            return

        self._confirm_in_progress = True
        await interaction.response.defer(ephemeral=True)
        import services.attendance_ocr as attendance_ocr
        import services.gl_absent_sync as gl_absent_sync

        try:
            loop = asyncio.get_event_loop()
            res = await loop.run_in_executor(
                None,
                attendance_ocr.sync_attendance_to_sheet,
                self.column_label,
                self.cross_ref_data.get("member_statuses", {}),
                self.cross_ref_data.get("member_notes", {})
            )
            if isinstance(res, dict) and res.get("success") is False:
                raise RuntimeError(str(res.get("error") or "Attendance sheet save failed."))

            pending_actions = list(self.cross_ref_data.get("pending_loa_db_actions") or [])
            if pending_actions:
                await loop.run_in_executor(
                    None,
                    gl_absent_sync.apply_pending_loa_db_actions,
                    pending_actions,
                    True,
                )

            self.is_saved = True
            for child in self.children:
                child.disabled = True

            embed = discord.Embed(
                title=f"✅ ATTENDANCE RECORDED — {self.column_label}",
                description=(
                    f"**Guild Attendance Records Updated**!\n\n"
                    f"• **Target Column**: `{self.column_label}` (Column {res.get('col_idx') if isinstance(res, dict) else 'N/A'})\n"
                    f"• **Members Synced**: `{res.get('updated_rows') if isinstance(res, dict) else 0}` / `{self.cross_ref_data.get('total_members')}`\n"
                    f"• **Present**: `{self.cross_ref_data.get('present_count')}`\n"
                    f"• **Late**: `{self.cross_ref_data.get('late_count')}`\n"
                    f"• **Incomplete**: `{self.cross_ref_data.get('incomplete_count')}`\n"
                    f"• **Excused (LOA)**: `{self.cross_ref_data.get('excused_count')}`\n"
                    f"• **Absent (Unexcused)**: `{self.cross_ref_data.get('absent_count')}`\n"
                    f"• **Cell Notes**: Attached exact LOA reasons/ETAs as hover tooltips\n\n"
                    f"💡 *Tip: Any member who was idling/inactive can be manually set to **AFK** via the roster dropdown!*"
                ),
                color=discord.Color.green()
            )
            try:
                await interaction.edit_original_response(embed=embed, view=self)
            except Exception:
                if interaction.message:
                    await interaction.message.edit(embed=embed, view=self)
        except Exception as exc_save:
            logger.error(f"Failed confirming attendance save for {self.column_label}: {exc_save}", exc_info=True)
            await interaction.followup.send(
                "❌ Failed to save attendance records; no partial database state was committed. Please try again.",
                ephemeral=True,
            )
        finally:
            self._confirm_in_progress = False

    @discord.ui.button(label="❌ Discard", style=discord.ButtonStyle.secondary, custom_id="btn_discard_att_sheet")
    async def discard_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Only Officers can discard attendance scans.", ephemeral=True)
            return

        if self.is_saved or self._confirm_in_progress:
            await interaction.response.send_message("ℹ️ This attendance scan has already been processed.", ephemeral=True)
            return

        self.is_saved = True
        if isinstance(self.cross_ref_data, dict):
            self.cross_ref_data["pending_loa_db_actions"] = []
        for child in self.children:
            child.disabled = True

        discard_embed = discord.Embed(
            title="❌ Attendance Scan Discarded",
            description=f"Attendance scan for `{self.column_label}` was discarded. No changes were written to guild records.",
            color=discord.Color.red()
        )
        try:
            await interaction.response.edit_message(content=None, embed=discard_embed, view=None)
        except Exception:
            if interaction.message:
                await interaction.message.edit(content=None, embed=discard_embed, view=None)


class AttendanceEventChoiceView(discord.ui.View):
    def __init__(self, original_message: Optional[discord.Message], author: Union[discord.User, discord.Member], attachments: List[discord.Attachment]):
        super().__init__(timeout=300)
        self.original_message = original_message
        self.author = author
        self.attachments = attachments
        self.prompt_message: Optional[discord.Message] = None
        self.is_processed = False

        # Determine game weekday in UTC+7
        now_utc7 = datetime.now(timezone(timedelta(hours=7)))
        weekday = now_utc7.weekday()

        # Row 0: All active competitive guild events with explicit scheduled target weekdays (B07-F06)
        s_gl1 = discord.ButtonStyle.primary if weekday == 1 else discord.ButtonStyle.secondary
        s_gl2 = discord.ButtonStyle.primary if weekday == 1 else discord.ButtonStyle.secondary
        s_gl_thu = discord.ButtonStyle.primary if weekday == 3 else discord.ButtonStyle.secondary
        s_siege = discord.ButtonStyle.primary if weekday == 6 else discord.ButtonStyle.secondary
        self.add_event_button("⚔️ GL Match 1 (Tue)", s_gl1, "Guild League Match 1", 0, target_weekday=1)
        self.add_event_button("⚔️ GL Match 2 (Tue)", s_gl2, "Guild League Match 2", 0, target_weekday=1)
        self.add_event_button("⚔️ GL (Thu)", s_gl_thu, "Guild League", 0, target_weekday=3)
        self.add_event_button("🏰 Siege (Sun)", s_siege, "Siege", 0, target_weekday=6)

        # Row 1: Cancel / Discard
        btn_cancel = discord.ui.Button(label="❌ Cancel / Discard", style=discord.ButtonStyle.danger, row=1)
        async def cancel_cb(interaction: discord.Interaction):
            await self.cancel_selection(interaction)
        btn_cancel.callback = cancel_cb
        self.add_item(btn_cancel)

    def add_event_button(
        self,
        label: str,
        style: discord.ButtonStyle,
        event_name: str,
        row: int,
        target_weekday: Optional[int] = None,
    ):
        btn = discord.ui.Button(label=label, style=style, row=row)
        async def cb(interaction: discord.Interaction):
            await self.process_event(interaction, event_name, target_weekday=target_weekday)
        btn.callback = cb
        self.add_item(btn)

    async def cancel_selection(self, interaction: discord.Interaction):
        if self.is_processed:
            try:
                await interaction.response.send_message("ℹ️ This screenshot prompt has already been processed.", ephemeral=True)
            except Exception:
                pass
            return
        if is_officer(interaction):
            authorized, reason = True, ""
        else:
            authorized, reason = is_commander_or_officer(interaction, scope="attendance", target_channel_id=interaction.channel_id)
        if not authorized:
            await interaction.response.send_message(reason, ephemeral=True)
            return
        self.is_processed = True
        await interaction.response.edit_message(content="❌ Attendance screenshot scan discarded.", embed=None, view=None)

    async def on_timeout(self):
        if not self.is_processed and self.prompt_message:
            try:
                await self.prompt_message.delete()
            except Exception:
                pass

    async def process_event(
        self,
        interaction: discord.Interaction,
        event_name: str,
        target_weekday: Optional[int] = None,
    ):
        if is_officer(interaction):
            authorized, reason = True, ""
        else:
            authorized, reason = is_commander_or_officer(interaction, scope="attendance", target_channel_id=interaction.channel_id)
        if not authorized:
            await interaction.response.send_message(reason, ephemeral=True)
            return

        if self.is_processed:
            await interaction.response.send_message("ℹ️ This screenshot prompt has already been processed.", ephemeral=True)
            return

        self.is_processed = True

        # 1. Immediate ACK (< 50ms) to prevent Discord timeout
        loading_embed = discord.Embed(
            title="🔍 Analyzing Attendance Screenshots...",
            description=(
                f"⚔️ **Selected Event**: `{event_name}`\n"
                f"🖼️ **Images**: `{len(self.attachments)}` screenshot(s)\n\n"
                f"⏳ *Analyzing attendance screenshots & cross-referencing Leave of Absence records... Please wait!*"
            ),
            color=discord.Color.gold()
        )
        await interaction.response.edit_message(content=None, embed=loading_embed, view=None)

        import services.loa_parser as loa_parser
        import services.attendance_ocr as attendance_ocr

        target_date_utc7 = loa_parser.resolve_scheduled_event_date_utc7(
            event_name,
            target_weekday=target_weekday,
        )
        try:
            dt = datetime.strptime(target_date_utc7, "%Y-%m-%d")
            day_str = dt.strftime("%a")
        except Exception:
            day_str = "Event"

        column_label = f"{target_date_utc7} {day_str} - {event_name}"

        image_bytes_list = []
        for att in self.attachments:
            att_size = get_attachment_size_bytes(att)
            if att_size > config.MAX_IMAGE_ATTACHMENT_BYTES:
                size_mb = att_size / (1024 * 1024)
                err_msg = f"❌ Attachment `{att.filename}` exceeds the 10MB limit ({size_mb:.1f}MB). Please crop or compress your screenshot."
                try:
                    await interaction.edit_original_response(content=err_msg, embed=None, view=None)
                except Exception:
                    if interaction.message:
                        await interaction.message.edit(content=err_msg, embed=None, view=None)
                return
            try:
                b = await att.read()
                image_bytes_list.append(b)
            except Exception as e:
                logger.warning(f"Failed reading attachment {att.filename}: {e}")

        if not image_bytes_list:
            try:
                await interaction.edit_original_response(content="❌ Failed to download screenshot attachments from Discord.", embed=None, view=None)
            except Exception:
                if interaction.message:
                    await interaction.message.edit(content="❌ Failed to download screenshot attachments from Discord.", embed=None, view=None)
            return

        loop = asyncio.get_event_loop()
        if ATTENDANCE_OCR_SEMAPHORE.locked():
            try:
                await interaction.edit_original_response(
                    content="⏳ **High Traffic Queue**: Another attendance scan is currently running. Processing your screenshots shortly...",
                    embed=loading_embed,
                    view=None
                )
            except Exception:
                pass

        try:
            async with ATTENDANCE_OCR_SEMAPHORE:
                scanned_members = await asyncio.wait_for(
                    loop.run_in_executor(
                        None,
                        attendance_ocr.extract_attendance_from_screenshots,
                        image_bytes_list
                    ),
                    timeout=75.0
                )
        except asyncio.TimeoutError:
            err_msg = "❌ **Scan Timed Out**: The OCR service did not respond within 75 seconds. Please try again with fewer or clearer screenshots."
            try:
                await interaction.edit_original_response(content=err_msg, embed=None, view=None)
            except Exception:
                if interaction.message:
                    await interaction.message.edit(content=err_msg, embed=None, view=None)
            return

        if not scanned_members:
            err_msg = (
                "❌ **Screenshot Scan Failed**: Could not extract any member rows from the uploaded screenshot(s).\n"
                "Please ensure the screenshots clearly show the in-game Guild Roster and try again."
            )
            try:
                await interaction.edit_original_response(content=err_msg, embed=None, view=None)
            except Exception:
                if interaction.message:
                    await interaction.message.edit(content=err_msg, embed=None, view=None)
            return

        cross_res = await loop.run_in_executor(
            None,
            attendance_ocr.cross_reference_attendance,
            scanned_members,
            target_date_utc7,
            event_name
        )

        total_m = cross_res.get("total_members", 150)
        p_count = cross_res.get("present_count", 0)
        l_count = cross_res.get("late_count", 0)
        i_count = cross_res.get("incomplete_count", 0)
        e_count = cross_res.get("excused_count", 0)
        a_count = cross_res.get("absent_count", 0)
        s_count = cross_res.get("scanned_count", len(scanned_members))
        m_count = cross_res.get("matched_roster_count", 0)
        unmatched_igns = cross_res.get("unmatched_scan_igns", [])
        ambiguous_igns = cross_res.get("ambiguous_scans", [])
        requires_rev = cross_res.get("requires_review", False)

        p_sample = ", ".join(cross_res.get("present_list", [])[:10])
        l_sample = ", ".join(cross_res.get("late_list", [])) or "*None*"
        i_sample = ", ".join(cross_res.get("incomplete_list", [])) or "*None*"
        e_sample = ", ".join(cross_res.get("excused_list", [])) or "*None*"
        a_sample = ", ".join(cross_res.get("absent_list", [])[:15]) or "*None*"

        review_embed = discord.Embed(
            title=f"📋 ATTENDANCE SCAN PREVIEW — {column_label}",
            description=(
                f"📅 **Event Date (UTC+7)**: `{target_date_utc7}`\n"
                f"⚔️ **Event**: `{event_name}`\n"
                f"👥 **Total Members**: `{total_m}` • 🔍 **OCR Matched**: `{m_count}/{s_count}`\n"
                f"ℹ️ *Model: Offline-screenshot audit — unobserved members without LOA default to Present.*\n\n"
                f"**Categorized Breakdown**:\n"
                f"• ✅ **Present (Active In-Game)**: `{p_count}`\n"
                f"• ⏰ **Late (Filed in LOA)**: `{l_count}`\n"
                f"• ⏳ **Incomplete (Till Perf Def in LOA)**: `{i_count}`\n"
                f"• ⚠️ **Excused (Filed Advance LOA / 50-50)**: `{e_count}`\n"
                f"• ❌ **Absent (Unexcused AWOL)**: `{a_count}`\n\n"
                f"Click **[Confirm & Record Attendance]** below to save to guild attendance records."
            ),
            color=discord.Color.orange() if requires_rev else discord.Color.blue()
        )
        if unmatched_igns or ambiguous_igns or m_count == 0:
            warn_parts = []
            if m_count == 0:
                warn_parts.append("Zero scanned rows matched canonical roster IGNs.")
            if unmatched_igns:
                warn_parts.append(f"Unmatched OCR IGNs: `{', '.join(unmatched_igns[:10])}`")
            if ambiguous_igns:
                warn_parts.append(f"Ambiguous/Colliding IGNs: `{', '.join(ambiguous_igns[:10])}`")
            review_embed.add_field(name="⚠️ OCR Coverage / Identity Review Needed", value="\n".join(warn_parts)[:1024], inline=False)

        if l_count > 0:
            review_embed.add_field(name=f"⏰ Late ({l_count})", value=l_sample[:1024], inline=False)
        if i_count > 0:
            review_embed.add_field(name=f"⏳ Incomplete ({i_count})", value=i_sample[:1024], inline=False)
        if e_count > 0:
            review_embed.add_field(name=f"⚠️ Excused ({e_count})", value=e_sample[:1024], inline=False)
        if a_count > 0:
            a_val = f"{a_sample}\n*...and {a_count - 15} more*" if a_count > 15 else a_sample
            review_embed.add_field(name=f"❌ Unexcused Absent ({a_count})", value=a_val[:1024], inline=False)

        view = AttendanceConfirmView(column_label, cross_res)
        try:
            await interaction.edit_original_response(content=None, embed=review_embed, view=view)
        except Exception:
            if interaction.message:
                await interaction.message.edit(content=None, embed=review_embed, view=view)


def resolve_loa_events_for_date(target_date_str: str, chosen_events: list) -> list:
    """Resolves event keys for multi-date LOA filing based on the target date's weekday (B07-F07)."""
    if not chosen_events or chosen_events == ["ALL"]:
        return ["ALL"]
    try:
        w = datetime.strptime(target_date_str, "%Y-%m-%d").weekday()
    except Exception:
        return chosen_events

    has_gl_matches = any("GUILD_LEAGUE_MATCH" in str(e).upper() for e in chosen_events)
    has_gl = any(str(e).upper() == "GUILD_LEAGUE" for e in chosen_events)
    has_siege = any("SIEGE" in str(e).upper() or "WOE" in str(e).upper() for e in chosen_events)

    if w == 1:  # Tuesday
        if has_gl_matches:
            return chosen_events
        elif has_gl:
            return ["GUILD_LEAGUE_MATCH_1", "GUILD_LEAGUE_MATCH_2"]
        return ["ALL"]
    elif w == 3:  # Thursday
        if has_gl_matches or has_gl:
            return ["GUILD_LEAGUE"]
        return ["ALL"]
    elif w == 6:  # Sunday
        if has_siege:
            return ["SIEGE"]
        return ["ALL"]
    return chosen_events


class LOADMChoiceView(discord.ui.View):
    def __init__(self, author: discord.User, ign: str, target_date: str, status: str, notes: str, original_message: discord.Message, target_dates: Optional[List[str]] = None):
        super().__init__(timeout=600)  # 10 minutes timeout
        self.author = author
        self.author_id = str(author.id)
        self.ign = ign
        self.target_date = target_date
        self.target_dates = target_dates or [target_date]
        self.status = status
        self.notes = notes
        self.original_message = original_message
        self.dm_message: Optional[discord.Message] = None
        self.is_confirmed = False

        try:
            dt = datetime.strptime(target_date, "%Y-%m-%d")
            weekday = dt.weekday()
        except Exception:
            weekday = 1

        if weekday == 1: # Tuesday (Guild League Match 1 & Match 2)
            if self.status == "UNDECIDED":
                self.add_choice_button("⚔️ Match 1 (50/50)", discord.ButtonStyle.primary, ["GUILD_LEAGUE_MATCH_1"], "Guild League Match 1 (50/50)", "UNDECIDED", 0)
                self.add_choice_button("⚔️ Match 2 (50/50)", discord.ButtonStyle.primary, ["GUILD_LEAGUE_MATCH_2"], "Guild League Match 2 (50/50)", "UNDECIDED", 0)
                self.add_choice_button("🔥 Both Matches (50/50)", discord.ButtonStyle.danger, ["ALL"], "Both Matches (50/50 Undecided)", "UNDECIDED", 1)
                self.add_choice_button("⏰ Late Arrival", discord.ButtonStyle.secondary, ["GUILD_LEAGUE_MATCH_1"], "Match 1 (Late)", "LATE", 1)
                self.add_choice_button("⚠️ Outright Absent", discord.ButtonStyle.secondary, ["ALL"], "Both Matches (Absent)", "EXCUSED", 1)
            else:
                self.add_choice_button("⚔️ Match 1 Only (8:00 PM)", discord.ButtonStyle.primary, ["GUILD_LEAGUE_MATCH_1"], "Guild League Match 1", self.status, 0)
                self.add_choice_button("⚔️ Match 2 Only (8:30 PM)", discord.ButtonStyle.primary, ["GUILD_LEAGUE_MATCH_2"], "Guild League Match 2", self.status, 0)
                self.add_choice_button("🔥 Both Matches (ALL)", discord.ButtonStyle.danger, ["ALL"], "Both Guild League Matches", self.status, 1)
                self.add_choice_button("⏰ Late Arrival", discord.ButtonStyle.secondary, ["GUILD_LEAGUE_MATCH_1"], "Match 1 (Late)", "LATE", 1)
                self.add_choice_button("⏳ Perf Def Only", discord.ButtonStyle.secondary, ["ALL"], "Both Matches (Perf Def Only)", "INCOMPLETE", 1)
        elif weekday == 3: # Thursday (Guild League)
            if self.status == "UNDECIDED":
                self.add_choice_button("⚔️ Guild League (50/50)", discord.ButtonStyle.primary, ["GUILD_LEAGUE"], "Guild League (50/50)", "UNDECIDED", 0)
                self.add_choice_button("⏰ Late Arrival", discord.ButtonStyle.secondary, ["GUILD_LEAGUE"], "Guild League (Late)", "LATE", 0)
                self.add_choice_button("⚠️ Outright Absent", discord.ButtonStyle.secondary, ["GUILD_LEAGUE"], "Guild League (Absent)", "EXCUSED", 0)
            else:
                self.add_choice_button("⚔️ Guild League", discord.ButtonStyle.primary, ["GUILD_LEAGUE"], "Guild League", self.status, 0)
                self.add_choice_button("⏰ Late Arrival", discord.ButtonStyle.secondary, ["GUILD_LEAGUE"], "Guild League (Late)", "LATE", 0)
                self.add_choice_button("🤔 50/50 Undecided", discord.ButtonStyle.secondary, ["GUILD_LEAGUE"], "Guild League (50/50)", "UNDECIDED", 0)
        elif weekday == 6: # Sunday (Siege / WOE)
            if self.status == "UNDECIDED":
                self.add_choice_button("🏰 Siege (50/50)", discord.ButtonStyle.primary, ["SIEGE"], "Siege (50/50)", "UNDECIDED", 0)
                self.add_choice_button("⏰ Late Arrival", discord.ButtonStyle.secondary, ["SIEGE"], "Siege (Late)", "LATE", 0)
                self.add_choice_button("⚠️ Outright Absent", discord.ButtonStyle.secondary, ["SIEGE"], "Siege (Absent)", "EXCUSED", 0)
            else:
                self.add_choice_button("🏰 Siege / WOE", discord.ButtonStyle.primary, ["SIEGE"], "Siege Only", self.status, 0)
                self.add_choice_button("⏰ Late Arrival", discord.ButtonStyle.secondary, ["SIEGE"], "Siege (Late)", "LATE", 0)
                self.add_choice_button("🤔 50/50 Undecided", discord.ButtonStyle.secondary, ["SIEGE"], "Siege (50/50)", "UNDECIDED", 0)
        else: # Other days
            self.add_choice_button("🔥 All Events on Date", discord.ButtonStyle.primary, ["ALL"], "All Events", self.status, 0)
            self.add_choice_button("⏰ Late Arrival", discord.ButtonStyle.secondary, ["ALL"], "Late Arrival", "LATE", 0)
            self.add_choice_button("🤔 50/50 Undecided", discord.ButtonStyle.secondary, ["ALL"], "All Events (50/50)", "UNDECIDED", 0)

        # Cancel button and optional 50/50 shortcut on bottom row
        if self.status != "UNDECIDED" and weekday == 1:
            btn_5050 = discord.ui.Button(label="🤔 50/50 (Undecided)", style=discord.ButtonStyle.secondary, row=2)
            async def cb_5050(interaction: discord.Interaction):
                await self.record_selection(interaction, ["ALL"], "Both Matches (50/50 Undecided)", "UNDECIDED")
            btn_5050.callback = cb_5050
            self.add_item(btn_5050)

        btn_cancel = discord.ui.Button(label="❌ Cancel / Don't File", style=discord.ButtonStyle.secondary, row=2)
        async def cancel_cb(interaction: discord.Interaction):
            await self.cancel_selection(interaction)
        btn_cancel.callback = cancel_cb
        self.add_item(btn_cancel)

    def add_choice_button(self, label: str, style: discord.ButtonStyle, events: list, event_label: str, status: str, row: int):
        btn = discord.ui.Button(label=label, style=style, row=row)
        async def callback(interaction: discord.Interaction):
            await self.record_selection(interaction, events, event_label, status)
        btn.callback = callback
        self.add_item(btn)

    async def cancel_selection(self, interaction: discord.Interaction):
        if self.is_confirmed:
            try:
                await interaction.response.send_message("ℹ️ This leave request has already been processed.", ephemeral=True)
            except Exception:
                pass
            return
        self.is_confirmed = True
        cancel_embed = discord.Embed(
            title="❌ Leave of Absence Cancelled",
            description=f"Your LOA for `{self.target_date}` was cancelled. No changes were made to attendance records.",
            color=discord.Color.red()
        )
        await interaction.response.edit_message(embed=cancel_embed, view=None)

        try:
            await self.original_message.clear_reaction("⏳")
        except Exception:
            pass

    async def record_selection(self, interaction: discord.Interaction, events: list, event_label: str, final_status: str):
        if self.is_confirmed:
            try:
                await interaction.response.send_message("ℹ️ This leave request has already been processed.", ephemeral=True)
            except Exception:
                pass
            return
        self.is_confirmed = True

        try:
            if not interaction.response.is_done():
                await interaction.response.defer()
        except Exception:
            pass

        # 1. Awaited Persistence: SQLite and Google Sheets FIRST (B07-F05, B07-F08)
        try:
            for t_date in self.target_dates:
                msg_key = f"{self.original_message.id}_{t_date}" if len(self.target_dates) > 1 else str(self.original_message.id)
                resolved_evs = resolve_loa_events_for_date(t_date, events)
                database.record_loa(
                    msg_key,
                    self.author_id,
                    self.ign,
                    final_status,
                    resolved_evs,
                    t_date,
                    self.original_message.content,
                    self.notes
                )

            import services.gl_absent_sync as gl_absent_sync
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                gl_absent_sync.record_loa_to_attendance_sheet,
                self.ign,
                self.target_dates,
                final_status,
                events,
                self.notes
            )
        except Exception as exc:
            logger.error(f"Failed to record LOA for {self.ign}: {exc}", exc_info=True)
            self.is_confirmed = False
            error_embed = discord.Embed(
                title="❌ Error Saving Leave",
                description=f"An error occurred while saving your leave: `{exc}`. Please try again or contact an Officer.",
                color=discord.Color.red()
            )
            try:
                if interaction.response.is_done():
                    await interaction.followup.send(embed=error_embed, ephemeral=True)
                else:
                    await interaction.response.send_message(embed=error_embed, ephemeral=True)
            except Exception:
                pass
            return

        # 2. Only confirmed upon successful persistence
        if final_status == "UNDECIDED":
            status_badge = "🤔 Undecided (50/50)"
            embed_color = discord.Color.gold()
        elif final_status == "LATE":
            status_badge = "⏰ Late Arrival"
            embed_color = discord.Color.blue()
        elif final_status == "INCOMPLETE":
            status_badge = "⏳ Incomplete"
            embed_color = discord.Color.orange()
        else:
            status_badge = "⚠️ Excused (LOA)"
            embed_color = discord.Color.green()

        sheet_desc = (
            "Marked as Excused on `Attendance` & placed under `UNDECIDED` on `GL` lineup!"
            if final_status == "UNDECIDED"
            else "Marked on `Attendance` tab & updated on `GL` lineup!"
        )

        conf_embed = discord.Embed(
            title="🤔 50/50 Attendance Recorded" if final_status == "UNDECIDED" else "✅ Leave of Absence Confirmed",
            description=(
                f"👤 **Member**: `{self.ign}` ({self.author.mention})\n"
                f"📅 **Date**: `{self.target_date}`\n"
                f"⚔️ **Event**: `{event_label}`\n"
                f"🏷️ **Classification**: `{status_badge}`\n"
                f"📝 **Reason**: *\"{self.notes[:100]}\"*\n\n"
                f"📊 **Guild Records**: {sheet_desc}"
            ),
            color=embed_color
        )

        # 3. Edit DM response
        try:
            if interaction.response.is_done():
                await interaction.edit_original_response(embed=conf_embed, view=None)
            else:
                await interaction.response.edit_message(embed=conf_embed, view=None)
        except Exception:
            if self.dm_message:
                try:
                    await self.dm_message.edit(embed=conf_embed, view=None)
                except Exception:
                    pass

        # 4. Update reaction in #leave-of-absence
        try:
            await self.original_message.clear_reaction("⏳")
            react_emoji = "🤔" if final_status == "UNDECIDED" else ("⏰" if final_status == "LATE" else ("⏳" if final_status == "INCOMPLETE" else "⚠️"))
            await self.original_message.add_reaction(react_emoji)
        except Exception:
            pass

        # 5. Dispatch minimal notice to #⚠️-notice
        try:
            event_summary = format_attendance_event_summary(
                target_dates=self.target_dates,
                events=events,
                status=final_status
            )
            asyncio.create_task(
                dispatch_attendance_notice(
                    interaction.client,
                    self.ign,
                    final_status,
                    event_summary
                )
            )
        except Exception as notice_err:
            logger.warning(f"Error triggering DM attendance notice for {self.ign}: {notice_err}")

    async def on_timeout(self):
        if not self.is_confirmed and self.dm_message:
            try:
                self.is_confirmed = True
                try:
                    await self.original_message.clear_reaction("⏳")
                except Exception:
                    pass

                timeout_embed = discord.Embed(
                    title="⏳ Leave Prompt Expired",
                    description=(
                        f"👤 **Member**: `{self.ign}`\n"
                        f"📅 **Date**: `{self.target_date}`\n\n"
                        f"*(No match selection was received within 10 minutes. Your attendance on the roster was **not changed**.)*\n\n"
                        f"To file an official leave or report 50/50 availability, please use the **LOA Desk** in the channel."
                    ),
                    color=discord.Color.dark_grey()
                )
                await self.dm_message.edit(embed=timeout_embed, view=None)
                logger.info(f"LOA DM selection timed out safely for {self.ign}; sheet was not mutated.")
            except Exception as e:
                logger.warning(f"Error handling DM LOA prompt timeout: {e}")


class AttendanceCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._screenshot_cooldowns: Dict[int, float] = {}
        self.cleanup_past_loa_messages.start()

    async def cog_load(self):
        """Restores persistent attendance views from SQLite on startup/reload (B07-F21)."""
        try:
            open_panels = database.get_open_attendance_signup_panels()
            for panel in open_panels:
                try:
                    event_key = panel.get("event_key")
                    view = InteractiveAttendanceView(
                        event_title=panel.get("event_title") or "Attendance",
                        host_mention="Officer",
                        sheet_tab=panel.get("sheet_tab") or "Main",
                        start_time=panel.get("start_time") or "20:00 (8:00 PM)",
                        close_time=panel.get("close_time") or "21:00 (9:00 PM)",
                        event_id=panel.get("pg_event_id"),
                        event_key=event_key,
                        discord_guild_id=int(panel["discord_guild_id"]) if panel.get("discord_guild_id") else None,
                        event_date_utc7=panel.get("event_date_utc7"),
                    )
                    # Check if close_time has already elapsed
                    if is_attendance_panel_expired(panel.get("event_date_utc7"), panel.get("close_time")):
                        view.is_closed = True
                        if event_key:
                            database.close_attendance_signup_panel(event_key, panel.get("discord_guild_id"))
                    elif event_key:
                        signups = database.get_attendance_event_signups(event_key)
                        for s in signups:
                            ign = s.get("ign")
                            status = s.get("status")
                            user_id = int(s["user_id"])
                            seq = int(s.get("version_seq") or 1)
                            view._user_signup_state[user_id] = status
                            view._user_seq[user_id] = max(view._user_seq.get(user_id, 0), seq)
                            if status == "YES":
                                view.yes_members.add(ign)
                            elif status == "MAYBE":
                                view.maybe_members.add(ign)
                            elif status == "NO":
                                view.no_members.add(ign)

                    msg_id = int(panel["message_id"]) if panel.get("message_id") else None
                    if msg_id:
                        self.bot.add_view(view, message_id=msg_id)
                    else:
                        self.bot.add_view(view)
                except Exception as panel_err:
                    logger.warning(f"Failed to restore attendance panel {panel.get('event_key')}: {panel_err}")
        except Exception as exc:
            logger.warning(f"Error loading persistent attendance panels: {exc}")

    def cog_unload(self):
        self.cleanup_past_loa_messages.cancel()

    @tasks.loop(minutes=30)
    async def cleanup_past_loa_messages(self):
        """Auto-prunes bot LOA prompt/confirmation messages whose event date has passed."""
        try:
            import services.gl_absent_sync as gl_absent_sync
            now_utc7 = datetime.now(gl_absent_sync.UTC7).strftime("%Y-%m-%d")
            expired = database.get_expired_loa_bot_messages(now_utc7)
            if not expired:
                return
            cleaned_count = 0
            for item in expired:
                msg_id = int(item["message_id"])
                chan_id = int(item["channel_id"])
                try:
                    channel = self.bot.get_channel(chan_id) or await self.bot.fetch_channel(chan_id)
                    if channel:
                        msg = await channel.fetch_message(msg_id)
                        if msg:
                            await msg.delete()
                    database.delete_loa_bot_message(item["message_id"])
                    cleaned_count += 1
                except discord.NotFound:
                    # Message or channel already gone, safe to prune tracking row
                    database.delete_loa_bot_message(item["message_id"])
                    cleaned_count += 1
                except (discord.Forbidden, discord.HTTPException) as del_err:
                    # Discord permission or network/transient error: RETAIN tracking record for retry
                    logger.warning(f"Could not delete expired LOA message {msg_id} ({type(del_err).__name__}: {del_err}); retaining tracking row for next cycle.")
                except Exception as del_err:
                    logger.warning(f"Unexpected error deleting expired LOA message {msg_id}: {del_err}; retaining tracking row.")
            logger.info(f"Cleaned up {cleaned_count}/{len(expired)} expired LOA bot messages.")
        except Exception as err:
            logger.error(f"Error in cleanup_past_loa_messages: {err}")

    attendance_group = app_commands.Group(
        name="attendance",
        description="Guild Attendance & Screenshot scanning operations (Officer & Commander)"
    )

    roster_group = app_commands.Group(
        name="roster",
        description="Guild Roster & Attendance operations (Officer only)",
        default_permissions=discord.Permissions(manage_guild=True)
    )

    @commands.Cog.listener("on_message")
    async def on_loa_channel_message(self, message: discord.Message):
        if message.author.bot:
            return
        target_ids = {
            getattr(config, "HUMAN_RESOURCES_CHANNEL_ID", 1555966967116996628),
            getattr(config, "LOA_CHANNEL_ID", 1555966967116996628),
            1529718494508220507
        }
        if message.channel.id not in target_ids:
            return

        try:
            author_id = str(message.author.id)
            ign = resolve_verified_member_ign(author_id)
            if not ign:
                logger.info(
                    "LOA Channel [%s / id=%s]: Ignoring message from unmapped/unverified Discord user (B07-F03).",
                    message.author.name,
                    author_id,
                )
                return

            import services.loa_parser as loa_parser
            parsed = await loa_parser.parse_loa_message_async(message.content, author_id, ign)
            status = parsed.get("status")
            target_dates = parsed.get("target_dates") or [parsed.get("target_date_utc7")]
            target_date = parsed.get("target_date_utc7") or target_dates[0]
            events = parsed.get("affected_events", ["ALL"])
            
            logger.info(f"LOA Channel [{message.author.name} / {ign}]: {message.content} -> {status} ({events}) on {target_dates}")
            
            # If the message is a reply to another member, ignore casual banter
            if message.reference and message.reference.message_id:
                content_lower = message.content.lower()
                explicit_loa_kws = ["absent", "di makaka", "cant attend", "can't attend", "pass muna", "late", "habol", "pdef", "50/50", "undecided", "cancel loa", "cancel leave"]
                if not any(kw in content_lower for kw in explicit_loa_kws):
                    logger.info(f"LOA Channel [{message.author.name} / {ign}]: Ignoring reply conversation chatter: {message.content}")
                    return

            if (
                not status
                or status == "NONE"
                or parsed.get("parser_unavailable")
                or parsed.get("requires_review")
                or float(parsed.get("confidence", 0.0) or 0.0) < 0.70
            ):
                # Casual chat, question, testing, or unavailable/uncertain LLM classification - do not mutate attendance (B06-F13)
                return

            if status == "CANCEL":
                # State Gatekeeper: User must actually have an active LOA on the target dates
                active_loas = []
                for t_date in target_dates:
                    existing = database.get_user_active_loas(author_id, t_date)
                    if existing:
                        active_loas.extend(existing)

                if not active_loas:
                    logger.info(f"LOA Channel [{message.author.name} / {ign}]: CANCEL ignored (no active LOA found for {target_dates}).")
                    return

                for t_date in target_dates:
                    database.cancel_user_loas(author_id, t_date, event_keys=events)
                import services.gl_absent_sync as gl_absent_sync
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(
                    None,
                    gl_absent_sync.record_loa_to_attendance_sheet,
                    ign,
                    target_dates,
                    "CANCEL",
                    events,
                    ""
                )
                try:
                    await message.clear_reaction("⏳")
                    await message.clear_reaction("⚠️")
                    await message.add_reaction("↩️")
                except Exception:
                    pass
                try:
                    dates_str = ", ".join(target_dates)
                    await message.author.send(
                        f"↩️ **LOA Cancelled**: Your leave for `{dates_str}` has been cancelled and you are restored to active attendance on the roster and GL tab."
                    )
                except Exception:
                    pass

                try:
                    event_summary = format_attendance_event_summary(target_dates=target_dates, events=events, status="CANCEL")
                    asyncio.create_task(
                        dispatch_attendance_notice(
                            self.bot,
                            ign,
                            "CANCEL",
                            event_summary
                        )
                    )
                except Exception as notice_err:
                    logger.warning(f"Error triggering cancel notice for {ign}: {notice_err}")
                return

            # Add initial ⏳ pending reaction on member's message
            try:
                await message.add_reaction("⏳")
            except Exception:
                pass

            # Dispatch Private DM to the member (ZERO messages in #leave-of-absence!)
            reason_snippet = parsed.get("notes") or message.content
            is_undecided = (status == "UNDECIDED")
            embed_title = "🤔 Availability / 50-50 Notice Received" if is_undecided else "📋 Leave of Absence Received"
            prompt_text = "Please select which event/match you are 50/50 for:" if is_undecided else "Please select which event/match you will miss:"
            dates_display = ", ".join(target_dates) if len(target_dates) > 1 else target_date
            dm_embed = discord.Embed(
                title=embed_title,
                description=(
                    f"Hi **{message.author.display_name}** (`{ign}`), you posted in **#leave-of-absence**:\n"
                    f"> *\"{message.content[:150]}\"*\n\n"
                    f"📅 **Target Date(s)**: `{dates_display}`\n"
                    f"📝 **Reason**: *\"{reason_snippet[:100]}\"*\n\n"
                    f"{prompt_text}"
                ),
                color=discord.Color.gold() if is_undecided else discord.Color.blue()
            )
            dm_view = LOADMChoiceView(
                author=message.author,
                ign=ign,
                target_date=target_date,
                status=status or "EXCUSED",
                notes=reason_snippet,
                original_message=message,
                target_dates=target_dates
            )
            try:
                dm_msg = await message.author.send(embed=dm_embed, view=dm_view)
                dm_view.dm_message = dm_msg
            except discord.Forbidden:
                # Member has DMs disabled: safely default to parsed events (or ALL if unspecified)
                effective_events = events if (events and events != ["ALL"]) else ["ALL"]
                logger.info(f"Member {ign} has DMs disabled; auto-defaulting LOA to {effective_events} ({status}).")
                for t_date in target_dates:
                    msg_key = f"{message.id}_{t_date}" if len(target_dates) > 1 else str(message.id)
                    database.record_loa(
                        msg_key,
                        author_id,
                        ign,
                        status or "EXCUSED",
                        effective_events,
                        t_date,
                        message.content,
                        reason_snippet
                    )
                import services.gl_absent_sync as gl_absent_sync
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(
                    None,
                    gl_absent_sync.record_loa_to_attendance_sheet,
                    ign,
                    target_dates,
                    status or "EXCUSED",
                    effective_events,
                    reason_snippet
                )
                try:
                    await message.clear_reaction("⏳")
                    react_emoji = "🤔" if is_undecided else "⚠️"
                    await message.add_reaction(react_emoji)
                except Exception:
                    pass

                try:
                    event_summary = format_attendance_event_summary(target_dates=target_dates, events=effective_events, status=status or "EXCUSED")
                    asyncio.create_task(
                        dispatch_attendance_notice(
                            self.bot,
                            ign,
                            status or "EXCUSED",
                            event_summary
                        )
                    )
                except Exception as notice_err:
                    logger.warning(f"Error triggering DM fallback notice for {ign}: {notice_err}")

        except Exception as err:
            logger.error(f"Error handling LOA message: {err}", exc_info=True)

    @commands.Cog.listener("on_message")
    async def on_attendance_channel_message(self, message: discord.Message):
        if message.author.bot:
            return

        # Listen specifically on #attendance (ID: config.ATTENDANCE_CHANNEL_ID or channel named "attendance")
        target_att_id = getattr(config, "ATTENDANCE_CHANNEL_ID", 1556059568113717291)
        ch_name = getattr(message.channel, "name", "").lower()
        is_att_channel = (
            message.channel.id in (target_att_id, 1556059568113717291, 1551612001808289833)
            or "attendance" in ch_name
        )
        if not is_att_channel:
            return

        # Check for image attachments (.png, .jpg, .jpeg, .webp)
        valid_extensions = (".png", ".jpg", ".jpeg", ".webp")
        image_attachments = [
            att for att in message.attachments
            if (att.content_type and att.content_type.startswith("image/")) or any(att.filename.lower().endswith(ext) for ext in valid_extensions)
        ]
        if not image_attachments:
            return

        # Only officers and commanders can initiate attendance screenshot processing
        authorized, _ = is_commander_or_officer(message.author, scope="attendance", target_channel_id=message.channel.id)
        if not authorized:
            logger.info(f"Non-officer/commander {message.author.name} uploaded images in #attendance; ignoring.")
            return

        try:
            embed = discord.Embed(
                title="📸 Attendance Screenshot(s) Detected",
                description=(
                    f"👤 **Officer**: {message.author.mention}\n"
                    f"🖼️ **Screenshots**: `{len(image_attachments)}` image(s) detected\n\n"
                    f"👇 **Please select which event these screenshots are for:**"
                ),
                color=discord.Color.blue()
            )
            view = AttendanceEventChoiceView(
                original_message=message,
                author=message.author,
                attachments=image_attachments
            )
            prompt_msg = await message.reply(embed=embed, view=view, mention_author=False)
            view.prompt_message = prompt_msg
        except Exception as e:
            logger.error(f"Error dispatching attendance event choice view in #attendance: {e}", exc_info=True)

    @attendance_group.command(
        name="upload",
        description="Upload up to 3 attendance screenshots to record attendance (Attendance channel only)"
    )
    @app_commands.describe(
        upload1="Primary attendance screenshot",
        upload2="Second attendance screenshot (optional)",
        upload3="Third attendance screenshot (optional)"
    )
    async def upload_cmd(
        self,
        interaction: discord.Interaction,
        upload1: discord.Attachment,
        upload2: Optional[discord.Attachment] = None,
        upload3: Optional[discord.Attachment] = None
    ):
        target_att_id = getattr(config, "ATTENDANCE_CHANNEL_ID", 1556059568113717291)
        ch_name = getattr(interaction.channel, "name", "").lower()
        is_att_channel = (
            interaction.channel_id in (target_att_id, 1556059568113717291)
            or "attendance" in ch_name
        )
        if not is_att_channel:
            await interaction.response.send_message(
                f"❌ This command can only be used in <#{target_att_id}>.",
                ephemeral=True
            )
            return

        if is_officer(interaction):
            authorized, reason = True, ""
        else:
            authorized, reason = is_commander_or_officer(interaction, scope="attendance", target_channel_id=interaction.channel_id)
        if not authorized:
            await interaction.response.send_message(
                reason,
                ephemeral=True
            )
            return

        raw_attachments = [upload1]
        if upload2:
            raw_attachments.append(upload2)
        if upload3:
            raw_attachments.append(upload3)

        valid_extensions = (".png", ".jpg", ".jpeg", ".webp")
        valid_attachments = [
            att for att in raw_attachments
            if (att.content_type and att.content_type.startswith("image/"))
            or any(att.filename.lower().endswith(ext) for ext in valid_extensions)
        ]

        if not valid_attachments:
            await interaction.response.send_message(
                "❌ Please upload valid image files (.png, .jpg, .jpeg, .webp).",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="📸 Attendance Screenshot(s) Uploaded",
            description=(
                f"👤 **Officer**: {interaction.user.mention}\n"
                f"🖼️ **Screenshots**: `{len(valid_attachments)}` image(s) uploaded\n\n"
                f"👇 **Please select which event these screenshots are for:**"
            ),
            color=discord.Color.blue()
        )
        view = AttendanceEventChoiceView(
            original_message=None,
            author=interaction.user,
            attachments=valid_attachments
        )
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        try:
            view.prompt_message = await interaction.original_response()
        except Exception:
            pass

    @attendance_group.command(name="screenshot", description="Scan in-game attendance roster screenshots and cross-reference with LOAs.")
    @app_commands.describe(
        screenshot1="Primary in-game roster screenshot",
        event="Select the guild event",
        screenshot2="Second screenshot (optional)",
        screenshot3="Third screenshot (optional)",
        event_date="Target event date in UTC+7 (YYYY-MM-DD, optional)"
    )
    @app_commands.choices(event=[
        app_commands.Choice(name="⚔️ Guild League Match 1 (Tuesday)", value="Guild League Match 1"),
        app_commands.Choice(name="⚔️ Guild League Match 2 (Tuesday)", value="Guild League Match 2"),
        app_commands.Choice(name="⚔️ Guild League (Thursday)", value="Guild League"),
        app_commands.Choice(name="🏰 Siege (Sunday)", value="Siege")
    ])
    async def screenshot_cmd(
        self,
        interaction: discord.Interaction,
        screenshot1: discord.Attachment,
        event: str,
        screenshot2: Optional[discord.Attachment] = None,
        screenshot3: Optional[discord.Attachment] = None,
        event_date: Optional[str] = None
    ):
        if is_officer(interaction):
            authorized, reason = True, ""
        else:
            authorized, reason = is_commander_or_officer(interaction, scope="attendance", target_channel_id=interaction.channel_id)
        if not authorized:
            await interaction.response.send_message(reason, ephemeral=True)
            return

        now_ts = time.time()
        last_ts = self._screenshot_cooldowns.get(interaction.user.id, 0.0)
        cooldown_period = 10.0 if is_officer(interaction) else 20.0
        if (now_ts - last_ts) < cooldown_period:
            remaining = int(cooldown_period - (now_ts - last_ts)) + 1
            await interaction.response.send_message(
                f"⏳ **Scanner Cooling Down**: Please wait `{remaining}s` before scanning another attendance screenshot.",
                ephemeral=True
            )
            return
        self._screenshot_cooldowns[interaction.user.id] = now_ts

        import services.loa_parser as loa_parser
        import services.attendance_ocr as attendance_ocr

        if event_date is not None and event_date.strip() != "":
            try:
                target_date_utc7 = loa_parser.validate_iso_calendar_date(event_date)
            except ValueError as exc_date:
                await interaction.response.send_message(
                    f"❌ Invalid `event_date` (`{event_date}`): {exc_date}",
                    ephemeral=True,
                )
                return
        else:
            target_date_utc7 = loa_parser.resolve_scheduled_event_date_utc7(event)

        await interaction.response.defer(ephemeral=True)

        try:
            dt = datetime.strptime(target_date_utc7, "%Y-%m-%d")
            day_str = dt.strftime("%a")
        except Exception:
            day_str = "Event"

        column_label = f"{target_date_utc7} {day_str} - {event}"

        attachments = [screenshot1]
        if screenshot2:
            attachments.append(screenshot2)
        if screenshot3:
            attachments.append(screenshot3)

        image_bytes_list = []
        for att in attachments:
            att_size = get_attachment_size_bytes(att)
            if att_size > config.MAX_IMAGE_ATTACHMENT_BYTES:
                size_mb = att_size / (1024 * 1024)
                await interaction.followup.send(
                    f"❌ Attachment `{att.filename}` exceeds the 10MB limit ({size_mb:.1f}MB). Please crop or compress your screenshot.",
                    ephemeral=True,
                )
                return
            try:
                b = await att.read()
                image_bytes_list.append(b)
            except Exception as e:
                logger.warning(f"Failed downloading attachment {att.filename}: {e}")

        if not image_bytes_list:
            await interaction.followup.send("❌ Failed to read screenshot attachments.", ephemeral=True)
            return

        await interaction.followup.send("🔍 **Analyzing screenshot(s) & cross-referencing Leave of Absence records...**", ephemeral=True)

        loop = asyncio.get_event_loop()
        if ATTENDANCE_OCR_SEMAPHORE.locked():
            try:
                await interaction.followup.send(
                    "⏳ **High Traffic Queue**: Another attendance scan is currently running. Processing your screenshots shortly...",
                    ephemeral=True
                )
            except Exception:
                pass

        try:
            async with ATTENDANCE_OCR_SEMAPHORE:
                scanned_members = await asyncio.wait_for(
                    loop.run_in_executor(
                        None,
                        attendance_ocr.extract_attendance_from_screenshots,
                        image_bytes_list
                    ),
                    timeout=75.0
                )
        except asyncio.TimeoutError:
            await interaction.followup.send(
                "❌ **Scan Timed Out**: The OCR service did not respond within 75 seconds. Please try again with fewer or clearer screenshots.",
                ephemeral=True
            )
            return

        if not scanned_members:
            await interaction.followup.send(
                "❌ **Screenshot Scan Failed**: Could not extract any member rows from the uploaded screenshot(s).\n"
                "Please ensure the screenshots clearly show the in-game Guild Roster and try again.",
                ephemeral=True
            )
            return

        cross_res = await loop.run_in_executor(
            None,
            attendance_ocr.cross_reference_attendance,
            scanned_members,
            target_date_utc7,
            event
        )

        total_m = cross_res.get("total_members", 150)
        p_count = cross_res.get("present_count", 0)
        l_count = cross_res.get("late_count", 0)
        i_count = cross_res.get("incomplete_count", 0)
        e_count = cross_res.get("excused_count", 0)
        a_count = cross_res.get("absent_count", 0)
        s_count = cross_res.get("scanned_count", len(scanned_members))
        m_count = cross_res.get("matched_roster_count", 0)
        unmatched_igns = cross_res.get("unmatched_scan_igns", [])
        ambiguous_igns = cross_res.get("ambiguous_scans", [])
        requires_rev = cross_res.get("requires_review", False)

        p_sample = ", ".join(cross_res.get("present_list", [])[:10])
        l_sample = ", ".join(cross_res.get("late_list", [])) or "*None*"
        i_sample = ", ".join(cross_res.get("incomplete_list", [])) or "*None*"
        e_sample = ", ".join(cross_res.get("excused_list", [])) or "*None*"
        a_sample = ", ".join(cross_res.get("absent_list", [])[:15]) or "*None*"

        embed = discord.Embed(
            title=f"📋 ATTENDANCE SCAN PREVIEW — {column_label}",
            description=(
                f"📅 **Event Date (UTC+7)**: `{target_date_utc7}`\n"
                f"⚔️ **Event**: `{event}`\n"
                f"👥 **Total Members**: `{total_m}` • 🔍 **OCR Matched**: `{m_count}/{s_count}`\n"
                f"ℹ️ *Model: Offline-screenshot audit — unobserved members without LOA default to Present.*\n\n"
                f"**Categorized Breakdown**:\n"
                f"• ✅ **Present (Active In-Game)**: `{p_count}`\n"
                f"• ⏰ **Late (Filed in LOA)**: `{l_count}`\n"
                f"• ⏳ **Incomplete (Till Perf Def in LOA)**: `{i_count}`\n"
                f"• ⚠️ **Excused (Filed Advance LOA)**: `{e_count}`\n"
                f"• ❌ **Absent (Unexcused AWOL)**: `{a_count}`\n\n"
                f"Click **[Confirm & Save to Sheet]** below to batch-write to the Google Sheets **Attendance** tab."
            ),
            color=discord.Color.orange() if requires_rev else discord.Color.blue()
        )
        if unmatched_igns or ambiguous_igns or m_count == 0:
            warn_parts = []
            if m_count == 0:
                warn_parts.append("Zero scanned rows matched canonical roster IGNs.")
            if unmatched_igns:
                warn_parts.append(f"Unmatched OCR IGNs: `{', '.join(unmatched_igns[:10])}`")
            if ambiguous_igns:
                warn_parts.append(f"Ambiguous/Colliding IGNs: `{', '.join(ambiguous_igns[:10])}`")
            embed.add_field(name="⚠️ OCR Coverage / Identity Review Needed", value="\n".join(warn_parts)[:1024], inline=False)

        if l_count > 0:
            embed.add_field(name=f"⏰ Late ({l_count})", value=l_sample[:1024], inline=False)
        if i_count > 0:
            embed.add_field(name=f"⏳ Incomplete ({i_count})", value=i_sample[:1024], inline=False)
        if e_count > 0:
            embed.add_field(name=f"⚠️ Excused ({e_count})", value=e_sample[:1024], inline=False)
        if a_count > 0:
            a_val = f"{a_sample}\n*...and {a_count - 15} more*" if a_count > 15 else a_sample
            embed.add_field(name=f"❌ Unexcused Absent ({a_count})", value=a_val[:1024], inline=False)

        view = AttendanceConfirmView(column_label, cross_res)
        await interaction.edit_original_response(content=None, embed=embed, view=view)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        def is_main_member_role(r: discord.Role) -> bool:
            return (
                r.id == config.MEMBER_ROLE_ID
                or r.name in ("Member - RONW", "AHC - RO: The New World", "AHC - ROW")
            )

        had_role = any(is_main_member_role(r) for r in before.roles)
        has_role = any(is_main_member_role(r) for r in after.roles)

        if had_role and not has_role:
            rec = resolve_verified_member_record(after.id)
            if not rec:
                logger.warning(
                    "Skipping Left Guild sync for unmapped Discord user %s (%s): no verified IGN mapping (B07-F03).",
                    after.display_name,
                    after.id,
                )
                return

            ign_v = rec["ign"]
            cls_v = rec["class"] or "N/A"
            logger.info(f"Member {after.display_name} ({ign_v}) lost member role (@Member - RONW). Syncing status Left Guild...")
            database.deprovision_member_mapping(after.id, reason="left_guild")

            try:
                await asyncio.to_thread(
                    sheets_service.sync_role_members_to_sheet,
                    "Mapping",
                    [{
                        "user_id": after.id,
                        "display_name": after.display_name,
                        "ign": ign_v,
                        "class_role": cls_v,
                        "status": "Left Guild"
                    }]
                )
            except Exception as e:
                logger.warning(f"Failed to sync Left Guild for {after.display_name}: {e}")

            try:
                from cogs.lunaris_onboarding import purge_bot_dms_for_user
                asyncio.create_task(
                    purge_bot_dms_for_user(self.bot, after.id, guild=after.guild, reason="lost_ronw_role")
                )
            except Exception as e_purge:
                logger.debug(f"Could not schedule bot DM purge for {after.id}: {e_purge}")

        elif not had_role and has_role:
            rec = resolve_verified_member_record(after.id)
            if not rec:
                logger.warning(
                    "Skipping Supabase discord_id bind for unmapped Discord user %s (%s): no verified IGN mapping (B07-F03).",
                    after.display_name,
                    after.id,
                )
                return

            clean_ign = re.sub(r"[👑⭐\[\]\(\)\{\}]", "", rec["ign"]).strip()
            if not clean_ign:
                return
            logger.info(f"Member {after.display_name} ({clean_ign}) gained member role (@Member - RONW). Syncing Discord ID to Supabase...")

            def sync_granted():
                p_conn = None
                try:
                    from services.supabase_service import (
            get_pg_connection,
            get_guild_id,
            _db_transaction,
            reconcile_future_absences_for_event,
        )
                    p_conn = get_pg_connection()
                    with _db_transaction(p_conn):
                        p_cur = p_conn.cursor()
                        try:
                            guild_uuid = get_guild_id(p_cur)
                            p_cur.execute(
                                """
                                UPDATE public.members
                                SET discord_id = %s,
                                    discord_name = COALESCE(NULLIF(%s, ''), discord_name),
                                    updated_at = now()
                                WHERE guild_id = %s
                                  AND LOWER(TRIM(ign)) = LOWER(TRIM(%s))
                                  AND (discord_id IS NULL OR discord_id = %s)
                                  AND NOT EXISTS (
                                      SELECT 1 FROM public.members m2
                                      WHERE m2.guild_id = %s
                                        AND m2.discord_id = %s
                                        AND LOWER(TRIM(m2.ign)) <> LOWER(TRIM(%s))
                                  );
                                """,
                                (
                                    str(after.id),
                                    after.name,
                                    guild_uuid,
                                    clean_ign,
                                    str(after.id),
                                    guild_uuid,
                                    str(after.id),
                                    clean_ign,
                                ),
                            )
                        finally:
                            p_cur.close()
                except Exception as e_sup:
                    logger.warning(f"Failed to sync granted RONW role member to Supabase: {e_sup}")
                finally:
                    if p_conn:
                        p_conn.close()

            loop = asyncio.get_event_loop()
            await loop.run_in_executor(None, sync_granted)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        try:
            from cogs.lunaris_onboarding import purge_bot_dms_for_user
            asyncio.create_task(
                purge_bot_dms_for_user(self.bot, member.id, guild=member.guild, reason="left_discord_server")
            )
        except Exception as e_purge:
            logger.debug(f"Could not schedule bot DM purge on member remove for {member.id}: {e_purge}")

        rec = resolve_verified_member_record(member.id)
        if not rec:
            logger.info(
                "Skipping Left Guild removal sync for unmapped Discord user %s (%s) (B07-F03).",
                member.display_name,
                member.id,
            )
            return

        ign_v = rec["ign"]
        cls_v = rec["class"] or "N/A"
        logger.info(f"Member {member.display_name} ({ign_v}) left server {member.guild.name}. Syncing status Left Guild...")
        database.deprovision_member_mapping(member.id, reason="left_guild")

        loop = asyncio.get_event_loop()
        def sync_left():
            try:
                sheets_service.sync_role_members_to_sheet("Mapping", [{
                    "user_id": member.id,
                    "display_name": member.display_name,
                    "ign": ign_v,
                    "class_role": cls_v,
                    "status": "Left Guild"
                }])
            except Exception as e:
                logger.warning(f"Failed to sync Left Guild removal for {member.display_name}: {e}")
        await loop.run_in_executor(None, sync_left)





    @roster_group.command(name="unmap", description="Unmap a member, strip guild roles in Discord, and update status to Left Guild in Sheets.")
    @app_commands.describe(member="Select target Discord member to unmap")
    async def unmap_cmd(self, interaction: discord.Interaction, member: discord.Member):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Only Officers can run this command.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild

        # 1. Strip Guild Roles & Class Roles in Discord
        removed_roles = []
        failed_roles = []
        if guild:
            main_role = (
                guild.get_role(config.MEMBER_ROLE_ID)
                or find_guild_role(guild, "Member - RONW")
                or find_guild_role(guild, "AHC - RO: The New World")
                or find_guild_role(guild, "AHC - ROW")
            )
            elite_role = find_guild_role(guild, "Elite Field ROW") or find_guild_role(guild, "Elite")
            sub_role = find_guild_role(guild, "Sub Field ROW") or find_guild_role(guild, "Sub")

            roles_to_remove = []
            if main_role and main_role in member.roles:
                roles_to_remove.append(main_role)
            if elite_role and elite_role in member.roles:
                roles_to_remove.append(elite_role)
            if sub_role and sub_role in member.roles:
                roles_to_remove.append(sub_role)

            for c_name in CANONICAL_CLASSES:
                c_role = find_class_role(guild, c_name)
                if c_role and c_role in member.roles:
                    roles_to_remove.append(c_role)

            if roles_to_remove:
                try:
                    removable_roles = [r for r in roles_to_remove if not (guild.me and guild.me.top_role <= r)]
                    failed_roles.extend([r.name for r in roles_to_remove if (guild.me and guild.me.top_role <= r)])
                    if removable_roles:
                        await member.remove_roles(*removable_roles, reason=f"/unmap command executed by {interaction.user.name}")
                        removed_roles = [r.name for r in removable_roles]

                except Exception as err:
                    logger.error(f"Failed removing roles in /unmap for {member.display_name}: {err}")
                    failed_roles.extend([r.name for r in removable_roles])

        # 2. Deprovision in SQLite and Supabase (B07-F10)
        database.deprovision_member_mapping(member.id, reason="unmapped")
        # 3. Sync Status to Google Sheets Mapping Tab
        ign_map = database.get_member_ign_map()
        m_info = ign_map.get(str(member.id)) or {}
        ign_v = m_info.get("ign") or member.display_name
        cls_v = m_info.get("class") or "N/A"

        loop = asyncio.get_event_loop()
        def sync_left():
            try:
                sheets_service.sync_role_members_to_sheet("Mapping", [{
                    "user_id": member.id,
                    "display_name": member.display_name,
                    "ign": ign_v,
                    "class_role": cls_v,
                    "status": "Left Guild"
                }])
            except Exception as e:
                logger.warning(f"Failed to sync /unmap to Google Sheets: {e}")
        await loop.run_in_executor(None, sync_left)

        failed_str = (f"\n⚠️ **Failed to Remove (Role Hierarchy)**: " + ", ".join([f"`@{r}`" for r in failed_roles]) if failed_roles else "")
        removed_str = (
            f"\n⚡ **Discord Roles Removed**: " + ", ".join([f"`@{r}`" for r in removed_roles])
            if removed_roles else ""
        )

        embed = discord.Embed(
            title="🔴 MEMBER UNMAPPED — LEFT GUILD",
            description=f"**Discord Member**: {member.mention} (`ID: {member.id}`)\n"
                        f"**Registered IGN**: `{ign_v}`\n"
                        f"**Status**: Updated to **`Left Guild`** in Google Sheets **Mapping** tab!{removed_str}{failed_str}\n\n"
                        f"ℹ️ *Member IGN history is preserved in Google Sheets & Database.*",
            color=discord.Color.red()
        )
        await interaction.followup.send(embed=embed, ephemeral=True)


    @app_commands.command(name="help", description="View the interactive command guide for officers & members.")
    async def help_cmd(self, interaction: discord.Interaction):
        if not await enforce_bot_channel(interaction):
            return
        view = HelpPaginationView()
        view.interaction = interaction
        embed = view.build_embed(1)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        await UserEphemeralManager.register(interaction.user.id, interaction.channel_id, interaction, view)


    async def process_automap(self, interaction: discord.Interaction, role_obj: Optional[discord.Role]):
        guild = interaction.guild
        if not guild:
            await interaction.followup.send("❌ Guild not found.", ephemeral=True)
            return

        if not role_obj:
            db_map = database.get_guild_division_roles(guild.id)
            div1_name = db_map.get("div1_name", "Elite Field ROW")
            r1 = find_guild_role(guild, div1_name)
            if r1:
                role_obj = r1

        role_name = role_obj.name if role_obj else "All Division Roles"
        status_msg = await interaction.followup.send(
            f"⚡ **AUTO-MAPPING IN PROGRESS** — `@{role_name}`\n⏳ **Status**: `Scanning and matching member names... 0%`",
            ephemeral=True
        )

        def update_progress(current, total):
            if total > 0:
                pct = int((current / total) * 100)
                try:
                    asyncio.run_coroutine_threadsafe(
                        status_msg.edit(content=f"⚡ **AUTO-MAPPING IN PROGRESS** — `@{role_name}`\n⏳ **Progress**: `{current} / {total} Members Processed` (`{pct}%`)"),
                        self.bot.loop
                    )
                except Exception:
                    pass

        loop = asyncio.get_event_loop()
        res = await loop.run_in_executor(None, run_automap_for_guild, guild, role_obj, update_progress)

        if not res.get("success"):
            await status_msg.edit(content=f"❌ Failed to run automap: {res.get('error')}")
            return

        mapped_count = res.get("mapped_count", 0)
        mapped_list = res.get("mapped_list", [])
        unmapped_list = res.get("unmapped_list", [])
        total = res.get("total_scanned", 0)
        sheet_sync = res.get("sheet_sync")

        embed = discord.Embed(
            title=f"⚡ AUTOMATIC MEMBER IGN MAPPING REPORT — @{role_name}",
            color=discord.Color.green() if not unmapped_list else discord.Color.gold()
        )

        embed.add_field(name="Target Role", value=f"`{role_name}`", inline=True)
        embed.add_field(name="Total Members Scanned", value=f"**{total}**", inline=True)
        embed.add_field(name="Successfully Mapped", value=f"**{mapped_count}**", inline=True)
        embed.add_field(name="Unmapped / Special Names", value=f"**{len(unmapped_list)}**", inline=True)

        if sheet_sync and sheet_sync.get("success"):
            embed.add_field(
                name="📊 Guild Records Updated",
                value=f"`{sheet_sync.get('tab_name')}`\n"
                      f"• **Updated Rows**: `{sheet_sync.get('updated_count')}`\n"
                      f"• **Appended New Rows**: `{sheet_sync.get('appended_count')}`",
                inline=False
            )

        if mapped_list:
            sample = mapped_list[:15]
            sample_str = "\n".join(sample)
            if len(mapped_list) > 15:
                sample_str += f"\n*...and {len(mapped_list) - 15} more members.*"
            embed.add_field(name="Recently Mapped Sample", value=sample_str, inline=False)

        if unmapped_list:
            sample_unmapped = unmapped_list[:10]
            unmapped_str = "\n".join(sample_unmapped)
            if len(unmapped_list) > 10:
                unmapped_str += f"\n*...and {len(unmapped_list) - 10} more unmapped members.*"
            embed.add_field(
                name="⚠️ Unmapped Members (Use `/map member: @user ign: Name`)",
                value=unmapped_str,
                inline=False
            )

        embed.set_footer(text="LUNARIS Auto-Mapper Engine • Guild Roster Sync Enabled")
        await status_msg.edit(content=None, embed=embed)



    @roster_group.command(name="automap", description="Automatically match and map server members to Guild Roster IGNs.")

    @app_commands.describe(role="Optional Discord Role to map exclusively to a dedicated roster division")
    async def automap_cmd(self, interaction: discord.Interaction, role: Optional[discord.Role] = None):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Only Officers can run this command.", ephemeral=True)
            return

        if role:
            await interaction.response.defer(ephemeral=True)
            await self.process_automap(interaction, role)
        else:
            embed = discord.Embed(
                title="⚡ Auto-Map Role Selector",
                description="Please select which Discord Role you would like to auto-map and sync to the Guild Roster below:",
                color=discord.Color.blue()
            )
            view = AutoMapRoleSelectView(self)
            await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    @roster_group.command(name="map", description="Map a Discord member's In-Game Name (IGN) and/or Class Role.")
    @app_commands.describe(
        member="Optional target Discord member (defaults to yourself)",
        ign="Optional In-Game Name (IGN) in Google Sheets",
        class_name="Optional Class Role (e.g. Lord Knight, High Wizard, Sniper)"
    )
    async def map_cmd(
        self,
        interaction: discord.Interaction,
        member: Optional[discord.Member] = None,
        ign: Optional[str] = None,
        class_name: Optional[str] = None
    ):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Only Officers can run this command.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        target_member = member or (interaction.guild.get_member(interaction.user.id) if interaction.guild else interaction.user)

        ign_map = database.get_member_ign_map()
        m_info = ign_map.get(str(target_member.id)) or ign_map.get(target_member.name.lower()) or {}
        old_ign = m_info.get("ign") or (database.get_member_by_user_id(target_member.id) or {}).get("ign") or ""

        # 1. Handle IGN update if provided
        final_ign = old_ign or target_member.display_name
        ign_updated = False
        master_roster_locations = []
        if ign and ign.strip():
            final_ign = sanitize_input_string(ign, max_len=64)
            database.sync_member_name_change(user_id=target_member.id, new_ign=final_ign, old_ign=old_ign)
            ign_updated = True

            # Synchronize to Master Roster spreadsheet if old_ign exists and is different
            if old_ign and old_ign.lower().strip() != final_ign.lower().strip():
                try:
                    res_roster = await asyncio.to_thread(
                        sheets_service.rename_member_in_master_roster, old_ign, final_ign
                    )
                    if res_roster and res_roster.get("success"):
                        master_roster_locations = res_roster.get("locations", [])
                except Exception as roster_err:
                    logger.warning(f"Failed to auto-rename member in Master Roster: {roster_err}")

        # 2. Handle Class Role update if provided explicitly
        final_class = m_info.get("class", "N/A")
        class_updated = False
        role_assigned_str = ""

        if class_name and class_name.strip():
            final_class = sanitize_input_string(class_name, max_len=64)
            database.register_member_ign(user_id=target_member.id, ign=final_ign, username=target_member.name)
            database.update_member_class(target_member.id, final_class)

            class_updated = True

        # Only assign Discord roles if class was explicitly updated in this command
        if class_updated and final_class and final_class != "N/A" and interaction.guild and isinstance(target_member, discord.Member):
            target_r_obj = find_class_role(interaction.guild, final_class)
            if target_r_obj:
                try:
                    if target_r_obj not in target_member.roles:
                        await target_member.add_roles(target_r_obj, reason=f"/map command by {interaction.user.name}")
                    role_assigned_str = f" & assigned `@ {target_r_obj.name}`"

                    # Strip conflicting class roles
                    for c_name in CANONICAL_CLASSES:
                        c_role = find_class_role(interaction.guild, c_name)
                        if c_role and c_role != target_r_obj and c_role in target_member.roles:
                            try:
                                await target_member.remove_roles(c_role, reason="/map command cleanup")
                            except Exception:
                                pass
                except Exception as err:
                    logger.error(f"Error assigning role in /map: {err}")
                    role_assigned_str = f" (⚠️ Role Hierarchy Blocked: Please drag bot role above class roles!)"

        # 3. Sync to Google Sheets Mapping tab Column C & D + Supabase PostgreSQL identity/class binding
        loop = asyncio.get_event_loop()
        def sync_sheets():
            try:
                st_val = "Mapped" if (final_ign and final_ign.lower() not in ("unmapped", "pending", "n/a") and final_class and final_class != "N/A") else "Pending"
                sheets_service.sync_role_members_to_sheet("Mapping", [{
                    "user_id": target_member.id,
                    "display_name": target_member.display_name,
                    "ign": final_ign,
                    "class_role": final_class,
                    "status": st_val
                }])
            except Exception as e:
                logger.warning(f"Failed to sync /map update to Google Sheets: {e}")

            try:
                from services.supabase_service import (
                    rebind_member_discord_in_supabase,
                    update_member_class_in_supabase,
                    update_member_ign_in_supabase,
                )
                if ign_updated and old_ign and old_ign.strip().lower() != final_ign.strip().lower():
                    update_member_ign_in_supabase(old_ign, final_ign, str(target_member.id))
                if final_ign and final_ign.lower() not in ("unmapped", "pending", "n/a"):
                    rebind_member_discord_in_supabase(final_ign, str(target_member.id), target_member.name)
                if class_updated and final_class and final_class != "N/A" and final_ign:
                    update_member_class_in_supabase(final_ign, final_class)
            except Exception as supa_err:
                logger.warning(f"Failed to sync /map update to Supabase: {supa_err}")
        await loop.run_in_executor(None, sync_sheets)

        # 4. Auto-rename any active submission threads in #dps-submissions and #util-submissions
        renamed_threads = []
        if ign_updated and old_ign and old_ign.lower() != final_ign.lower() and interaction.guild:
            for ch_id in (1549759188325113897, 1549759285418917968):
                sub_ch = interaction.guild.get_channel(ch_id)
                if sub_ch and hasattr(sub_ch, "threads"):
                    for th in sub_ch.threads:
                        if not th.archived:
                            th_lower = th.name.lower()
                            old_lower = old_ign.lower()
                            prog_cog = interaction.client.get_cog("ProgressSubmissionCog")
                            is_bound = bool(
                                prog_cog
                                and hasattr(prog_cog, "_active_threads")
                                and prog_cog._active_threads.get((sub_ch.id, target_member.id)) == th.id
                            )
                            parts = th.name.split("-", 1)
                            is_exact_ign = (len(parts) == 2 and parts[1].strip().lower() == old_lower)
                            if is_bound or is_exact_ign:
                                mode_prefix = "dps" if "dps" in th_lower else "util"
                                new_th_name = f"{mode_prefix}-{final_ign}"[:95]
                                try:
                                    await th.edit(name=new_th_name)
                                    renamed_threads.append(f"`#{new_th_name}`")
                                    prog_cog = interaction.client.get_cog("ProgressSubmissionCog")
                                    if prog_cog and hasattr(prog_cog, "_active_threads"):
                                        prog_cog._active_threads[(sub_ch.id, target_member.id)] = th.id
                                except Exception as th_err:
                                    logger.warning(f"Could not rename thread {th.name}: {th_err}")

        # Build Status response
        if not ign_updated and not class_updated:
            embed = discord.Embed(
                title=f"👤 MEMBER STATUS — {target_member.display_name.upper()}",
                description=f"**Discord Member**: {target_member.mention} (`ID: {target_member.id}`)\n"
                            f"**Registered IGN**: `{final_ign}`\n"
                            f"**Current Class**: `{final_class}`\n\n"
                            f"💡 *Tip: To update IGN or Class, pass `ign:` or `class_name:` parameters in `/map`!*",
                color=discord.Color.blue()
            )
        else:
            changes = []
            if ign_updated:
                changes.append(f"🔹 **IGN**: Updated to `{final_ign}`")
            if master_roster_locations:
                changes.append(f"🔹 **Master Roster Tabs**: Renamed across {', '.join(master_roster_locations)}")
            if class_updated:
                changes.append(f"🔹 **Class**: Updated to `{final_class}`{role_assigned_str}")
            if renamed_threads:
                changes.append(f"🔹 **Submission Thread**: Renamed to {', '.join(renamed_threads)}")

            embed = discord.Embed(
                title="🗺️ MEMBER MAPPING UPDATED",
                description=f"**Discord Member**: {target_member.mention} (`ID: {target_member.id}`)\n\n" +
                            "\n".join(changes) +
                            f"\n\n✅ Successfully synced to Database & Google Sheets **Mapping** tab!",
                color=discord.Color.green()
            )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @map_cmd.autocomplete("class_name")
    async def map_class_autocomplete(self, interaction: discord.Interaction, current: str) -> List[app_commands.Choice[str]]:
        return [
            app_commands.Choice(name=c, value=c)
            for c in CANONICAL_CLASSES if current.lower() in c.lower()
        ][:25]

    @roster_group.command(
        name="sync",
        description="Sync member IGNs and name changes from the Guild Roster into the database."
    )
    async def sync_member_names_cmd(self, interaction: discord.Interaction):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Only Officers can run this command.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        loop = asyncio.get_event_loop()
        res = await loop.run_in_executor(None, sheets_service.sync_all_member_names_from_sheet)

        synced = res.get("synced_count", 0)
        total = res.get("total_checked", 0)
        changes = res.get("changes", [])
        errors = res.get("errors", [])

        if errors:
            await interaction.followup.send(f"⚠️ Encountered errors during sync:\n" + "\n".join(errors), ephemeral=True)
            return

        if synced == 0:
            msg = f"✅ All **{total}** member IGNs are already synchronized with guild records! No discrepancies found."
        else:
            details = "\n".join([f"• `{c.get('old_ign', 'None')}` ➡️ **`{c.get('new_ign')}`** (<@{c.get('user_id')}>)" for c in changes[:15]])
            if len(changes) > 15:
                details += f"\n... and {len(changes) - 15} more."
            msg = (
                f"✅ **Database Name Synchronization Complete!**\n"
                f"Checked **{total}** roster members from the Guild Roster.\n"
                f"Updated **{synced}** name change(s) across `applications`, `member_profiles`, and `guild_settings`:\n\n"
                f"{details}"
            )

        await interaction.followup.send(msg, ephemeral=True)




    @roster_group.command(name="attendance", description="Sync Raid-Helper attendance post to Guild Records & alert officers.")


    @app_commands.describe(
        column="Select attendance column (1 to 6 or 'new' to add column)",
        column_name="Optional custom column header name (e.g. '06 Aug League')",
        link="Optional link or ID of Raid-Helper post (leave empty to auto-grab latest post in channel)",
        guild_type="Select target guild division (Elite Field ROW vs Sub Field ROW)",
        sheet_id="Optional custom Google Sheet ID override"
    )
    @app_commands.choices(
        column=[
            app_commands.Choice(name="Column 1 (ATTENDANCE 1)", value="1"),
            app_commands.Choice(name="Column 2 (ATTENDANCE 2)", value="2"),
            app_commands.Choice(name="Column 3 (ATTENDANCE 3)", value="3"),
            app_commands.Choice(name="Column 4 (ATTENDANCE 4)", value="4"),
            app_commands.Choice(name="Column 5 (ATTENDANCE 5)", value="5"),
            app_commands.Choice(name="Column 6 (ATTENDANCE 6)", value="6"),
            app_commands.Choice(name="➕ Create New Column", value="new")
        ],
        guild_type=[
            app_commands.Choice(name="Auto (Detect from Channel / Title)", value="auto"),
            app_commands.Choice(name="Elite Field ROW (Elite Tab)", value="Elite"),
            app_commands.Choice(name="Sub Field ROW (Sub Tab)", value="Sub")
        ]
    )
    async def attendance_cmd(
        self,
        interaction: discord.Interaction,
        column: Optional[str] = "1",
        column_name: Optional[str] = None,
        link: Optional[str] = None,
        guild_type: Optional[str] = "auto",
        sheet_id: Optional[str] = None
    ):
        # Interactive Setup View if no specific link or custom column_name is passed
        if not link and not column_name and column == "1":
            view = AttendanceSetupView(interaction.channel_id, guild=interaction.guild, interaction=interaction)
            embed = discord.Embed(
                title="📅 AHC Guild Attendance Event Setup",
                description="Select which Event Panel to create in this channel below, or select **Sync Raid-Helper Post** to scan existing posts:",
                color=discord.Color.blue()
            )
            view.interaction = interaction
            await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
            await UserEphemeralManager.register(interaction.user.id, interaction.channel_id, interaction, view)
            return

        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=False)

        # Concurrency Lock Check
        if interaction.id in active_syncs:
            await interaction.followup.send("⏳ An attendance sync is already processing for this interaction.", ephemeral=True)
            return

        async with sync_lock:
            active_syncs.add(interaction.id)
            try:
                target_msg = None
                
                # Case 1: Link or Message ID provided explicitly
                if link and link.strip():

                    link_clean = link.strip()
                    message_id = 0
                    channel_id = interaction.channel_id
                    
                    link_match = re.search(r"/channels/\d+/(\d+)/(\d+)", link_clean)
                    if link_match:
                        channel_id = int(link_match.group(1))
                        message_id = int(link_match.group(2))
                    else:
                        try:
                            message_id = int(link_clean)
                        except ValueError:
                            await interaction.followup.send("❌ Invalid message link or ID provided.", ephemeral=True)
                            return

                    target_channel = self.bot.get_channel(channel_id) or interaction.channel
                    if not target_channel:
                        await interaction.followup.send("❌ Could not locate the target channel.", ephemeral=True)
                        return

                    try:
                        target_msg = await target_channel.fetch_message(message_id)
                    except Exception as e:
                        await interaction.followup.send(f"❌ Failed to fetch Discord message: {e}", ephemeral=True)
                        return
                
                # Case 2: No link provided -> Auto-scan channel history for latest Raid-Helper post
                else:
                    target_channel = interaction.channel
                    async for msg in target_channel.history(limit=50):
                        if msg.embeds:
                            emb = msg.embeds[0]
                            emb_text = (str(emb.title or "") + " " + str(emb.author.name if emb.author else "") + " " + str(emb.description or "")).lower()
                            if "attendance" in emb_text or "accepted" in emb_text or "raid-helper" in str(msg.author.name).lower() or "accepted (" in emb_text:
                                target_msg = msg
                                break

                    if not target_msg:
                        await interaction.followup.send("❌ Could not find any recent Raid-Helper attendance post in this channel. Please paste a message link.", ephemeral=True)
                        return

                if not target_msg.embeds:
                    await interaction.followup.send("❌ The specified message does not contain any embeds (Raid-Helper embed required).", ephemeral=True)
                    return

                target_embed = target_msg.embeds[0]
                parsed_data = parse_raid_helper_embed(target_embed, guild=interaction.guild)
                accepted_members = parsed_data["accepted"]

                if not accepted_members:
                    await interaction.followup.send("⚠️ No accepted members found in the specified Raid-Helper embed.", ephemeral=True)
                    return

                # Determine target Google Sheet Tab ('Elite' vs 'Sub')
                event_title = parsed_data["event_title"]
                event_date_time = parsed_data["date_str"] or "Latest Event"
                
                target_tab = "Elite"
                if guild_type and guild_type != "auto":
                    target_tab = guild_type
                else:
                    ch_name = (target_channel.name if hasattr(target_channel, "name") else "").lower()
                    ev_lower = event_title.lower()
                    if "sub" in ch_name or "sub" in ev_lower:
                        target_tab = "Sub"
                    elif "elite" in ch_name or "elite" in ev_lower:
                        target_tab = "Elite"
                
                col_num = 1
                try:
                    col_num = int(column) if column and column != "new" else 1
                except ValueError:
                    col_num = 1

                sync_result = await sheets_service.sync_party_attendance_to_sheet_async(
                    event_title=event_title,
                    event_date_time=event_date_time,
                    accepted_members=accepted_members,
                    custom_sheet_id=sheet_id,
                    target_tab=target_tab,
                    column_num=col_num,
                    column_name=column_name
                )

                if not sync_result.get("success"):
                    err_msg = sync_result.get("error", "Unknown error")
                    await interaction.followup.send(f"❌ Guild Records Sync Failed: {err_msg}", ephemeral=True)
                    return

                # Save record to Database
                log_entries = []
                for m_name in accepted_members:
                    log_entries.append({"discord_name": m_name, "ign": m_name, "status": "Accepted"})

                database.save_attendance_event_log(
                    event_title=event_title,
                    event_type="Raid-Helper",
                    event_date=event_date_time,
                    event_time="",
                    host=parsed_data["host"],
                    message_id=target_msg.id,
                    log_entries=log_entries
                )

                # Build Dashboard Embed Response
                synced_cnt = sync_result.get("synced_count", 0)
                total_cnt = sync_result.get("total_roster_count", 0)
                missing_by_officer = sync_result.get("missing_by_officer", {})
                tab_label = "Elite Field ROW" if target_tab == "Elite" else "Sub Field ROW"

                col_header = column_name.strip() if column_name else f"Column {column}"

                embed = discord.Embed(
                    title=f"📋 ATTENDANCE DASHBOARD — {event_title.upper()}",
                    description=f"**Division**: 🛡️ **{tab_label}** (Tab: `{target_tab}`)\n"
                                f"**Target Header**: `{col_header}`\n"
                                f"**Event Info**: {parsed_data['date_str'] or 'Active Event'} | **Host**: {parsed_data['host']}\n"
                                f"✅ **Status**: `{synced_cnt}/{total_cnt}` Members Marked Present (`TRUE`) in Google Sheets",
                    color=discord.Color.green() if target_tab == "Elite" else discord.Color.purple()
                )

                # Format Squad Officer Missing Roster Breakdown
                officer_lines = []
                for off_name, missing_list in missing_by_officer.items():
                    if missing_list:
                        missing_str = ", ".join(missing_list)
                        officer_lines.append(f"🛡️ **@{off_name}** (*{len(missing_list)} Missing to PM*):\n└ `{missing_str}`")
                    else:
                        officer_lines.append(f"🛡️ **@{off_name}**: ✅ All Squad Members Present!")

                if officer_lines:
                    embed.add_field(
                        name="📊 Squad Officer Missing Roster Breakdown",
                        value="\n".join(officer_lines),
                        inline=False
                    )

                embed.set_footer(text="AHC Attendance Bot • Click buttons below for officer actions")

                view = AttendanceDashboardView(result_data=sync_result, guild=interaction.guild)
                await interaction.followup.send(embed=embed, view=view)

            finally:
                active_syncs.remove(interaction.id)

    @roster_group.command(name="role", description="Manage guild division & class roles for members.")
    @app_commands.describe(
        member="Optional member to manage (leave empty for Role Dashboard)",
        role="Optional role to assign directly (e.g. @Lord Knight - ROW, @Elite Field ROW)"
    )
    async def role_cmd(
        self,
        interaction: discord.Interaction,
        member: Optional[discord.Member] = None,
        role: Optional[discord.Role] = None
    ):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Only Officers can run this command.", ephemeral=True)
            return

        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        if member and role:
            # Direct Role Assignment Workflow
            r_name = role.name
            guild = interaction.guild
            ign_map = database.get_member_ign_map()
            m_info = ign_map.get(str(member.id)) or ign_map.get(member.name.lower()) or {}
            ign = m_info.get("ign", member.display_name)
            current_class = m_info.get("class", "N/A")

            # Check if role is a Class Role (- ROW or known class)
            matched_class = None
            for c_name in CANONICAL_CLASSES:
                c_role = find_class_role(guild, c_name)
                if c_role and c_role.id == role.id:
                    matched_class = c_name
                    break

            if matched_class:
                # Assign class role & clean up others
                try:
                    if role not in member.roles:
                        await member.add_roles(role, reason=f"/role command by {interaction.user.name}")
                    for c_name in CANONICAL_CLASSES:
                        other_r = find_class_role(guild, c_name)
                        if other_r and other_r.id != role.id and other_r in member.roles:
                            try:
                                await member.remove_roles(other_r, reason="/role command cleanup")
                            except Exception:
                                pass

                    database.register_member_ign(user_id=member.id, ign=ign, username=member.name)
                    database.update_member_class(member.id, matched_class)

                    # Sync Column D to Google Sheets
                    await asyncio.to_thread(sheets_service.sync_role_members_to_sheet, "Mapping", [{
                        "user_id": member.id,
                        "display_name": member.display_name,
                        "ign": ign,
                        "class_role": matched_class,
                        "status": "Mapped"
                    }])

                    embed = discord.Embed(
                        title="🎭 CLASS ROLE ASSIGNED & SYNCED",
                        description=f"**Member**: {member.mention} (`{member.display_name}`)\n"
                                    f"**Assigned Role**: {role.mention}\n"
                                    f"**Updated Class**: `{matched_class}`\n\n"
                                    f"✅ Assigned in Discord & updated **Column D (`Class / Role`)** in Google Sheets!",
                        color=discord.Color.green()
                    )
                    await interaction.followup.send(embed=embed, ephemeral=True)
                    return
                except Exception as err:
                    logger.error(f"Error assigning role in /role: {err}")
                    await interaction.followup.send(
                        f"⚠️ **Role Hierarchy Warning**: Discord blocked assigning {role.mention}! "
                        f"Please open **Server Settings ➔ Roles** and drag the **`AHC Onboarding`** role ABOVE {role.mention}.",
                        ephemeral=True
                    )
                    return

            # Check if role is a Division Role (Elite vs Sub)
            elite_role = find_guild_role(guild, "Elite Field ROW") or find_guild_role(guild, "Elite")
            sub_role = find_guild_role(guild, "Sub Field ROW") or find_guild_role(guild, "Sub")

            if (elite_role and role.id == elite_role.id) or (sub_role and role.id == sub_role.id):
                try:
                    if role not in member.roles:
                        await member.add_roles(role, reason=f"/role command by {interaction.user.name}")
                    # B07-F20: Guard against elite_role being None
                    other_div = sub_role if (elite_role and role.id == elite_role.id) else elite_role
                    if other_div and other_div in member.roles:
                        await member.remove_roles(other_div, reason="/role command conflict resolution")

                    # B07-F13: Update local division in database
                    div_name = "Elite" if (elite_role and role.id == elite_role.id) else "Sub"
                    database.update_member_division(member.id, div_name)

                    embed = discord.Embed(
                        title="🛡️ DIVISION ROLE ASSIGNED",
                        description=f"**Member**: {member.mention} (`{member.display_name}`)\n"
                                    f"**Assigned Division**: {role.mention}\n\n"
                                    f"✅ Assigned in Discord & strictly enforced 1-Division role rule!",
                        color=discord.Color.green()
                    )
                    await interaction.followup.send(embed=embed, ephemeral=True)
                    return
                except Exception as err:
                    await interaction.followup.send(f"❌ Failed to assign division role: {err}", ephemeral=True)
                    return

            # General role assignment fallback (B07-F14)
            privileged_perms = (
                role.permissions.administrator
                or role.permissions.manage_guild
                or role.permissions.manage_roles
                or role.permissions.manage_channels
                or role.permissions.kick_members
                or role.permissions.ban_members
                or role.permissions.mention_everyone
            )
            if privileged_perms:
                await interaction.followup.send("❌ Cannot assign privileged or administrative roles via /role command.", ephemeral=True)
                return

            if guild and guild.me and role >= guild.me.top_role:
                await interaction.followup.send(f"❌ Bot role hierarchy prevents assigning {role.mention}.", ephemeral=True)
                return

            caller = interaction.user
            if guild and caller.id != guild.owner_id and hasattr(caller, "top_role") and role >= caller.top_role:
                await interaction.followup.send("❌ Cannot assign a role equal to or higher than your own highest role.", ephemeral=True)
                return

            try:
                if role not in member.roles:
                    await member.add_roles(role, reason=f"/role command by {interaction.user.name}")
                await interaction.followup.send(f"✅ Successfully assigned {role.mention} to {member.mention}!", ephemeral=True)
            except Exception as err:
                await interaction.followup.send(f"❌ Failed to assign role: {err}", ephemeral=True)
            return

        elif member:
            ign_map = database.get_member_ign_map()
            mem_info = ign_map.get(str(member.id)) or ign_map.get(member.name.lower()) or {}
            roles_str = ", ".join([r.name for r in member.roles if r.name != "@everyone"]) or "None"

            embed = discord.Embed(
                title=f"👤 MEMBER ROLE MANAGEMENT — {member.display_name.upper()}",
                description=f"**Discord Tag**: {member.mention} ({member.name})\n"
                            f"**In-Game Name (IGN)**: `{mem_info.get('ign', 'N/A')}`\n"
                            f"**Current Class**: `{mem_info.get('class', 'N/A')}`\n"
                            f"**Active Roles**: `{roles_str}`",
                color=discord.Color.gold()
            )
            embed.set_footer(text="Click buttons below to assign Elite Field ROW or Sub Field ROW")
            view = MemberRoleManagementView(target_member=member, member_info=mem_info)
            await interaction.followup.send(embed=embed, view=view)
        else:

            guild = interaction.guild
            elite_role = find_guild_role(guild, "Elite Field ROW") or find_guild_role(guild, "Elite")
            sub_role = find_guild_role(guild, "Sub Field ROW") or find_guild_role(guild, "Sub")

            elite_members = [m.display_name for m in guild.members if elite_role and elite_role in m.roles and not m.bot]
            sub_members = [m.display_name for m in guild.members if sub_role and sub_role in m.roles and not m.bot]
            duplicate_members = [m.display_name for m in guild.members if elite_role and sub_role and elite_role in m.roles and sub_role in m.roles and not m.bot]

            dup_str = f"\n⚠️ **Duplicate Conflicts Detected**: `{len(duplicate_members)}` members hold BOTH roles!" if duplicate_members else "\n✅ **Role Exclusivity**: 0 Duplicate conflicts."

            embed = discord.Embed(
                title="🛡️ GUILD ROLE MANAGEMENT DASHBOARD",
                description=(
                    f"Manage Division Roles for **{guild.name}**:\n\n"
                    f"⚔️ **@Elite Field ROW**: `{len(elite_members)}` Active Members\n"
                    f"🛡️ **@Sub Field ROW**: `{len(sub_members)}` Active Members"
                    f"{dup_str}\n\n"
                    f"Select a role from the dropdown below to view member names or transfer roster!"
                ),
                color=discord.Color.blue()
            )
            embed.set_footer(text="LUNARIS Role Management • Strict 1-Division Exclusivity Enforced")
            view = MassRoleSyncDashboardView(guild=guild)
            await interaction.followup.send(embed=embed, view=view)

    @app_commands.command(name="lineup", description="View the visual Elite or Sub 5-man party grid lineups.")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(
        division="Select division lineup to view (Elite or Sub)"
    )
    @app_commands.choices(division=[
        app_commands.Choice(name="🛡️ Elite Field ROW", value="Elite"),
        app_commands.Choice(name="⚔️ Sub Field ROW", value="Sub")
    ])
    async def lineup_cmd(self, interaction: discord.Interaction, division: Optional[app_commands.Choice[str]] = None):
        if not await enforce_bot_channel(interaction):
            return
        target_tab = division.value if division else "Elite"
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=False)

        embed = await build_lineup_embed(target_tab)
        await interaction.followup.send(embed=embed)


def find_guild_role(guild: discord.Guild, target_name: str) -> Optional[discord.Role]:
    if not guild:
        return None

    # 1. Check DB mapped roles for this guild
    mappings = database.get_guild_division_roles(guild.id)
    t_lower = target_name.lower()
    if t_lower in ("elite", "elite field row"):
        r = guild.get_role(mappings.get("elite_role_id", 0))
        if r:
            return r
    elif t_lower in ("sub", "sub field row"):
        r = guild.get_role(mappings.get("sub_role_id", 0))
        if r:
            return r

    # 2. Search exact match
    for role in guild.roles:
        if role.name.lower() == t_lower:
            return role

    # 3. Search fuzzy match
    for role in guild.roles:
        if t_lower in role.name.lower():
            return role

    # 4. Search partial match for elite or sub
    if "elite" in t_lower:
        for role in guild.roles:
            if "elite" in role.name.lower():
                return role
    elif "sub" in t_lower:
        for role in guild.roles:
            if "sub" in role.name.lower():
                return role

    return None


def find_class_role(guild: discord.Guild, class_name: str) -> Optional[discord.Role]:
    if not guild or not class_name:
        return None

    clean_c = class_name.strip().lower()

    aliases = [clean_c]
    if clean_c in ("assassin x", "assassin cross", "sinx", "assassin"):
        aliases.extend(["sinx", "assassin x", "assassin cross", "assassin"])
    elif clean_c in ("lord knight", "lk"):
        aliases.extend(["lord knight", "lk"])
    elif clean_c in ("paladin", "pala"):
        aliases.extend(["paladin", "pala"])
    elif clean_c in ("high wizard", "hw", "wizard"):
        aliases.extend(["wizard", "high wizard", "hw"])
    elif clean_c in ("high priest", "hp", "priest"):
        aliases.extend(["high priest", "hp", "priest"])
    elif clean_c in ("whitesmith", "ws", "blacksmith"):
        aliases.extend(["whitesmith", "ws", "blacksmith"])
    elif clean_c in ("creator", "alchemist"):
        aliases.extend(["alchemist", "creator"])
    elif clean_c in ("bard", "dancer", "bard/dancer"):
        aliases.extend(["bard/dancer", "bard", "dancer"])
    elif clean_c in ("champion", "champ", "monk"):
        aliases.extend(["champion", "champ", "monk"])


    # 1. Strictly try exact match with " - ROW" suffix
    for alias in aliases:
        target_name = f"{alias} - row"
        for role in guild.roles:
            if role.name.lower() == target_name:
                return role

    # 2. Try exact match without suffix (excluding - ROO)
    for alias in aliases:
        for role in guild.roles:
            r_lower = role.name.lower()
            if r_lower == alias and "roo" not in r_lower:
                return role

    # 3. Substring match strictly requiring "row" and excluding "roo"
    for alias in aliases:
        for role in guild.roles:
            r_lower = role.name.lower()
            if alias in r_lower and "row" in r_lower and "roo" not in r_lower:
                return role

    # 4. General substring match excluding "roo"
    for alias in aliases:
        for role in guild.roles:
            r_lower = role.name.lower()
            if alias in r_lower and "roo" not in r_lower:
                return role

    return None




class MapDivisionRolesModal(discord.ui.Modal):

    def __init__(self, guild_id: int):
        super().__init__(title="Map Custom Guild Divisions")
        self.guild_id = guild_id
        
        db_map = database.get_guild_division_roles(guild_id)

        self.d1_role_input = discord.ui.TextInput(
            label="Division 1 Target Role (Name or ID)",
            placeholder="e.g. Main Guild, @Elite, Alpha Squad, 123456789",
            default=db_map.get("div1_name", "Elite Field ROW"),
            required=True
        )
        self.d1_tab_input = discord.ui.TextInput(
            label="Division 1 Roster Section Name",
            placeholder="e.g. Elite, Main, Alpha (Default: Elite)",
            default=db_map.get("div1_tab", "Elite"),
            required=True
        )
        self.d2_role_input = discord.ui.TextInput(
            label="Division 2 Target Role (Name or ID)",
            placeholder="e.g. Academy, @Sub, Beta Squad, 987654321",
            default=db_map.get("div2_name", "Sub Field ROW"),
            required=True
        )
        self.d2_tab_input = discord.ui.TextInput(
            label="Division 2 Roster Section Name",
            placeholder="e.g. Sub, Academy, Beta (Default: Sub)",
            default=db_map.get("div2_tab", "Sub"),
            required=True
        )
        self.add_item(self.d1_role_input)
        self.add_item(self.d1_tab_input)
        self.add_item(self.d2_role_input)
        self.add_item(self.d2_tab_input)

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        d1_r_val = self.d1_role_input.value.strip()
        d1_t_val = self.d1_tab_input.value.strip() or "Elite"
        d2_r_val = self.d2_role_input.value.strip()
        d2_t_val = self.d2_tab_input.value.strip() or "Sub"

        e_role = find_guild_role(guild, d1_r_val) if not d1_r_val.isdigit() else guild.get_role(int(d1_r_val))
        s_role = find_guild_role(guild, d2_r_val) if not d2_r_val.isdigit() else guild.get_role(int(d2_r_val))

        if not e_role or not s_role:
            await interaction.response.send_message("❌ Could not locate one or both roles in server. Please check the role names/IDs.", ephemeral=True)
            return

        database.set_guild_division_roles(
            guild.id,
            e_role.id,
            s_role.id,
            div1_name=e_role.name,
            div1_tab=d1_t_val,
            div2_name=s_role.name,
            div2_tab=d2_t_val
        )
        await interaction.response.send_message(
            f"✅ **Custom Guild Divisions Mapped for {guild.name}**!\n\n"
            f"1️⃣ **Division 1**: {e_role.mention} ➔ Tab: `{d1_t_val}`\n"
            f"2️⃣ **Division 2**: {s_role.mention} ➔ Tab: `{d2_t_val}`",
            ephemeral=True
        )



class MemberRoleManagementView(discord.ui.View):
    def __init__(self, target_member: discord.Member, member_info: dict):
        super().__init__(timeout=86400)
        self.target_member = target_member
        self.member_info = member_info

    @discord.ui.button(label="🛡️ Move to Elite Field ROW", style=discord.ButtonStyle.success, custom_id="role_move_elite")
    async def move_elite(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Only Officers can manage member roles.", ephemeral=True)
            return

        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        elite_role = find_guild_role(guild, "Elite Field ROW") or find_guild_role(guild, "Elite")
        sub_role = find_guild_role(guild, "Sub Field ROW") or find_guild_role(guild, "Sub")

        if not elite_role:
            await interaction.followup.send("❌ Elite role is not configured or does not exist on this server.", ephemeral=True)
            return
        if guild and guild.me and elite_role >= guild.me.top_role:
            await interaction.followup.send(f"❌ Bot role hierarchy prevents assigning {elite_role.mention}.", ephemeral=True)
            return

        try:
            if elite_role not in self.target_member.roles:
                await self.target_member.add_roles(elite_role, reason="Assigned Elite Field ROW")
            roles_to_remove = [r for r in (sub_role,) if r and r in self.target_member.roles]
            if roles_to_remove:
                await self.target_member.remove_roles(*roles_to_remove, reason="Promoted to Elite Field ROW")

            database.update_member_division(self.target_member.id, "Elite")
            await interaction.followup.send(f"✅ **{self.target_member.display_name}** has been moved to **{elite_role.name}**!", ephemeral=True)
        except Exception as e:
            await interaction.followup.send(f"❌ Failed to update Discord roles: {e}", ephemeral=True)

    @discord.ui.button(label="⚔️ Move to Sub Field ROW", style=discord.ButtonStyle.primary, custom_id="role_move_sub")
    async def move_sub(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Only Officers can manage member roles.", ephemeral=True)
            return

        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        elite_role = find_guild_role(guild, "Elite Field ROW") or find_guild_role(guild, "Elite")
        sub_role = find_guild_role(guild, "Sub Field ROW") or find_guild_role(guild, "Sub")

        if not sub_role:
            await interaction.followup.send("❌ Sub role is not configured or does not exist on this server.", ephemeral=True)
            return
        if guild and guild.me and sub_role >= guild.me.top_role:
            await interaction.followup.send(f"❌ Bot role hierarchy prevents assigning {sub_role.mention}.", ephemeral=True)
            return

        try:
            if sub_role not in self.target_member.roles:
                await self.target_member.add_roles(sub_role, reason="Assigned Sub Field ROW")
            roles_to_remove = [r for r in (elite_role,) if r and r in self.target_member.roles]
            if roles_to_remove:
                await self.target_member.remove_roles(*roles_to_remove, reason="Moved to Sub Field ROW")

            database.update_member_division(self.target_member.id, "Sub")
            await interaction.followup.send(f"✅ **{self.target_member.display_name}** has been moved to **{sub_role.name}**!", ephemeral=True)
        except Exception as e:
            await interaction.followup.send(f"❌ Failed to update Discord roles: {e}", ephemeral=True)


class AutoMapCategorySelectView(discord.ui.View):
    def __init__(self, cog):
        super().__init__(timeout=180)
        self.cog = cog

    @discord.ui.button(label="🛡️ Auto-Map Guild Divisions (Elite / Sub)", style=discord.ButtonStyle.success, row=0)
    async def automap_divisions(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed = discord.Embed(
            title="🛡️ Auto-Map Guild Divisions",
            description="Select which Discord Role you would like to auto-map to **Elite** or **Sub** rosters below:",
            color=discord.Color.blue()
        )
        view = AutoMapRoleSelectView(self.cog)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="🎭 Auto-Map Class Roles (- ROW)", style=discord.ButtonStyle.primary, row=0)
    async def automap_classes(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        if not guild:
            await interaction.followup.send("❌ Guild context missing.", ephemeral=True)
            return

        ign_map = database.get_member_ign_map()
        class_role_objects = {}
        for c_name in CANONICAL_CLASSES:
            r_obj = find_class_role(guild, c_name)
            if r_obj and r_obj not in class_role_objects.values():
                class_role_objects[c_name.lower()] = r_obj

        main_guild_role = (
            guild.get_role(config.MEMBER_ROLE_ID)
            or find_guild_role(guild, "Member - RONW")
            or find_guild_role(guild, "AHC - RO: The New World")
            or find_guild_role(guild, "AHC - ROW")
        )
        elite_role = find_guild_role(guild, "Elite Field ROW") or find_guild_role(guild, "Elite")
        sub_role = find_guild_role(guild, "Sub Field ROW") or find_guild_role(guild, "Sub")

        k_grid_map = await asyncio.to_thread(sheets_service.get_k_grid_class_map)

        target_members = []
        for m in guild.members:
            if m.bot:
                continue
            norm_dname = sheets_service.normalize_ign_string(m.display_name)
            norm_mname = sheets_service.normalize_ign_string(m.name)
            is_guild_member = bool(
                (main_guild_role and main_guild_role in m.roles) or
                (elite_role and elite_role in m.roles) or
                (sub_role and sub_role in m.roles) or
                str(m.id) in ign_map or
                m.name.lower() in ign_map or
                norm_dname in k_grid_map or
                norm_mname in k_grid_map or
                any(c_role in m.roles for c_role in class_role_objects.values())
            )
            if is_guild_member:
                target_members.append(m)

        if not target_members:
            target_members = [m for m in guild.members if not m.bot]

        total_members = len(target_members)
        mapped_count = 0


        prog_embed = discord.Embed(
            title="⏳ Auto-Mapping Class Roles...",
            description=f"Processing member **`[0/{total_members}]`** (0%)... Please wait, do not double-click!",
            color=discord.Color.gold()
        )
        msg = await interaction.followup.send(embed=prog_embed, ephemeral=True)

        permission_errors = 0
        roles_added_count = 0
        mapping_data_for_sheet = []
        for idx, member in enumerate(target_members, start=1):
            m_info = ign_map.get(str(member.id)) or ign_map.get(member.name.lower()) or {}
            ign = m_info.get("ign", member.display_name)
            current_db_class = m_info.get("class", "N/A")

            # Check if member holds any class role in Discord
            discord_class = None
            for c_name in CANONICAL_CLASSES:
                role_obj = find_class_role(guild, c_name)
                if role_obj and role_obj in member.roles:
                    discord_class = c_name
                    break

            final_class = "N/A"
            if discord_class:
                final_class = discord_class
            elif current_db_class and current_db_class != "N/A":
                final_class = current_db_class
            else:
                # Check K1:X43 grid using Unicode & Emoji normalized fuzzy matching!
                norm_dname = sheets_service.normalize_ign_string(member.display_name)
                norm_mname = sheets_service.normalize_ign_string(member.name)
                norm_ign = sheets_service.normalize_ign_string(ign)
                k_class = (
                    k_grid_map.get(norm_dname) or
                    k_grid_map.get(norm_mname) or
                    k_grid_map.get(norm_ign) or
                    k_grid_map.get(member.display_name.lower()) or
                    k_grid_map.get(ign.lower())
                )
                if k_class:
                    final_class = k_class

            if final_class and final_class != "N/A":
                database.register_member_ign(member.id, ign, member.name)
                database.update_member_class(member.id, final_class)
                mapped_count += 1

                # Assign Discord role if member doesn't have it yet
                target_r_obj = find_class_role(guild, final_class)
                role_added_successfully = (target_r_obj in member.roles) if target_r_obj else False
                if target_r_obj and not role_added_successfully:
                    try:
                        await member.add_roles(target_r_obj, reason=f"Auto-Map: Assigning Class Role {target_r_obj.name}")
                        roles_added_count += 1
                        role_added_successfully = True
                        await asyncio.sleep(0.05)
                    except Exception as err:
                        logger.error(f"Failed adding class role '{target_r_obj.name}' to {member.display_name}: {err}")
                        permission_errors += 1

                # Clean up any OTHER class roles member might hold ONLY if target role assignment succeeded (B07-F12)
                if role_added_successfully:
                    for c_lower, c_role in class_role_objects.items():
                        if c_role != target_r_obj and c_role in member.roles:
                            try:
                                await member.remove_roles(c_role, reason="Auto-Map Cleanup: Single Class Role Rule")
                                await asyncio.sleep(0.05)
                            except Exception as err:
                                logger.error(f"Failed removing class role '{c_role.name}' from {member.display_name}: {err}")
                                permission_errors += 1

            mapping_data_for_sheet.append({
                "user_id": member.id,
                "display_name": member.display_name,
                "ign": ign,
                "class_role": final_class
            })

            if idx % 5 == 0 or idx == total_members:
                pct = int((idx / total_members) * 100)
                prog_embed.description = f"Processing member **`[{idx}/{total_members}]`** ({pct}%)... Please wait!"
                try:
                    await msg.edit(embed=prog_embed)
                except Exception:
                    pass
            await asyncio.sleep(0.02)

        # Sync Column D to Google Sheets Mapping Tab (B07-F15: offloaded to thread)
        if mapping_data_for_sheet:
            try:
                await asyncio.to_thread(sheets_service.sync_role_members_to_sheet, "Mapping", mapping_data_for_sheet)
            except Exception as e:
                logger.warning(f"Failed to sync Mapping sheet Column D: {e}")

        perm_warn = (
            f"\n\n⚠️ **Role Hierarchy Warning ({permission_errors} Failed Updates)**: Discord blocked assigning roles! "
            f"Please open **Server Settings ➔ Roles** and drag the **`Lunaris Onboarding`** role **ABOVE** all `- ROW` class roles."
            if permission_errors > 0 else ""
        )

        done_embed = discord.Embed(
            title="🎭 CLASS ROLE TWO-WAY AUTO-MAP COMPLETE",
            description=f"✅ Successfully processed **`{mapped_count}`** members holding `@{main_guild_role.name if main_guild_role else 'Member - RONW'}`!\n"
                        f"⚡ **Discord Roles Added**: `{roles_added_count}` new class roles assigned in Discord!\n"
                        f"📊 **Google Sheets**: Synced all member classes to **Column D (`Class / Role`)** in `Mapping` sheet!\n"
                        f"⚠️ **Role Exclusivity**: Previous/extra class roles cleaned up to strict 1-Class role per member.{perm_warn}",
            color=discord.Color.green() if permission_errors == 0 else discord.Color.gold()
        )
        await msg.edit(embed=done_embed)


    @discord.ui.button(label="⚡ Map division members", style=discord.ButtonStyle.danger, row=1)
    async def automap_everything(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed = discord.Embed(
            title="⚡ Map division members",
            description="Select a Division Role to auto-map Divisions, followed automatically by full Class Roles (`- ROW`) sync across the server:",
            color=discord.Color.gold()
        )
        view = AutoMapRoleSelectView(self.cog, sync_classes=True)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="🔙 Back to Role Dashboard", style=discord.ButtonStyle.secondary, row=1)
    async def back_to_dashboard(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        elite_role = find_guild_role(guild, "Elite Field ROW") or find_guild_role(guild, "Elite")
        sub_role = find_guild_role(guild, "Sub Field ROW") or find_guild_role(guild, "Sub")

        elite_members = [m.display_name for m in guild.members if elite_role and elite_role in m.roles and not m.bot]
        sub_members = [m.display_name for m in guild.members if sub_role and sub_role in m.roles and not m.bot]
        duplicate_members = [m.display_name for m in guild.members if elite_role and sub_role and elite_role in m.roles and sub_role in m.roles and not m.bot]

        dup_str = f"\n⚠️ **Duplicate Conflicts Detected**: `{len(duplicate_members)}` members hold BOTH roles!" if duplicate_members else "\n✅ **Role Exclusivity**: 0 Duplicate conflicts."

        embed = discord.Embed(
            title="🛡️ GUILD ROLE MANAGEMENT DASHBOARD",
            description=(
                f"Manage Division Roles for **{guild.name}**:\n\n"
                f"⚔️ **@Elite Field ROW**: `{len(elite_members)}` Active Members\n"
                f"🛡️ **@Sub Field ROW**: `{len(sub_members)}` Active Members"
                f"{dup_str}\n\n"
                f"Select a role from the dropdown below to view member names or transfer roster!"
            ),
            color=discord.Color.blue()
        )
        embed.set_footer(text="AHC Role Management • Strict 1-Division Exclusivity Enforced")
        view = MassRoleSyncDashboardView(guild=guild)
        await interaction.response.edit_message(embed=embed, view=view)


class MassRoleSyncDashboardView(discord.ui.View):
    def __init__(self, guild: Optional[discord.Guild] = None):
        super().__init__(timeout=86400)
        self.guild = guild

        role_options = []
        if guild:
            # Dynamically fetch top roles in guild excluding bot roles, @everyone, and - ROO roles
            g_roles = [
                r for r in reversed(guild.roles)
                if not r.is_default() and not r.managed and "roo" not in r.name.lower()
            ]
            for r in g_roles[:24]:
                m_count = len([m for m in guild.members if r in m.roles and not m.bot])
                role_options.append(discord.SelectOption(
                    label=f"{r.name[:50]}",
                    value=str(r.id),
                    description=f"{m_count} Active Members"
                ))

        if not role_options:
            role_options.append(discord.SelectOption(label="No Roles Found", value="0", description="No roles in server"))

        select = discord.ui.Select(placeholder="🛡️ Select Any Server Role to View Roster...", options=role_options, row=0)
        select.callback = self.role_select_cb
        self.add_item(select)

    async def role_select_cb(self, interaction: discord.Interaction):
        role_id = int(interaction.data["values"][0])
        guild = interaction.guild
        target_role = guild.get_role(role_id) if role_id else None

        if not target_role:
            await interaction.response.send_message("❌ Selected role not found in server.", ephemeral=True)
            return

        members = [m.display_name for m in guild.members if target_role in m.roles and not m.bot]
        m_lines = "\n".join([f"• {n}" for n in sorted(members)]) if members else "*None*"
        if len(m_lines) > 1800:
            m_lines = m_lines[:1800] + "\n*...and more*"

        embed = discord.Embed(
            title=f"🛡️ ROLE ROSTER — @{target_role.name.upper()}",
            description=f"**Total Members**: `{len(members)}`\n\n**Active Members**:\n{m_lines}",
            color=discord.Color.gold()
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="⚡ Auto-Map Server Members", style=discord.ButtonStyle.primary, custom_id="role_automap_btn", row=1)
    async def automap_members_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Only Officers can run automap.", ephemeral=True)
            return

        cog = interaction.client.get_cog("AttendanceCog")
        if cog:
            embed = discord.Embed(
                title="⚡ Auto-Map Category Selection",
                description="Please select what you would like to auto-map below:\n\n"
                            "1️⃣ **🛡️ Auto-Map Guild Divisions**: Map `@Elite Field ROW` & `@Sub Field ROW` roles to Sheet tabs.\n"
                            "2️⃣ **🎭 Auto-Map Class Roles**: Map `@<Class> - ROW` roles into Database & Sheet.\n"
                            "3️⃣ **⚡ Map division members**: Map Divisions and Class roles together.",
                color=discord.Color.blue()
            )
            view = AutoMapCategorySelectView(cog)
            await interaction.response.edit_message(embed=embed, view=view)
        else:
            await interaction.response.send_message("❌ AttendanceCog is not loaded.", ephemeral=True)



    @discord.ui.button(label="⚙️ Map Custom Division Roles", style=discord.ButtonStyle.secondary, custom_id="role_map_roles", row=1)
    async def map_roles_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Only Officers can map division roles.", ephemeral=True)
            return

        await interaction.response.send_modal(MapDivisionRolesModal(interaction.guild_id))

    @discord.ui.button(label="⚡ Run Mass Role Sync", style=discord.ButtonStyle.danger, custom_id="role_mass_sync", row=1)
    async def mass_sync_roles(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_mass_sync(interaction)

    async def handle_mass_sync(self, interaction: discord.Interaction):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ Only Officers can run mass role sync.", ephemeral=True)
            return

        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        res = await sheets_service.get_sheet_roster_divisions_async()
        if not res.get("success"):
            await interaction.followup.send(f"❌ Failed to fetch guild roster: {res.get('error')}", ephemeral=True)
            return

        divisions = res.get("divisions", {})
        elite_names = set(n.lower() for n in divisions.get("Elite", []))
        sub_names = set(n.lower() for n in divisions.get("Sub", []))

        ign_map = database.get_member_ign_map()

        guild = interaction.guild
        if not guild:
            await interaction.followup.send("❌ Must be run inside a Discord server.", ephemeral=True)
            return

        elite_role = find_guild_role(guild, "Elite Field ROW") or find_guild_role(guild, "Elite")
        sub_role = find_guild_role(guild, "Sub Field ROW") or find_guild_role(guild, "Sub")
        main_guild_role = (
            guild.get_role(config.MEMBER_ROLE_ID)
            or find_guild_role(guild, "Member - RONW")
            or find_guild_role(guild, "AHC - RO: The New World")
            or find_guild_role(guild, "AHC - ROW")
        )

        target_members = []
        for m in guild.members:
            if m.bot:
                continue
            norm_dname = sheets_service.normalize_ign_string(m.display_name)
            norm_mname = sheets_service.normalize_ign_string(m.name)
            is_guild_member = bool(
                (main_guild_role and main_guild_role in m.roles) or
                (elite_role and elite_role in m.roles) or
                (sub_role and sub_role in m.roles) or
                str(m.id) in ign_map or
                m.name.lower() in ign_map or
                m.display_name.lower() in elite_names or
                m.display_name.lower() in sub_names or
                norm_dname in {sheets_service.normalize_ign_string(x) for x in elite_names} or
                norm_dname in {sheets_service.normalize_ign_string(x) for x in sub_names}
            )
            if is_guild_member:
                target_members.append(m)

        if not target_members:
            target_members = [m for m in guild.members if not m.bot]

        total_members = len(target_members)

        prog_embed = discord.Embed(
            title="⏳ Running Mass Division Role Sync...",
            description=f"Syncing member **`[0/{total_members}]`** (0%)... Please wait, do not double-click!",
            color=discord.Color.gold()
        )
        msg = await interaction.followup.send(embed=prog_embed, ephemeral=True)

        updated_count = 0
        elite_count = 0
        sub_count = 0
        class_sync_count = 0
        resolved_conflicts = 0

        for idx, member in enumerate(target_members, start=1):

            m_lower = member.name.lower()
            d_lower = member.display_name.lower()
            norm_disp = normalize_unicode_name(member.display_name).lower()
            pilot_name = sheets_service.clean_pilot_name(member.display_name).lower()

            # Extract bracket candidates e.g. Ahps(Kite) -> "kite"
            bracket_match = re.search(r"[\(\[\{]([^\)\]\}]+)[\)\]\}]", member.display_name)
            bracket_inside = bracket_match.group(1).strip().lower() if bracket_match else ""

            m_info = ign_map.get(str(member.id), {})
            mapped_ign = m_info.get("ign", "").lower()

            candidate_names = {m_lower, d_lower, norm_disp, pilot_name}
            if bracket_inside:
                candidate_names.add(bracket_inside)
            if mapped_ign:
                candidate_names.add(mapped_ign)
            candidate_names.discard("")

            # Division Role Sync (Elite vs Sub only - Class Roles are completely untouched)
            is_elite = any(c in elite_names for c in candidate_names)
            is_sub = any(c in sub_names for c in candidate_names)

            if elite_role and sub_role:
                try:
                    if elite_role in member.roles and sub_role in member.roles:
                        resolved_conflicts += 1
                        if is_sub:
                            await member.remove_roles(elite_role, reason="Conflict Resolver: Member in Sub Roster")
                        else:
                            await member.remove_roles(sub_role, reason="Conflict Resolver: Member in Elite Roster")
                        await asyncio.sleep(0.05)

                    if is_elite:
                        elite_count += 1
                        if sub_role in member.roles:
                            await member.remove_roles(sub_role, reason="Mass Sync - Elite Roster")
                            updated_count += 1
                            await asyncio.sleep(0.05)
                        if elite_role not in member.roles:
                            await member.add_roles(elite_role, reason="Mass Sync - Elite Roster")
                            updated_count += 1
                            await asyncio.sleep(0.05)
                        database.update_member_division(member.id, "Elite")
                    elif is_sub:
                        sub_count += 1
                        if elite_role in member.roles:
                            await member.remove_roles(elite_role, reason="Mass Sync - Sub Roster")
                            updated_count += 1
                            await asyncio.sleep(0.05)
                        if sub_role not in member.roles:
                            await member.add_roles(sub_role, reason="Mass Sync - Sub Roster")
                            updated_count += 1
                            await asyncio.sleep(0.05)
                        database.update_member_division(member.id, "Sub")
                except Exception as err:
                    logger.warning(f"Error syncing division role for member {member.name}: {err}")

            if idx % 5 == 0 or idx == total_members:
                pct = int((idx / total_members) * 100)
                prog_embed.description = f"Syncing member **`[{idx}/{total_members}]`** ({pct}%)... Please wait!"
                try:
                    await msg.edit(embed=prog_embed)
                except Exception:
                    pass
            await asyncio.sleep(0.02)

        conf_str = f"\n⚠️ **Duplicate Role Conflicts Resolved**: `{resolved_conflicts}` members fixed!" if resolved_conflicts else ""

        embed = discord.Embed(
            title="🔄 MASS DIVISION ROLE SYNC COMPLETE",
            description=f"**Verified Division Rosters from Master Lineups**:\n"
                        f"🛡️ **Elite Field ROW**: `{elite_count}` Members Verified\n"
                        f"⚔️ **Sub Field ROW**: `{sub_count}` Members Verified\n\n"
                        f"🔒 *Class Roles were left completely untouched.*\n\n"
                        f"✅ **Total Division Role Updates**: `{updated_count}` Roles Synchronized{conf_str}",
            color=discord.Color.green()
        )
        await msg.edit(embed=embed)



async def setup(bot: commands.Bot):
    await bot.add_cog(AttendanceCog(bot))




