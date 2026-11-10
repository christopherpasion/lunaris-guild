import logging
import re
import asyncio
import time
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Any, Optional, Tuple, Union

import discord
from discord.ext import commands
from discord import app_commands

import config
import database
from services.discord_utils import is_officer, revalidate_guild_member, UserEphemeralManager, format_attendance_event_summary, dispatch_attendance_notice, ResilientView, ResilientModal
from services.gl_absent_sync import record_loa_to_attendance_sheet, SPREADSHEET_ID
from services.supabase_service import sync_member_loa_to_supabase

logger = logging.getLogger("LOADesk")

UTC7 = timezone(timedelta(hours=7))

LOA_CHANNEL_ID = getattr(config, "LOA_CHANNEL_ID", 1529718494508220507)

# Guild Event Schedule (UTC+7)
# Day index: Monday=0, Tuesday=1, Wednesday=2, Thursday=3, Friday=4, Saturday=5, Sunday=6
EVENT_SCHEDULE = {
    1: [
        {"key": "GUILD_LEAGUE_MATCH_1", "label": "GL Match 1", "time_str": "21:00", "hour": 21, "minute": 0, "duration": 35},
        {"key": "GUILD_LEAGUE_MATCH_2", "label": "GL Match 2", "time_str": "21:40", "hour": 21, "minute": 40, "duration": 45},
    ],
    3: [
        {"key": "GUILD_LEAGUE", "label": "Guild League", "time_str": "22:00", "hour": 22, "minute": 0, "duration": 45},
    ],
    6: [
        {"key": "SIEGE", "label": "Siege / WOE", "time_str": "21:00", "hour": 21, "minute": 0, "duration": 60},
    ]
}

def get_current_utc7_time() -> datetime:
    return datetime.now(UTC7)


def get_event_timing(date_str: str, event_key: str) -> Optional[Tuple[datetime, datetime]]:
    """
    Returns (start_datetime_utc7, end_datetime_utc7) for a given date_str ('YYYY-MM-DD') and canonical event_key (B09-F04).
    Uses UTC+7 timezone.
    """
    try:
        dt = datetime.strptime(date_str.strip(), "%Y-%m-%d").replace(tzinfo=UTC7)
        w = dt.weekday()
        if w in EVENT_SCHEDULE:
            ev_upper = event_key.strip().upper()
            for ev in EVENT_SCHEDULE[w]:
                if ev["key"].upper() == ev_upper:
                    ev_start = dt.replace(hour=ev["hour"], minute=ev["minute"], second=0, microsecond=0)
                    ev_end = ev_start + timedelta(minutes=ev.get("duration", 45))
                    return ev_start, ev_end
    except Exception:
        pass
    return None


def parse_loa_status(text: str) -> Tuple[str, str]:
    """
    Parses a member's availability text input into a canonical status and display string (B09-F01).
    Follows strict precedence:
      1. Negation-aware absent phrases ('cannot attend', 'not going', 'unavailable', 'hindi makakapunta') -> EXCUSED
      2. Lateness phrases ('arriving late', 'late', 'habol', 'delay', etc.) -> LATE
      3. Tentative / undecided phrases ('50/50', '50-50', '50', 'undecided', 'tentative', 'maybe', etc.) -> UNDECIDED
      4. Incomplete phrases ('incomplete', 'half', 'early out', etc.) -> INCOMPLETE
      5. Affirmative phrases ('present', 'attend', 'available', 'can go', 'makakapunta', exact 'g') -> CANCEL
      6. Default fallback -> EXCUSED (Absent)
    """
    raw = (text or "").strip().lower()

    # 1. Negated phrases indicating inability to attend / absence
    negation_patterns = [
        r"\b(?:not|cannot|can't|cant|won't|wont|di|hindi|never)\s+(?:going|attend|attending|available|present|punta|makakapunta|g)\b",
        r"\bunavailable\b",
        r"\bnot\s+going\b",
        r"\bhindi\s+makakapunta\b",
        r"\bdi\s+makakapunta\b",
        r"\bhindi\s+makakaattend\b",
        r"\bdi\s+makakaattend\b",
        r"\babsent\b",
        r"\bexcused\b",
        r"\bleave\b",
    ]
    is_negated_absence = any(re.search(pat, raw) for pat in negation_patterns)

    # 2. Lateness phrases (evaluates before positive phrases so 'arriving late' maps to LATE)
    late_patterns = [
        r"\blate\b",
        r"\bhabol\b",
        r"\bdelay\b",
        r"\bdelayed\b",
        r"\bsunod\b",
        r"\btardy\b",
        r"\barriving\s+late\b",
        r"\bcatch\s*up\b"
    ]
    if any(re.search(pat, raw) for pat in late_patterns):
        return "LATE", "⏰ Late / Catching Up"

    # 3. Undecided (50/50)
    undecided_patterns = [
        r"50[/-]?50",
        r"\b50\b",
        r"\bundecided\b",
        r"\btentative\b",
        r"\bmaybe\b",
        r"\bnot\s+sure\b",
        r"\bdepende\b",
        r"\bbaka\b"
    ]
    if any(re.search(pat, raw) for pat in undecided_patterns):
        return "UNDECIDED", "🤔 50/50 Undecided"

    # 4. Incomplete
    incomp_patterns = [
        r"\bincomp\w*\b",
        r"\bperf\b",
        r"\bhalf\b",
        r"\bearly\s+out\b",
        r"\balis\s+agad\b"
    ]
    if any(re.search(pat, raw) for pat in incomp_patterns):
        return "INCOMPLETE", "⏳ Incomplete / Early Out"

    # 5. If it was a negated absence (and not late/undecided/incomplete), map to EXCUSED
    if is_negated_absence:
        return "EXCUSED", "⚠️ Excused (Absent)"

    # 6. Affirmative CANCEL / Present
    # Exact 'g', 'g!', 'g.' (no broad substring matching of letter 'g')
    if raw in ("g", "g!", "g."):
        return "CANCEL", "✅ Present / Available (Leave Cancelled)"

    present_patterns = [
        r"\bpresent\b",
        r"\bcancel\b",
        r"\battend\b",
        r"\battending\b",
        r"\bactive\b",
        r"\bcan\s+go\b",
        r"\bavailable\b",
        r"\brestore\b",
        r"\bmakakapunta\b",
        r"\bpunta\b",
    ]
    if any(re.search(pat, raw) for pat in present_patterns):
        return "CANCEL", "✅ Present / Available (Leave Cancelled)"

    # Default fallback: EXCUSED
    return "EXCUSED", "⚠️ Excused (Absent)" 

def get_upcoming_event_blocks(now_dt: Optional[datetime] = None, max_days: int = 3) -> List[Dict[str, Any]]:
    """
    Returns the ordered list of upcoming event days and specific events starting from now.
    Omits events whose start time has already passed today.
    """
    now = now_dt or get_current_utc7_time()
    blocks = []
    
    # Check up to 14 calendar days ahead to find the next `max_days` event days
    for day_offset in range(14):
        target_dt = now + timedelta(days=day_offset)
        w = target_dt.weekday()
        if w not in EVENT_SCHEDULE:
            continue
            
        date_str = target_dt.strftime("%Y-%m-%d")
        day_name = target_dt.strftime("%a")
        full_day_name = target_dt.strftime("%A")
        
        events_for_day = []
        for ev in EVENT_SCHEDULE[w]:
            ev_time = target_dt.replace(hour=ev["hour"], minute=ev["minute"], second=0, microsecond=0)
            is_past = (day_offset == 0 and now >= ev_time)
            
            events_for_day.append({
                "date_str": date_str,
                "day_name": day_name,
                "full_day_name": full_day_name,
                "key": ev["key"],
                "label": ev["label"],
                "time_str": ev["time_str"],
                "is_past": is_past
            })
            
        # If all events on day 0 have already passed, skip this day
        active_events = [e for e in events_for_day if not e["is_past"]]
        if day_offset == 0 and not active_events:
            continue
            
        blocks.append({
            "date_str": date_str,
            "day_name": day_name,
            "full_day_name": full_day_name,
            "events": active_events if day_offset == 0 else events_for_day
        })
        
        if len(blocks) >= max_days:
            break
            
    return blocks


def get_habol_target_events(now_dt: Optional[datetime] = None) -> Dict[str, Any]:
    """
    Evaluates current time against today's scheduled guild events.
    Determines whether the user is checking in mid-event (Late) or pre-event (Present).
    """
    now = now_dt or get_current_utc7_time()
    w = now.weekday()
    
    if w not in EVENT_SCHEDULE:
        return {
            "status": "NO_EVENTS_TODAY",
            "message": "ℹ️ No active scheduled guild events are currently running or upcoming today."
        }
        
    today_str = now.strftime("%Y-%m-%d")
    events_today = EVENT_SCHEDULE[w]
    
    ongoing = []
    upcoming = []
    finished = []
    
    for ev in events_today:
        ev_start = now.replace(hour=ev["hour"], minute=ev["minute"], second=0, microsecond=0)
        duration = ev.get("duration", 45)
        ev_end = ev_start + timedelta(minutes=duration)
        
        ev_info = {
            "key": ev["key"],
            "label": ev["label"],
            "time_str": ev["time_str"],
            "start": ev_start,
            "end": ev_end,
            "date_str": today_str
        }
        
        if now >= ev_end:
            finished.append(ev_info)
        elif ev_start <= now < ev_end:
            ongoing.append(ev_info)
        else:
            upcoming.append(ev_info)
            
    if not ongoing and not upcoming:
        return {
            "status": "ALL_CONCLUDED",
            "message": "ℹ️ All scheduled guild events for today have already concluded. If you need to report an absence for a future event, please use **File Leave**."
        }
        
    if ongoing:
        target_ev = ongoing[0]
        return {
            "status": "MID_EVENT",
            "is_mid_event": True,
            "target_date": today_str,
            "target_event": target_ev,
            "subsequent_events": upcoming
        }
    else:
        target_ev = upcoming[0]
        subsequent = upcoming[1:] if len(upcoming) > 1 else []
        return {
            "status": "PRE_EVENT",
            "is_mid_event": False,
            "target_date": today_str,
            "target_event": target_ev,
            "subsequent_events": subsequent
        }


def get_member_ign_from_user(user: discord.User, guild: Optional[discord.Guild] = None) -> str:
    """Resolves member IGN from database or server display name."""
    try:
        ign_map = database.get_member_ign_map()
        user_info = ign_map.get(str(user.id))
        if user_info and user_info.get("ign"):
            return user_info["ign"].strip()
    except Exception:
        pass
        
    display = getattr(user, "display_name", user.name)
    if "]" in display:
        display = display.split("]")[-1].strip()
    return display


# --- Modals and Views ---

class LOASubmissionModal(ResilientModal, title="📋 Leave of Absence / Availability"):
    def __init__(self, selected_events: List[str], target_ign: str, author: discord.User, is_proxy: bool = False):
        super().__init__()
        self.selected_events = selected_events  # list of "YYYY-MM-DD:EVENT_KEY"
        self.target_ign = target_ign
        self.author = author
        self.is_proxy = is_proxy
        
        self.status_input = discord.ui.TextInput(
            label="Availability Status",
            placeholder="Type: Absent, 50/50, Late, or Present (Cancel)",
            required=True,
            max_length=35
        )
        self.add_item(self.status_input)
        
        self.reason_input = discord.ui.TextInput(
            label="Reason / Notes",
            placeholder="e.g. Overtime at work, May pupuntahan, Arriving 20m late",
            style=discord.TextStyle.paragraph,
            required=False,
            max_length=200
        )
        self.add_item(self.reason_input)

    async def on_submit(self, interaction: discord.Interaction):
        # 1. Callback-time schedule revalidation (B09-F04)
        now = get_current_utc7_time()
        valid_selected_events = []
        skipped_past_events = []

        for item in self.selected_events:
            if ":" not in item:
                continue
            d_str, ev_key = item.split(":", 1)
            timing = get_event_timing(d_str, ev_key)
            if timing:
                ev_start, ev_end = timing
                if now >= ev_start:
                    skipped_past_events.append(f"{ev_key} ({d_str})")
                    continue
            valid_selected_events.append(item)

        if not valid_selected_events:
            await interaction.response.edit_message(
                content="⚠️ **Submission Expired**: All selected events have already started or concluded. "
                        "For ongoing matches, please use the **⚡ I'm Online / Here Now! (Habol)** button.",
                embed=None,
                view=None
            )
            return

        # Immediate Thinking State: closes modal, removes buttons, and displays loading
        await interaction.response.edit_message(
            content="⏳ **Saving your availability... Please wait.**",
            embed=None,
            view=None
        )

        # 2. Robust availability parsing (B09-F01)
        status, status_display = parse_loa_status(self.status_input.value)
        reason = self.reason_input.value.strip() or ("Leave cancelled by member" if status == "CANCEL" else "Filed via LOA Desk")

        # Build date to events dict from valid upcoming events
        date_events_map: Dict[str, List[str]] = {}
        for item in valid_selected_events:
            d_str, ev_key = item.split(":", 1)
            date_events_map.setdefault(d_str, []).append(ev_key)

        # 3. Atomic event-specific SQLite persistence (B09-F02)
        for d_str, ev_list in date_events_map.items():
            for ev_key in ev_list:
                database.replace_event_loa(
                    user_id=str(self.author.id),
                    ign=self.target_ign,
                    target_date_utc7=d_str,
                    event_key=ev_key,
                    status=status,
                    raw_text=f"Status: {status} | Events: {[ev_key]} | Reason: {reason}",
                    notes=reason
                )

        # 4. Legacy Google Sheets synchronization with explicit divergence handling (B09-F03)
        loop = asyncio.get_event_loop()
        sheet_warning = ""
        try:
            res = await loop.run_in_executor(
                None,
                record_loa_to_attendance_sheet,
                self.target_ign,
                date_events_map,
                status,
                [],
                reason
            )
            if not res.get("success"):
                sheet_warning = f"\n⚠️ *Note: Roster sheet sync encountered an issue ({res.get('reason')}). Your status is saved in the guild database.*"
        except Exception as exc:
            logger.warning(f"Sheets sync error in LOASubmissionModal for {self.target_ign}: {exc}")
            sheet_warning = "\n⚠️ *Note: Roster sheet sync encountered an error. Your status is saved in the guild database.*"

        # 4b. Synchronize to Supabase PostgreSQL (`public.attendance_loas` & `public.attendance`)
        try:
            res = await loop.run_in_executor(
                None,
                sync_member_loa_to_supabase,
                None if self.is_proxy else str(self.author.id),
                self.target_ign,
                date_events_map,
                status,
                reason,
                True
            )
            if isinstance(res, dict) and not res.get("success", False):
                raise RuntimeError(res.get("error", "Supabase LOA sync failed"))
        except Exception as sup_exc:
            logger.warning(f"Supabase LOA sync error in LOASubmissionModal for {self.target_ign}: {sup_exc}")
            try:
                from db.outbox import enqueue_outbox_event
                enqueue_outbox_event(
                    event_type="LOA_SYNC",
                    payload={
                        "discord_id": None if self.is_proxy else str(self.author.id),
                        "ign": self.target_ign,
                        "date_events_map": date_events_map,
                        "status": status,
                        "reason": reason,
                    }
                )
                logger.info(f"📬 Enqueued LOA sync for {self.target_ign} to outbox for background retry.")
            except Exception as outbox_err:
                logger.error(f"Failed enqueuing LOA outbox event for {self.target_ign}: {outbox_err}")

        # Dispatch minimal notice to #⚠️-notice
        try:
            event_summary = format_attendance_event_summary(date_events_map=date_events_map, status=status)
            asyncio.create_task(
                dispatch_attendance_notice(
                    interaction.client,
                    self.target_ign,
                    status,
                    event_summary
                )
            )
        except Exception as notice_err:
            logger.warning(f"Error triggering attendance notice for {self.target_ign}: {notice_err}")

        # Construct receipt
        events_desc = []
        for d_str, ev_list in date_events_map.items():
            clean_events = ", ".join([e.replace("GUILD_LEAGUE_", "").replace("_", " ").title() for e in ev_list])
            events_desc.append(f"• **`{d_str}`**: {clean_events}")
        events_text = "\n".join(events_desc)

        proxy_note = f"\n*(Filed by Officer {self.author.mention})*" if self.is_proxy else ""
        skipped_note = f"\n⚠️ *Skipped already-started events: {', '.join(skipped_past_events)}*" if skipped_past_events else ""

        if status == "CANCEL":
            embed = discord.Embed(
                title="↩️ Attendance Restored (Leave Cancelled)",
                description=(
                    f"👤 **Member**: `{self.target_ign}`\n"
                    f"🏷️ **Status**: `Present`\n\n"
                    f"⚔️ **Restored Events**:\n{events_text}\n\n"
                    "✅ Your leave has been cancelled. You are marked **Present** on the roster."
                    f"{skipped_note}"
                    f"{sheet_warning}"
                ),
                color=discord.Color.green()
            )
            confirm_msg = "✅ **Attendance restored to Present!**"
        else:
            embed = discord.Embed(
                title="📋 Leave of Absence Recorded",
                description=(
                    f"👤 **Member**: `{self.target_ign}`\n"
                    f"🏷️ **Status**: `{status_display}`\n"
                    f"📝 **Reason**: *\"{reason}\"*\n\n"
                    f"⚔️ **Affected Events**:\n{events_text}"
                    f"{proxy_note}"
                    f"{skipped_note}"
                    f"{sheet_warning}"
                ),
                color=discord.Color.gold() if status == "UNDECIDED" else (discord.Color.orange() if status == "LATE" else discord.Color.blue())
            )
            confirm_msg = "✅ **Leave successfully recorded!**"

        # Ephemeral in-place update from loading state to receipt
        try:
            await interaction.edit_original_response(
                content=confirm_msg,
                embed=embed,
                view=None
            )
        except Exception:
            await interaction.followup.send(
                content=confirm_msg,
                embed=embed,
                ephemeral=True
            )


class EventMultiSelect(discord.ui.Select):
    def __init__(self, blocks: List[Dict[str, Any]], target_ign: str, author: discord.User, is_proxy: bool = False):
        self.target_ign = target_ign
        self.author = author
        self.is_proxy = is_proxy
        
        options = []
        for b in blocks:
            d_str = b["date_str"]
            d_name = b["day_name"]
            
            # Add specific events
            for ev in b["events"]:
                icon = "⚔️" if "GUILD_LEAGUE" in ev["key"] else ("🪞" if "MIRROR" in ev["key"] else ("🌲" if "HAZY" in ev["key"] else "⚡"))
                label = f"{d_name} {d_str[5:]} • {ev['label']}"[:100]
                val = f"{d_str}:{ev['key']}"
                desc = f"Miss or 50/50 for {ev['label']} only"[:100]
                options.append(discord.SelectOption(label=label, value=val, description=desc, emoji=icon))
                
            # Add "All events for this day" option if multiple events
            if len(b["events"]) > 1:
                options.append(discord.SelectOption(
                    label=f"📅 {d_name} {d_str[5:]} • ALL {d_name.upper()} EVENTS"[:100],
                    value=f"{d_str}:ALL",
                    description=f"Miss all scheduled events on {d_name} {d_str}",
                    emoji="📅"
                ))
                
        options = options[:25]
        
        super().__init__(
            placeholder="Select one or more event(s) to miss...",
            min_values=1,
            max_values=min(len(options), 10),
            options=options,
            row=0
        )

    async def callback(self, interaction: discord.Interaction):
        # Store selections in the parent view without popping modal yet
        if self.view:
            self.view.selected_events = self.values
        await interaction.response.defer()


class EventMultiSelectView(ResilientView):
    def __init__(self, target_ign: str, author: discord.User, is_proxy: bool = False):
        super().__init__(timeout=180)
        self.target_ign = target_ign
        self.author = author
        self.is_proxy = is_proxy
        self.selected_events = []
        
        blocks = get_upcoming_event_blocks(max_days=3)
        self.select_menu = EventMultiSelect(blocks=blocks, target_ign=target_ign, author=author, is_proxy=is_proxy)
        self.add_item(self.select_menu)

    @discord.ui.button(label="➡️ Continue", style=discord.ButtonStyle.primary, row=1)
    async def continue_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        selected = self.selected_events or self.select_menu.values
        if not selected:
            await interaction.response.send_message("⚠️ Please select at least one event from the dropdown above before clicking Continue.", ephemeral=True)
            return

        now = get_current_utc7_time()
        active_selected = []
        for item in selected:
            if ":" in item:
                d_str, ev_key = item.split(":", 1)
                timing = get_event_timing(d_str, ev_key)
                if timing and now >= timing[0]:
                    continue
            active_selected.append(item)

        if not active_selected:
            await interaction.response.send_message(
                "⚠️ All selected event(s) have already started or concluded. Please refresh and select upcoming events, or use **⚡ I'm Online / Here Now! (Habol)** for ongoing matches.",
                ephemeral=True
            )
            return

        modal = LOASubmissionModal(
            selected_events=active_selected,
            target_ign=self.target_ign,
            author=self.author,
            is_proxy=self.is_proxy
        )
        await interaction.response.send_modal(modal)

    @discord.ui.button(label="↩️ Cancel / Back", style=discord.ButtonStyle.secondary, row=1)
    async def cancel_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            content="❌ Leave filing cancelled.",
            embed=None,
            view=None
        )


class HabolConfirmView(ResilientView):
    def __init__(
        self,
        ign: str,
        author: discord.User,
        next_event_key: str,
        next_event_label: str,
        target_date: str,
        is_mid_event: bool = False,
        subsequent_events: Optional[List[Dict[str, Any]]] = None
    ):
        super().__init__(timeout=120)
        self.ign = ign
        self.author = author
        self.next_event_key = next_event_key
        self.next_event_label = next_event_label
        self.target_date = target_date
        self.is_mid_event = is_mid_event
        self.subsequent_events = subsequent_events or []

        if self.is_mid_event:
            self.confirm_habol.label = "⏰ Confirm Arrival (Mark Late)"
            self.confirm_habol.style = discord.ButtonStyle.secondary
        else:
            self.confirm_habol.label = "✅ Confirm I'm Online (Mark Present)"
            self.confirm_habol.style = discord.ButtonStyle.success

    @discord.ui.button(label="✅ Confirm I'm Online (Mark Present)", style=discord.ButtonStyle.success)
    async def confirm_habol(self, interaction: discord.Interaction, button: discord.ui.Button):
        # 1. Callback-time schedule revalidation against match kickoff (B09-F04)
        habol_info = get_habol_target_events(now_dt=get_current_utc7_time())
        if habol_info["status"] in ("NO_EVENTS_TODAY", "ALL_CONCLUDED"):
            try:
                if not interaction.response.is_done():
                    await interaction.response.edit_message(
                        content=habol_info["message"],
                        embed=None,
                        view=None
                    )
                else:
                    await interaction.edit_original_response(
                        content=habol_info["message"],
                        embed=None,
                        view=None
                    )
            except Exception:
                await interaction.followup.send(content=habol_info["message"], ephemeral=True)
            return

        effective_is_mid = (habol_info["status"] == "MID_EVENT")
        target_ev = habol_info["target_event"]
        effective_event_key = target_ev["key"]
        effective_event_label = target_ev["label"]
        effective_target_date = habol_info["target_date"]
        effective_subsequent = habol_info.get("subsequent_events", [])

        loading_text = (
            "⏳ **Recording you as Late for the ongoing match... Please wait.**"
            if effective_is_mid
            else "⏳ **Marking you Present for the match... Please wait.**"
        )
        await interaction.response.edit_message(
            content=loading_text,
            embed=None,
            view=None
        )

        loop = asyncio.get_event_loop()
        primary_status = "LATE" if effective_is_mid else "CANCEL"
        primary_note = "Late Arrival / Habol (Mid-Event)" if effective_is_mid else "Late Arrival / Habol"
        msg_key = f"habol_{self.author.id}_{self.ign}_{effective_target_date}_{effective_event_key}"

        # 2. Local SQLite state transition (B09-F03, Mandatory Corrections 1 & 4)
        database.replace_event_loa(
            user_id=str(self.author.id),
            ign=self.ign,
            target_date_utc7=effective_target_date,
            event_key=effective_event_key,
            status=primary_status,
            raw_text=f"Status: {primary_status} | Events: {[effective_event_key]} | Reason: {primary_note}",
            notes=primary_note,
            message_id=msg_key
        )

        if effective_subsequent:
            for sub_ev in effective_subsequent:
                sub_k = sub_ev["key"]
                database.replace_event_loa(
                    user_id=str(self.author.id),
                    ign=self.ign,
                    target_date_utc7=effective_target_date,
                    event_key=sub_k,
                    status="CANCEL",
                    raw_text="Late Arrival / Habol (Subsequent match restored to Present)",
                    notes="Late Arrival / Habol"
                )

        # 3. Legacy Google Sheets synchronization with explicit divergence handling
        sheet_divergence = None
        try:
            res = await loop.run_in_executor(
                None,
                record_loa_to_attendance_sheet,
                self.ign,
                {effective_target_date: [effective_event_key]},
                primary_status,
                [],
                primary_note
            )
            if not res.get("success"):
                sheet_divergence = res.get("reason")

            if effective_subsequent:
                sub_keys = [e["key"] for e in effective_subsequent]
                await loop.run_in_executor(
                    None,
                    record_loa_to_attendance_sheet,
                    self.ign,
                    {effective_target_date: sub_keys},
                    "CANCEL",
                    [],
                    "Late Arrival / Habol"
                )
        except Exception as exc:
            sheet_divergence = str(exc)
            logger.warning(f"Sheets sync error in Habol for {self.ign}: {exc}")

        # 3b. Synchronize Habol status to Supabase PostgreSQL (`public.attendance_loas` & `public.attendance`)
        try:
            res = await loop.run_in_executor(
                None,
                sync_member_loa_to_supabase,
                str(self.author.id),
                self.ign,
                {effective_target_date: [effective_event_key]},
                primary_status,
                primary_note,
                True
            )
            if isinstance(res, dict) and not res.get("success", False):
                raise RuntimeError(res.get("error", "Supabase Habol primary LOA sync failed"))
            if effective_subsequent:
                sub_keys = [e["key"] for e in effective_subsequent]
                res_sub = await loop.run_in_executor(
                    None,
                    sync_member_loa_to_supabase,
                    str(self.author.id),
                    self.ign,
                    {effective_target_date: sub_keys},
                    "CANCEL",
                    "Late Arrival / Habol",
                    True
                )
                if isinstance(res_sub, dict) and not res_sub.get("success", False):
                    raise RuntimeError(res_sub.get("error", "Supabase Habol subsequent LOA sync failed"))
        except Exception as sup_exc:
            logger.warning(f"Supabase LOA sync error in Habol for {self.ign}: {sup_exc}")
            try:
                from db.outbox import enqueue_outbox_event
                enqueue_outbox_event(
                    event_type="LOA_SYNC",
                    payload={
                        "discord_id": str(self.author.id),
                        "ign": self.ign,
                        "date_events_map": {effective_target_date: [effective_event_key]},
                        "status": primary_status,
                        "reason": primary_note,
                    }
                )
                if effective_subsequent:
                    sub_keys = [e["key"] for e in effective_subsequent]
                    enqueue_outbox_event(
                        event_type="LOA_SYNC",
                        payload={
                            "discord_id": str(self.author.id),
                            "ign": self.ign,
                            "date_events_map": {effective_target_date: sub_keys},
                            "status": "CANCEL",
                            "reason": "Late Arrival / Habol",
                        }
                    )
                logger.info(f"📬 Enqueued Habol LOA sync for {self.ign} to outbox for background retry.")
            except Exception as outbox_err:
                logger.error(f"Failed enqueuing Habol outbox event for {self.ign}: {outbox_err}")

        # 4. Construct receipt embed
        sheet_note = f"\n⚠️ *Note: Roster sheet sync encountered an issue ({sheet_divergence}). Your arrival is recorded in the guild database.*" if sheet_divergence else ""

        if effective_is_mid:
            desc = (
                f"👤 **Member**: `{self.ign}` ({self.author.mention})\n"
                f"⚔️ **Ongoing Match**: `{effective_event_label}`\n"
                f"📅 **Date**: `{effective_target_date}`\n\n"
                "⏰ Recorded as **Late** for this match on the Attendance roster!\n"
                "✅ Cleared from the Absent list on the GL lineup.\n"
            )
            if effective_subsequent:
                sub_labels = [f"`{e['label']}`" for e in effective_subsequent]
                desc += f"✅ Restored to **Present** for upcoming match(es): {', '.join(sub_labels)}.\n"
            desc += "\n*(Past matches already finished were kept unchanged for audit integrity)*"
            desc += sheet_note

            embed = discord.Embed(
                title="⏰ Late Arrival Confirmed!",
                description=desc,
                color=discord.Color.orange()
            )
        else:
            desc = (
                f"👤 **Member**: `{self.ign}` ({self.author.mention})\n"
                f"⚔️ **Upcoming Match**: `{effective_event_label}`\n"
                f"📅 **Date**: `{effective_target_date}`\n\n"
                "✅ Restored to **Present** for this upcoming match on the roster!\n"
            )
            if effective_subsequent:
                sub_labels = [f"`{e['label']}`" for e in effective_subsequent]
                desc += f"✅ Also confirmed **Present** for: {', '.join(sub_labels)}.\n"
            desc += "\n*(Past matches already finished were kept unchanged for audit integrity)*"
            desc += sheet_note

            embed = discord.Embed(
                title="⚡ Arrival Confirmed!",
                description=desc,
                color=discord.Color.green()
            )

        # Dispatch notice to #⚠️-notice
        try:
            event_summary = format_attendance_event_summary(
                date_events_map={effective_target_date: [effective_event_key]},
                status=primary_status
            )
            asyncio.create_task(
                dispatch_attendance_notice(
                    interaction.client,
                    self.ign,
                    primary_status,
                    event_summary
                )
            )
        except Exception as notice_err:
            logger.warning(f"Error triggering Habol attendance notice for {self.ign}: {notice_err}")

        try:
            await interaction.edit_original_response(
                content="⏰ **Late Arrival Recorded!**" if effective_is_mid else "⚡ **Arrival Check-in Recorded!**",
                embed=embed,
                view=None
            )
        except Exception:
            await interaction.followup.send(embed=embed, ephemeral=True)


def build_loa_desk_embed() -> discord.Embed:
    """Builds the official LUNARIS Guild Leave of Absence (LOA) Desk embed."""
    embed = discord.Embed(
        title="📋 LUNARIS Guild Leave of Absence (LOA) Desk",
        description=(
            "Welcome to the **LUNARIS Attendance & Availability Portal**.\n\n"
            "Need to report an absence, tentative **50/50 availability**, or arriving late? "
            "Use the interactive buttons below to update your availability for **Siege and Guild League**.\n\n"
            "**Quick Actions**:\n"
            "• **`📝 File Leave / Report Availability`**: Select upcoming war events (Tue, Thu, Sun) and report your status (or cancel an existing leave by typing Present).\n"
            "• **`⚡ I'm Online / Here Now! (Habol)`**: Arrived mid-event? Tap to check in as **Late** for ongoing matches, and **Present** for upcoming matches today.\n\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "💡 *Your confirmation will show which records were updated and whether any need retrying.*"
        ),
        color=discord.Color.gold()
    )
    embed.set_footer(text="LUNARIS Guild Management • Attendance & LOA Portal")
    return embed


def build_human_resources_desk_embed() -> discord.Embed:
    """Builds the official LUNARIS Guild Member Self-Service Desk embed."""
    embed = discord.Embed(
        title="🏢 LUNARIS GUILD MEMBER DESK 🛡️",
        description=(
            "Welcome to the **LUNARIS Member Self-Service & Availability Center**.\n"
            "Use the quick-action buttons below to manage your guild records and match attendance.\n\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "👤 **Character & Profile Records**\n"
            "• **`✏️ Update Character Name`**: Rename your in-game name. Synchronizes across Discord nickname, database, and roster records.\n"
            "• **`⚔️ Change Class / Job`**: Switch your active Ragnarok Job class. Synchronizes class roles, database, and War Lineup.\n\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "📅 **Event Attendance & Leave of Absence (LOA)**\n"
            "• **`📅 File Absence / Leave`**: Report upcoming absence or 50/50 availability for **Siege and Guild League only**.\n"
            "• **`⚡ I'm Online Now / Habol`**: Quick check-in if you arrived in time or mid-event to clear your absence and mark yourself present.\n\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "💡 *Your confirmation will show which records were updated and whether any need retrying.*"
        ),
        color=0x2563EB
    )
    embed.set_footer(text="LUNARIS Guild Management • Member Portal")
    return embed


class HumanResourcesDeskView(ResilientView):
    """
    Persistent 4-Button Unified Human Resources & LOA Desk View with High-Concurrency Surge Protection.
    Combines Character Profile updates (Name & Class) and Attendance Availability (LOA & Habol).
    """
    def __init__(self):
        super().__init__(timeout=None)
        self._user_click_cooldowns: Dict[int, float] = {}

    def _check_cooldown(self, user_id: int, window: float = 2.5) -> bool:
        """Sliding window anti-spam debounce to prevent double-clicks and gateway flood."""
        now = time.time()
        last = self._user_click_cooldowns.get(user_id, 0.0)
        if now - last < window:
            return False
        self._user_click_cooldowns[user_id] = now
        return True

    @discord.ui.button(
        label="Update Character Name",
        emoji="✏️",
        style=discord.ButtonStyle.primary,
        custom_id="ahc:self_service_rename",
        row=0
    )
    async def change_ign_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._check_cooldown(interaction.user.id):
            await interaction.response.send_message(
                "⏳ **Please wait a moment!** Your request is already being processed.",
                ephemeral=True
            )
            return

        check = await revalidate_guild_member(
            interaction.client,
            interaction.user.id,
            guild=interaction.guild,
            prefer_live_fetch=False,
        )
        if not check.ok:
            await interaction.response.send_message(check.message, ephemeral=True)
            return

        from cogs.profile import resolve_member_current_ign, MemberRenameModal
        current_ign = resolve_member_current_ign(interaction.user.id)
        if not current_ign:
            await interaction.response.send_message(
                "⚠️ **No Registered Character Found**: You don't have an active character profile registered yet.\n"
                "Please submit an onboarding ticket or upload your stats in `#stat-check` first!",
                ephemeral=True
            )
            return

        modal = MemberRenameModal(current_ign=current_ign)
        await interaction.response.send_modal(modal)

    @discord.ui.button(
        label="Change Class / Job",
        emoji="⚔️",
        style=discord.ButtonStyle.secondary,
        custom_id="ahc:self_service_job",
        row=0
    )
    async def change_job_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._check_cooldown(interaction.user.id):
            await interaction.response.send_message(
                "⏳ **Please wait a moment!** Your request is already being processed.",
                ephemeral=True
            )
            return

        check = await revalidate_guild_member(
            interaction.client,
            interaction.user.id,
            guild=interaction.guild,
            prefer_live_fetch=False,
        )
        if not check.ok:
            await interaction.response.send_message(check.message, ephemeral=True)
            return

        from cogs.profile import resolve_member_current_ign, resolve_member_current_class, MemberJobChangeView
        current_ign = resolve_member_current_ign(interaction.user.id)
        if not current_ign:
            await interaction.response.send_message(
                "⚠️ **No Registered Character Found**: You don't have an active character profile registered yet.\n"
                "Please submit an onboarding ticket or upload your stats in `#stat-check` first!",
                ephemeral=True
            )
            return

        current_class = resolve_member_current_class(interaction.user.id) or "Unassigned"

        active_req = database.get_active_job_request(interaction.user.id)
        if active_req:
            thread_mention = f"<#{active_req['thread_id']}>" if active_req.get("thread_id") else "an existing open thread"
            await interaction.response.send_message(
                f"⚠️ **Pending Request Already Active**: You already have an open job change request being reviewed by officers in {thread_mention}.\n"
                "Please wait for officers to review or close that request before submitting a new one.",
                ephemeral=True
            )
            return

        view = MemberJobChangeView(current_class=current_class)
        embed = discord.Embed(
            title="⚔️ Character Job Class Change",
            description=(
                f"**Registered Character**: `{current_ign}`\n"
                f"**Current Job Class**: **`{current_class}`**\n\n"
                f"**📋 Instructions**:\n"
                f"1. Open the dropdown menu below and choose your target class.\n"
                f"2. A pop-up window will ask for your reason.\n\n"
                f"⚡ **Ultimate Skill Swap**:\n"
                f"_Swapping temporarily to use an ultimate skill? Just mention **`ult`** in your reason for instant auto-approval!_"
            ),
            color=discord.Color.from_rgb(59, 130, 246)
        )
        embed.set_footer(text="LUNARIS Character Self-Service Desk")

        await interaction.response.send_message(
            embed=embed,
            view=view,
            ephemeral=True
        )
        await UserEphemeralManager.register(interaction.user.id, interaction.channel_id, interaction, view)

    @discord.ui.button(
        label="File Absence / Leave",
        emoji="📅",
        style=discord.ButtonStyle.primary,
        custom_id="hr_desk:file_leave",
        row=1
    )
    async def file_leave_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._check_cooldown(interaction.user.id):
            await interaction.response.send_message(
                "⏳ **Please wait a moment!** Your request is already being processed.",
                ephemeral=True
            )
            return

        ign = get_member_ign_from_user(interaction.user, interaction.guild)
        view = EventMultiSelectView(target_ign=ign, author=interaction.user, is_proxy=False)
        await interaction.response.send_message(
            f"📅 **Leave Intake for `{ign}`**\n"
            "Select the upcoming event(s) you will miss, be 50/50, or restore to Present:",
            view=view,
            ephemeral=True
        )
        await UserEphemeralManager.register(interaction.user.id, interaction.channel_id, interaction, view)

    @discord.ui.button(
        label="I'm Online Now / Habol",
        emoji="⚡",
        style=discord.ButtonStyle.success,
        custom_id="hr_desk:habol",
        row=1
    )
    async def habol_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._check_cooldown(interaction.user.id):
            await interaction.response.send_message(
                "⏳ **Please wait a moment!** Your request is already being processed.",
                ephemeral=True
            )
            return

        ign = get_member_ign_from_user(interaction.user, interaction.guild)
        now = get_current_utc7_time()
        habol_info = get_habol_target_events(now_dt=now)

        if habol_info["status"] in ("NO_EVENTS_TODAY", "ALL_CONCLUDED"):
            await interaction.response.send_message(habol_info["message"], ephemeral=True)
            return

        t_date = habol_info["target_date"]
        target_ev = habol_info["target_event"]
        is_mid_event = habol_info["is_mid_event"]
        subsequent = habol_info.get("subsequent_events", [])

        view = HabolConfirmView(
            ign=ign,
            author=interaction.user,
            next_event_key=target_ev["key"],
            next_event_label=target_ev["label"],
            target_date=t_date,
            is_mid_event=is_mid_event,
            subsequent_events=subsequent
        )

        if is_mid_event:
            prompt_text = (
                f"⏰ **Mid-Event Arrival / Habol Check-in**\n"
                f"Hello **`{ign}`**! The event **{target_ev['label']}** is currently ongoing (started at {target_ev['time_str']} UTC+7).\n\n"
                f"Would you like to confirm that you are online now? You will be recorded as **Late** on the attendance roster and cleared from the Absent list on the lineup."
            )
        else:
            prompt_text = (
                f"⚡ **Arrival / Habol Check-in**\n"
                f"Hello **`{ign}`**! The next upcoming event is **{target_ev['label']}** ({target_ev['time_str']} UTC+7).\n\n"
                f"Would you like to confirm that you are online and mark yourself **Present** for this upcoming match?"
            )

        await interaction.response.send_message(
            prompt_text,
            view=view,
            ephemeral=True
        )
        await UserEphemeralManager.register(interaction.user.id, interaction.channel_id, interaction, view)


# --- Permanent Main LOA Desk View ---

class LOADeskView(ResilientView):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="📝 File Leave / Report Availability",
        style=discord.ButtonStyle.primary,
        custom_id="loa_desk:file_leave"
    )
    async def file_leave_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        ign = get_member_ign_from_user(interaction.user, interaction.guild)
        view = EventMultiSelectView(target_ign=ign, author=interaction.user, is_proxy=False)
        await interaction.response.send_message(
            f"📅 **Leave Intake for `{ign}`**\n"
            "Select the upcoming event(s) you will miss, be 50/50, or restore to Present:",
            view=view,
            ephemeral=True
        )

    @discord.ui.button(
        label="⚡ I'm Online / Here Now! (Habol)",
        style=discord.ButtonStyle.success,
        custom_id="loa_desk:habol"
    )
    async def habol_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        ign = get_member_ign_from_user(interaction.user, interaction.guild)
        now = get_current_utc7_time()
        habol_info = get_habol_target_events(now_dt=now)

        if habol_info["status"] in ("NO_EVENTS_TODAY", "ALL_CONCLUDED"):
            await interaction.response.send_message(habol_info["message"], ephemeral=True)
            return

        t_date = habol_info["target_date"]
        target_ev = habol_info["target_event"]
        is_mid_event = habol_info["is_mid_event"]
        subsequent = habol_info.get("subsequent_events", [])

        view = HabolConfirmView(
            ign=ign,
            author=interaction.user,
            next_event_key=target_ev["key"],
            next_event_label=target_ev["label"],
            target_date=t_date,
            is_mid_event=is_mid_event,
            subsequent_events=subsequent
        )

        if is_mid_event:
            prompt_text = (
                f"⏰ **Mid-Event Arrival / Habol Check-in**\n"
                f"Hello **`{ign}`**! The event **{target_ev['label']}** is currently ongoing (started at {target_ev['time_str']} UTC+7).\n\n"
                f"Would you like to confirm that you are online now? You will be recorded as **Late** on the attendance roster and cleared from the Absent list on the lineup."
            )
        else:
            prompt_text = (
                f"⚡ **Arrival / Habol Check-in**\n"
                f"Hello **`{ign}`**! The next upcoming event is **{target_ev['label']}** ({target_ev['time_str']} UTC+7).\n\n"
                f"Would you like to confirm that you are online and mark yourself **Present** for this upcoming match?"
            )

        await interaction.response.send_message(
            prompt_text,
            view=view,
            ephemeral=True
        )


# --- Cog Definition ---

class LOADeskCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._loa_locks: Dict[int, asyncio.Lock] = {}
        self._loa_tasks: Dict[int, asyncio.Task] = {}

    async def cog_load(self):
        self.bot.add_view(HumanResourcesDeskView())
        self.bot.add_view(LOADeskView())
        logger.info("Registered persistent HumanResourcesDeskView and LOADeskView.")
        asyncio.create_task(self._init_loa_desk_on_startup())

    async def _init_loa_desk_on_startup(self):
        """Checks and respawns the Human Resources Desk on bot startup if needed."""
        try:
            await self.bot.wait_until_ready()
            await asyncio.sleep(2.0)
            target_id = getattr(config, "HUMAN_RESOURCES_CHANNEL_ID", 0) or getattr(config, "LOA_CHANNEL_ID", 1556059862306259025)
            chan = self.bot.get_channel(target_id)
            if not chan:
                try:
                    chan = await self.bot.fetch_channel(target_id)
                except Exception:
                    pass
            if chan:
                logger.info(f"Checking Desk in #{getattr(chan, 'name', target_id)} ({target_id})...")
                await self.repost_loa_desk(chan)
        except Exception as e:
            logger.warning(f"Could not initialize desk on startup: {e}")

    def is_loa_channel(self, channel: Any) -> bool:
        """Returns True if the channel is the designated HR/LOA channel or matches its name."""
        if not channel:
            return False
        hr_id = getattr(config, "HUMAN_RESOURCES_CHANNEL_ID", 0)
        loa_id = getattr(config, "LOA_CHANNEL_ID", 1556059862306259025)
        target_ids = {hr_id, loa_id} - {0}
        if getattr(channel, "id", 0) in target_ids:
            return True
        cname = getattr(channel, "name", "").lower()
        return (
            "excuse-letter" in cname or "excuse_letter" in cname or
            "leave-of-absence" in cname or "leave_of_absence" in cname or "leave-of-absences" in cname or
            "human-resources" in cname or "human_resources" in cname
        )

    async def repost_loa_desk(self, channel: Union[discord.TextChannel, discord.Thread], panel_type: Optional[str] = None):
        """Deletes previous desk post in channel and reposts at the bottom."""
        if not channel:
            return

        cid = channel.id
        if cid not in self._loa_locks:
            self._loa_locks[cid] = asyncio.Lock()

        async with self._loa_locks[cid]:
            try:
                if panel_type == "hr_desk":
                    is_hr = True
                elif panel_type == "loa_desk":
                    is_hr = False
                else:
                    hr_id = getattr(config, "HUMAN_RESOURCES_CHANNEL_ID", 0)
                    is_hr = bool(hr_id and cid == hr_id)
                desk_embed = build_human_resources_desk_embed() if is_hr else build_loa_desk_embed()
                desk_view = HumanResourcesDeskView() if is_hr else LOADeskView()

                # 1. Fetch previous desk message ID from persistent database settings
                prev_msg_id_str = database.get_setting(f"sticky_loa_desk_msg_{cid}", "") or database.get_setting(f"sticky_self_service_msg_{cid}", "")
                if prev_msg_id_str and prev_msg_id_str.isdigit():
                    prev_id = int(prev_msg_id_str)
                    if getattr(channel, "last_message_id", None) == prev_id:
                        try:
                            old_msg = await channel.fetch_message(prev_id)
                            if old_msg:
                                await old_msg.edit(embed=desk_embed, view=desk_view)
                                logger.info(f"🔄 Updated existing desk message {prev_id} in channel {cid}.")
                                return
                        except Exception as edit_err:
                            logger.debug(f"Could not edit existing desk, will recreate: {edit_err}")
                    try:
                        old_msg = await channel.fetch_message(prev_id)
                        if old_msg:
                            await old_msg.delete()
                    except (discord.NotFound, discord.Forbidden):
                        pass
                    except Exception as de:
                        logger.debug(f"Could not delete previous desk {prev_id}: {de}")

                # 2. Also search recent channel history (limit 25) for any older bot desk messages
                bot_user_id = self.bot.user.id if self.bot.user else 0
                try:
                    async for msg in channel.history(limit=25):
                        if bot_user_id and msg.author.id == bot_user_id:
                            is_desk = any(
                                ("leave of absence" in (e.title or "").lower() or
                                 "loa) desk" in (e.title or "").lower() or
                                 "human resources" in (e.title or "").lower() or
                                 "self-service desk" in (e.title or "").lower() or
                                 "member desk" in (e.title or "").lower())
                                for e in msg.embeds
                            )
                            if is_desk:
                                try:
                                    await msg.delete()
                                    await asyncio.sleep(0.1)
                                except (discord.NotFound, discord.Forbidden):
                                    pass
                                except Exception:
                                    pass
                except Exception as sc_err:
                    logger.debug(f"Error scanning recent messages for old desk: {sc_err}")

                # 3. Post fresh silent desk embed and view
                new_msg = await channel.send(embed=desk_embed, view=desk_view, silent=True)

                # 4. Store new desk message ID
                database.set_setting(f"sticky_loa_desk_msg_{cid}", str(new_msg.id))
                if is_hr:
                    database.set_setting(f"sticky_self_service_msg_{cid}", str(new_msg.id))
                logger.info(f"📌 Reposted Desk message {new_msg.id} in channel {cid}")
            except Exception as err:
                logger.error(f"Error reposting desk in channel {cid}: {err}", exc_info=True)

    def _is_desk_sticky_message(self, message: Any) -> bool:
        """
        Structurally identifies the LOA / Member Desk sticky message by stored ID,
        embed title signature, or persistent desk button custom_ids.
        """
        if message is None:
            return False
        channel = getattr(message, "channel", None)
        cid = getattr(channel, "id", 0) if channel else 0
        msg_id = getattr(message, "id", None)
        if cid and msg_id is not None:
            saved_id = (
                database.get_setting(f"sticky_loa_desk_msg_{cid}", "")
                or database.get_setting(f"sticky_self_service_msg_{cid}", "")
            )
            if saved_id and str(msg_id) == str(saved_id):
                return True
        for emb in (getattr(message, "embeds", None) or []):
            title_lower = str(getattr(emb, "title", None) or "").lower()
            if (
                "leave of absence (loa) desk" in title_lower
                or "loa) desk" in title_lower
                or "human resources" in title_lower
                or "self-service desk" in title_lower
                or "member desk" in title_lower
            ):
                return True
        for row in (getattr(message, "components", None) or []):
            for child in (getattr(row, "children", None) or []):
                custom_id = str(getattr(child, "custom_id", None) or "")
                if custom_id.startswith("loa_desk:") or custom_id.startswith("hr_desk:"):
                    return True
        return False

    def schedule_loa_desk_repost(self, channel: Any, delay: float = 2.0):
        """Schedules a debounced repost of the LOA Desk in #leave-of-absence."""
        if not channel or not self.is_loa_channel(channel):
            return

        cid = getattr(channel, "id", 0)
        if cid in self._loa_tasks and not self._loa_tasks[cid].done():
            self._loa_tasks[cid].cancel()

        async def _delayed():
            try:
                if delay > 0:
                    await asyncio.sleep(delay)
                await self.repost_loa_desk(channel)
            except asyncio.CancelledError:
                pass

        self._loa_tasks[cid] = asyncio.create_task(_delayed())

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Listens for chat messages in designated channels and debounces re-posting sticky embeds."""
        if not self.is_loa_channel(message.channel):
            return

        if message.author.bot:
            if self._is_desk_sticky_message(message):
                return
            self.schedule_loa_desk_repost(message.channel, delay=2.5)
            return

        self.schedule_loa_desk_repost(message.channel, delay=2.0)


async def setup(bot: commands.Bot):
    await bot.add_cog(LOADeskCog(bot))
