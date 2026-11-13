"""
cogs/calamity_zone.py
Calamity Zone (CZ) Dungeon Queue & Aggressive/Defensive Stat Gate for Discord.
Operates in channel 1567819500416536678 and synchronizes bidirectionally with /cz on the web portal.
"""

import asyncio
import logging
from datetime import datetime, time as dt_time, timedelta, timezone as dt_timezone
from typing import Any, Dict, List, Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

import config
import database
from services import supabase_service
from services.discord_utils import resolve_interaction_ign, ResilientView, ResilientModal

logger = logging.getLogger("CalamityZoneCog")

# 22:00 UTC Sunday == 06:00 UTC+8 Monday (Weekly Calamity Zone Reset)
CZ_WEEKLY_RESET_TIME_UTC = dt_time(hour=22, minute=0, tzinfo=dt_timezone.utc)

CANONICAL_BOSSES = ("Amon Ra", "Pharaoh", "Bloody Knight", "Dark Lord", "Anubis")

CALAMITY_BOSS_TABLE_TEXT = (
    "**Nightmare Minimums**\n"
    "• **Amon Ra / Pharaoh:** `A 560` | `D 480`\n"
    "• **Bloody Knight / Dark Lord / Anubis:** `A 640` | `D 560`"
)

NIGHTMARE_SUMMARY_TEXT = (
    "• **Amon Ra / Pharaoh:** `A 560` | `D 480`\n"
    "• **Bloody Knight / Dark Lord / Anubis:** `A 640` | `D 560`"
)


def is_cz_runner(interaction: discord.Interaction) -> bool:
    """Checks if the user holds the Calamity Zone Runner role or is a Guild Officer/Admin."""
    user = interaction.user
    if not isinstance(user, discord.Member):
        return False
    if user.guild_permissions.administrator or user.guild_permissions.manage_guild:
        return True
    runner_role_id = int(getattr(config, "CALAMITY_RUNNER_ROLE_ID", 1567821423710437459) or 1567821423710437459)
    admin_role_id = int(getattr(config, "ADMIN_ROLE_ID", 0) or 0)
    for role in user.roles:
        if role.id == runner_role_id or (admin_role_id and role.id == admin_role_id):
            return True
    return False


# In-memory cache of member IGN, class, and A/D stats keyed by int(discord_id).
# Used by btn_join so send_modal() executes in <0.01ms with ZERO database or disk I/O.
_MEMBER_STATS_CACHE: Dict[int, Dict[str, Any]] = {}


def get_cached_member_stats(discord_id: int, fallback_ign: str) -> Dict[str, Any]:
    """Zero-I/O in-memory lookup for instant Discord modal opening."""
    cached = _MEMBER_STATS_CACHE.get(int(discord_id))
    if cached:
        return {
            "ign": str(cached.get("ign") or fallback_ign),
            "main_class": str(cached.get("main_class") or "Adventurer"),
            "aggressive": int(cached.get("aggressive") or 0),
            "defensive": int(cached.get("defensive") or 0),
        }
    return {
        "ign": fallback_ign,
        "main_class": "Adventurer",
        "aggressive": 0,
        "defensive": 0,
    }


def _resolve_member_local_stats_fast(discord_id: int, fallback_ign: str) -> Dict[str, Any]:
    """
    Local SQLite lookup (with in-memory cache population) for member IGN, class, and A/D stats.
    """
    cached = _MEMBER_STATS_CACHE.get(int(discord_id))
    ign = str(cached.get("ign") or fallback_ign) if cached else fallback_ign
    main_class = str(cached.get("main_class") or "Adventurer") if cached else "Adventurer"
    aggressive = int(cached.get("aggressive") or 0) if cached else 0
    defensive = int(cached.get("defensive") or 0) if cached else 0

    try:
        profile = database.get_member_profile(discord_id)
        if profile:
            if profile.get("ign"):
                ign = str(profile["ign"])
            cls = profile.get("game_class") or profile.get("class") or profile.get("main_class")
            if cls:
                main_class = str(cls)
            aggressive = max(aggressive, int(profile.get("aggressive") or 0))
            defensive = max(defensive, int(profile.get("defensive") or 0))
    except Exception:
        pass

    entry = {
        "ign": ign,
        "main_class": main_class,
        "aggressive": aggressive,
        "defensive": defensive,
    }
    _MEMBER_STATS_CACHE[int(discord_id)] = entry
    return entry


def _resolve_member_local_and_remote_stats(discord_id: int, fallback_ign: str) -> Dict[str, Any]:
    """Resolves the member's current IGN, class, and saved Aggressive/Defensive stats from SQLite + Supabase."""
    local_data = _resolve_member_local_stats_fast(discord_id, fallback_ign)
    ign = local_data["ign"]
    main_class = local_data["main_class"]
    aggressive = int(local_data["aggressive"] or 0)
    defensive = int(local_data["defensive"] or 0)

    try:
        remote = supabase_service.get_member_calamity_stats(str(discord_id), ign)
        if remote:
            if remote.get("ign"):
                ign = str(remote["ign"])
            if remote.get("main_class") and main_class == "Adventurer":
                main_class = str(remote["main_class"])
            if int(remote.get("aggressive") or 0) > 0:
                aggressive = int(remote["aggressive"])
            if int(remote.get("defensive") or 0) > 0:
                defensive = int(remote["defensive"])
    except Exception:
        pass

    # Warm local SQLite & in-memory cache if remote had stats
    if aggressive > 0 and defensive > 0:
        _cache_member_ad_stats_locally(discord_id, ign, main_class, aggressive, defensive)
    else:
        _MEMBER_STATS_CACHE[int(discord_id)] = {
            "ign": ign,
            "main_class": main_class,
            "aggressive": aggressive,
            "defensive": defensive,
        }

    return {
        "ign": ign,
        "main_class": main_class,
        "aggressive": aggressive,
        "defensive": defensive,
    }


def _cache_member_ad_stats_locally(
    discord_id: int,
    ign: str,
    main_class: str,
    aggressive: int,
    defensive: int,
) -> None:
    """Updates in-memory and local SQLite cache with the member's Aggressive & Defensive stats."""
    _MEMBER_STATS_CACHE[int(discord_id)] = {
        "ign": ign or "Member",
        "main_class": main_class or "Adventurer",
        "aggressive": int(aggressive),
        "defensive": int(defensive),
    }
    try:
        existing_profile = database.get_member_profile(discord_id) or {}
        merged = dict(existing_profile)
        merged["ign"] = ign or existing_profile.get("ign") or "Member"
        resolved_cls = (
            main_class
            if main_class and main_class != "Adventurer"
            else (
                existing_profile.get("game_class")
                or existing_profile.get("class")
                or existing_profile.get("main_class")
                or "Adventurer"
            )
        )
        merged["class"] = resolved_cls
        merged["main_class"] = resolved_cls
        merged["aggressive"] = int(aggressive)
        merged["defensive"] = int(defensive)
        _MEMBER_STATS_CACHE[int(discord_id)]["main_class"] = resolved_cls
        _MEMBER_STATS_CACHE[int(discord_id)]["ign"] = merged["ign"]
        guild_id = int(existing_profile.get("guild_id") or getattr(config, "GUILD_ID", 0) or 0)
        database.save_member_profile(int(discord_id), guild_id, merged)
    except Exception as e:
        logger.debug(f"Failed caching local CZ stats for {ign} ({discord_id}): {e}")


def _save_member_ad_stats_everywhere(
    discord_id: int,
    ign: str,
    main_class: str,
    aggressive: int,
    defensive: int,
) -> None:
    """Persists Aggressive and Defensive stats to local SQLite and Supabase."""
    _cache_member_ad_stats_locally(discord_id, ign, main_class, aggressive, defensive)

    try:
        supabase_service.update_member_aggressive_defensive_stats_in_supabase(
            str(discord_id),
            ign,
            int(aggressive),
            int(defensive),
            "",
            main_class,
        )
    except Exception as e:
        logger.warning(f"Failed saving Supabase CZ stats for {ign} ({discord_id}): {e}")


def build_cz_sticky_embed(queue_rows: Optional[List[Dict[str, Any]]] = None) -> discord.Embed:
    """
    Builds the persistent Calamity Zone sticky embed.
    Does not list queued members publicly in the channel embed to keep #cz-queue clean.
    """
    portal_ch_id = int(getattr(config, "MEMBER_PORTAL_CHANNEL_ID", 1564007896180592740) or 1564007896180592740)
    embed = discord.Embed(
        title="CALAMITY ZONE — NIGHTMARE QUEUE",
        description=(
            "Click **Queue** below or manage your queue, cancel, and track runs live on the website:\n"
            "🌐 **https://www.lunaris-guild.online/cz**\n\n"
            f"**How to Register / Log In to the Website**\n"
            f"• Head to <#{portal_ch_id}> and click **Website Login / Get PIN** for instant 1-Click access, "
            f"or click **Set Password** to register your permanent web login.\n\n"
            f"**Nightmare Stat Minimums**\n{NIGHTMARE_SUMMARY_TEXT}"
        ),
        color=0xF59E0B,
    )
    embed.set_footer(text="LUNARIS Calamity Zone • Queue in Discord or on the Website")
    return embed


class EphemeralBossSelect(discord.ui.Select):
    """Multi-select dropdown so members choose All Bosses or specific bosses without typing."""

    def __init__(
        self,
        cog: "CalamityZoneCog",
        ign: str,
        main_class: str,
        aggressive: int,
        defensive: int,
    ):
        self.cog = cog
        self.ign = ign
        self.main_class = main_class
        self.aggressive = aggressive
        self.defensive = defensive

        options = [
            discord.SelectOption(
                label="All Bosses",
                value="All Bosses",
                description="Queue for Amon Ra, Pharaoh, Bloody Knight, Dark Lord & Anubis",
            ),
            discord.SelectOption(
                label="Amon Ra",
                value="Amon Ra",
                description="Nightmare Min: A 560 | D 480",
            ),
            discord.SelectOption(
                label="Pharaoh",
                value="Pharaoh",
                description="Nightmare Min: A 560 | D 480",
            ),
            discord.SelectOption(
                label="Bloody Knight",
                value="Bloody Knight",
                description="Nightmare Min: A 640 | D 560",
            ),
            discord.SelectOption(
                label="Dark Lord",
                value="Dark Lord",
                description="Nightmare Min: A 640 | D 560",
            ),
            discord.SelectOption(
                label="Anubis",
                value="Anubis",
                description="Nightmare Min: A 640 | D 560",
            ),
        ]
        super().__init__(
            placeholder="Select boss(es) to queue (can choose multiple or All Bosses)...",
            min_values=1,
            max_values=len(options),
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        chosen = list(self.values)
        if "All Bosses" in chosen:
            target_bosses = list(CANONICAL_BOSSES)
        else:
            target_bosses = [b for b in CANONICAL_BOSSES if b in chosen]

        result = await asyncio.to_thread(
            supabase_service.enqueue_calamity_zone,
            str(interaction.user.id),
            self.ign,
            self.main_class,
            self.aggressive,
            self.defensive,
            "",
            target_bosses,
            "",
            "Nightmare",
        )

        if not result:
            await interaction.followup.send(
                "Could not join the queue right now. Please try again.",
                ephemeral=True,
            )
            return

        # Compute member's line position per boss for their ephemeral confirmation
        pos_parts: List[str] = []
        try:
            queue_rows = await asyncio.to_thread(supabase_service.fetch_calamity_zone_queue, "Nightmare")
            my_did = str(interaction.user.id)
            for b in target_bosses:
                boss_rows = [
                    r for r in queue_rows
                    if str(r.get("boss_scope") or "").strip().lower() == b.lower()
                ]
                my_idx = next(
                    (i for i, r in enumerate(boss_rows, start=1) if str(r.get("discord_id") or "") == my_did),
                    len(boss_rows) or 1,
                )
                pos_parts.append(f"**{b}** (`#{my_idx}`)")
        except Exception:
            pos_parts = [f"**{b}**" for b in target_bosses]

        boss_summary = ", ".join(pos_parts) if pos_parts else ", ".join(target_bosses)
        await interaction.edit_original_response(
            content=(
                f"✅ **{self.ign}** queued for {boss_summary} "
                f"(**A {self.aggressive}** | **D {self.defensive}**)."
            ),
            view=None,
        )


class EphemeralBossSelectView(ResilientView):
    def __init__(
        self,
        cog: "CalamityZoneCog",
        ign: str,
        main_class: str,
        aggressive: int,
        defensive: int,
    ):
        super().__init__(timeout=180)
        self.cog = cog
        self.ign = ign
        self.main_class = main_class
        self.aggressive = aggressive
        self.defensive = defensive
        self.add_item(
            EphemeralBossSelect(
                cog=cog,
                ign=ign,
                main_class=main_class,
                aggressive=aggressive,
                defensive=defensive,
            )
        )

    @discord.ui.button(
        label="Cancel My Queue",
        style=discord.ButtonStyle.danger,
        row=1,
    )
    async def btn_ephemeral_cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        queue_rows = await asyncio.to_thread(supabase_service.fetch_calamity_zone_queue, "Nightmare")
        my_rows = [
            r
            for r in queue_rows
            if str(r.get("discord_id") or "").strip() == str(interaction.user.id)
        ]

        if not my_rows:
            await interaction.edit_original_response(
                content="You do not currently have an active entry in the Calamity Zone queue.",
                view=None,
            )
            return

        if len(my_rows) == 1:
            await asyncio.to_thread(
                supabase_service.cancel_calamity_zone_entry,
                str(interaction.user.id),
                None,
                False,
                None,
            )
            await interaction.edit_original_response(
                content=f"Cancelled your Calamity Zone queue entry (**{my_rows[0].get('boss_scope')}**).",
                view=None,
            )
            return

        view = MemberCancelBossView(self.cog, my_rows)
        await interaction.edit_original_response(
            content="Select which queued boss(es) you want to cancel:",
            view=view,
        )


class CalamityStatsModal(ResilientModal, title="Calamity Zone — Aggressive & Defensive"):
    def __init__(
        self,
        cog: "CalamityZoneCog",
        ign: str,
        main_class: str,
        current_a: int = 0,
        current_d: int = 0,
    ):
        super().__init__()
        self.cog = cog
        self.ign = ign
        self.main_class = main_class
        self.current_a = int(current_a or 0)
        self.current_d = int(current_d or 0)

        has_saved_stats = self.current_a > 0 and self.current_d > 0

        self.aggressive_input = discord.ui.TextInput(
            label="Aggressive Stat (A)",
            placeholder=(
                f"Leave blank if already updated (Current: A {self.current_a})"
                if has_saved_stats
                else "Required — e.g. 560"
            ),
            required=not has_saved_stats,
            max_length=7,
        )
        self.defensive_input = discord.ui.TextInput(
            label="Defensive Stat (D)",
            placeholder=(
                f"Leave blank if already updated (Current: D {self.current_d})"
                if has_saved_stats
                else "Required — e.g. 480"
            ),
            required=not has_saved_stats,
            max_length=7,
        )

        self.add_item(self.aggressive_input)
        self.add_item(self.defensive_input)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        raw_a = str(self.aggressive_input.value or "").replace(",", "").strip()
        raw_d = str(self.defensive_input.value or "").replace(",", "").strip()

        saved_a = self.current_a
        saved_d = self.current_d
        resolved_ign = self.ign
        resolved_class = self.main_class

        # Resolve authoritative IGN/class/stats in background thread after defer()
        if resolved_class == "Adventurer" or ((not raw_a or not raw_d) and (saved_a <= 0 or saved_d <= 0)):
            fallback_ign = await asyncio.to_thread(resolve_interaction_ign, interaction) or resolved_ign
            remote_stats = await asyncio.to_thread(
                _resolve_member_local_and_remote_stats,
                interaction.user.id,
                fallback_ign,
            )
            saved_a = max(saved_a, int(remote_stats.get("aggressive") or 0))
            saved_d = max(saved_d, int(remote_stats.get("defensive") or 0))
            if remote_stats.get("ign"):
                resolved_ign = str(remote_stats["ign"])
            if remote_stats.get("main_class") and resolved_class == "Adventurer":
                resolved_class = str(remote_stats["main_class"])

        if raw_a:
            if not raw_a.isdigit():
                await interaction.followup.send(
                    "Aggressive (A) must be a positive whole number (e.g. `560`).",
                    ephemeral=True,
                )
                return
            agg = int(raw_a)
        else:
            agg = saved_a

        if raw_d:
            if not raw_d.isdigit():
                await interaction.followup.send(
                    "Defensive (D) must be a positive whole number (e.g. `480`).",
                    ephemeral=True,
                )
                return
            dfn = int(raw_d)
        else:
            dfn = saved_d

        if agg <= 0 or dfn <= 0 or agg > 100000 or dfn > 100000:
            await interaction.followup.send(
                "You must enter both **Aggressive Stat (A)** and **Defensive Stat (D)** (greater than 0) before queueing. "
                "Leaving them blank is only available after you have saved your A & D stats at least once.",
                ephemeral=True,
            )
            return

        # Save to SQLite + Supabase if the member entered new numbers (or if local cache was empty)
        if raw_a or raw_d or self.current_a <= 0 or self.current_d <= 0:
            await asyncio.to_thread(
                _save_member_ad_stats_everywhere,
                interaction.user.id,
                resolved_ign,
                resolved_class,
                agg,
                dfn,
            )

        view = EphemeralBossSelectView(
            cog=self.cog,
            ign=resolved_ign,
            main_class=resolved_class,
            aggressive=agg,
            defensive=dfn,
        )
        await interaction.followup.send(
            f"**{resolved_ign}** — Stats: **A {agg}** | **D {dfn}**\n"
            "Select which boss(es) you want to queue for below:",
            view=view,
            ephemeral=True,
        )


class MemberCancelBossSelect(discord.ui.Select):
    def __init__(self, cog: "CalamityZoneCog", my_rows: List[Dict[str, Any]]):
        self.cog = cog
        self.my_rows = my_rows
        options = [
            discord.SelectOption(
                label="Cancel All Queued Bosses",
                value="ALL",
                description="Remove yourself from all Calamity Zone boss queues",
            )
        ]
        seen = set()
        for r in my_rows:
            b = str(r.get("boss_scope") or "")
            if b and b not in seen:
                seen.add(b)
                options.append(
                    discord.SelectOption(
                        label=f"Cancel {b}",
                        value=b,
                    )
                )
        super().__init__(
            placeholder="Select which boss queue(s) to cancel...",
            min_values=1,
            max_values=len(options),
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        chosen = list(self.values)
        if "ALL" in chosen:
            cancelled = await asyncio.to_thread(
                supabase_service.cancel_calamity_zone_entry,
                str(interaction.user.id),
                None,
                False,
                None,
            )
            label = "all bosses"
        else:
            cancelled = await asyncio.to_thread(
                supabase_service.cancel_calamity_zone_entry,
                str(interaction.user.id),
                None,
                False,
                chosen,
            )
            label = ", ".join(chosen)

        if not cancelled:
            await interaction.edit_original_response(
                content="Your queue entry was already cancelled or completed.",
                view=None,
            )
            return

        await interaction.edit_original_response(
            content=f"Cancelled your Calamity Zone queue for **{label}**.",
            view=None,
        )


class MemberCancelBossView(ResilientView):
    def __init__(self, cog: "CalamityZoneCog", my_rows: List[Dict[str, Any]]):
        super().__init__(timeout=120)
        self.add_item(MemberCancelBossSelect(cog, my_rows))


class RunnerDoneView(ResilientView):
    """Two-row selector for Runners: Boss Scope + Member Multi-Select (prevents >25 option crashes)."""

    def __init__(self, cog: "CalamityZoneCog", queue_rows: List[Dict[str, Any]]):
        super().__init__(timeout=180)
        self.cog = cog
        self.queue_rows = queue_rows
        self.selected_boss_filter: str = "ALL"

        # Group unique members in FIFO order
        member_groups: List[Dict[str, Any]] = []
        seen_keys = set()
        for r in queue_rows:
            did = str(r.get("discord_id") or "").strip()
            ign = str(r.get("ign") or "Unknown").strip()
            key = did if did else ign.lower()
            if key not in seen_keys:
                seen_keys.add(key)
                raw_bosses = [
                    str(x.get("boss_scope") or "").strip()
                    for x in queue_rows
                    if (str(x.get("discord_id") or "").strip() if did else str(x.get("ign") or "").strip().lower()) == key
                ]
                bosses = [
                    b for b in CANONICAL_BOSSES
                    if any(rb.lower() == b.lower() for rb in raw_bosses)
                ]
                member_groups.append(
                    {
                        "key": key,
                        "discord_id": did,
                        "ign": ign,
                        "defensive": int(r.get("defensive_stat") or 0),
                        "aggressive": int(r.get("aggressive_stat") or 0),
                        "bosses": bosses,
                    }
                )

        boss_options = [
            discord.SelectOption(
                label="All Queued Bosses (Full Run)",
                value="ALL",
                description="Mark all queued bosses Done for the selected member(s)",
                default=True,
            )
        ]
        for b in CANONICAL_BOSSES:
            boss_options.append(
                discord.SelectOption(
                    label=f"{b} Only",
                    value=b,
                    description=f"Mark only {b} Done for the selected member(s)",
                )
            )

        self.boss_select = discord.ui.Select(
            placeholder="1. Choose Boss Scope (Default: All Queued Bosses)...",
            min_values=1,
            max_values=1,
            options=boss_options,
            row=0,
        )
        self.boss_select.callback = self._on_boss_selected
        self.add_item(self.boss_select)

        member_options: List[discord.SelectOption] = []
        for idx, m in enumerate(member_groups[:25], start=1):
            b_summary = "All 5 Bosses" if len(m["bosses"]) == 5 else ", ".join(m["bosses"])
            member_options.append(
                discord.SelectOption(
                    label=f"#{idx} {m['ign']} (A {m['aggressive']} | D {m['defensive']})"[:100],
                    value=m["key"],
                    description=f"Bosses: {b_summary}"[:100],
                )
            )

        self.member_select = discord.ui.Select(
            placeholder="2. Select 1 to 4 members to mark Done...",
            min_values=1,
            max_values=min(4, len(member_options)),
            options=member_options,
            row=1,
        )
        self.member_select.callback = self._on_members_selected
        self.add_item(self.member_select)

    async def _on_boss_selected(self, interaction: discord.Interaction):
        self.selected_boss_filter = self.boss_select.values[0]
        for opt in self.boss_select.options:
            opt.default = opt.value == self.selected_boss_filter
        await interaction.response.edit_message(view=self)

    async def _on_members_selected(self, interaction: discord.Interaction):
        if not is_cz_runner(interaction):
            await interaction.response.send_message(
                "Access Denied: You do not have permission to mark runs as Done.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        chosen_keys = set(self.member_select.values)
        target_qids: List[str] = []
        for r in self.queue_rows:
            did = str(r.get("discord_id") or "").strip()
            ign = str(r.get("ign") or "Unknown").strip()
            key = did if did else ign.lower()
            if key not in chosen_keys:
                continue
            if self.selected_boss_filter != "ALL" and str(r.get("boss_scope") or "") != self.selected_boss_filter:
                continue
            target_qids.append(str(r["id"]))

        if not target_qids:
            await interaction.followup.send(
                f"None of the selected members were queued for **{self.selected_boss_filter}**.",
                ephemeral=True,
            )
            return

        runner_ign = resolve_interaction_ign(interaction) or interaction.user.display_name
        completed_rows = await asyncio.to_thread(
            supabase_service.complete_calamity_zone_entries,
            target_qids,
            runner_ign,
            str(interaction.user.id),
            "complete",
        )

        if not completed_rows:
            await interaction.followup.send(
                "Selected queue entry was already completed or cancelled.",
                ephemeral=True,
            )
            return

        await interaction.edit_original_response(
            content="Marked selected Calamity Zone run(s) as **Done**.",
            view=None,
        )


class CalamityZoneStickyView(ResilientView):
    def __init__(self, cog: "CalamityZoneCog"):
        super().__init__(timeout=None)
        self.cog = cog
        self.add_item(
            discord.ui.Button(
                label="Website",
                style=discord.ButtonStyle.link,
                url="https://www.lunaris-guild.online/cz",
                row=0,
            )
        )

    @discord.ui.button(
        label="Queue",
        style=discord.ButtonStyle.primary,
        custom_id="cz_btn_join",
        row=0,
    )
    async def btn_join(self, interaction: discord.Interaction, button: discord.ui.Button):
        cached_stats = get_cached_member_stats(interaction.user.id, interaction.user.display_name)
        resolved_ign = cached_stats["ign"] or interaction.user.display_name
        resolved_class = cached_stats["main_class"]
        agg = int(cached_stats["aggressive"] or 0)
        dfn = int(cached_stats["defensive"] or 0)

        modal = CalamityStatsModal(
            self.cog,
            ign=resolved_ign,
            main_class=resolved_class,
            current_a=agg,
            current_d=dfn,
        )
        await interaction.response.send_modal(modal)


class CalamityZoneCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._sticky_lock = asyncio.Lock()
        self._sticky_debounce_task: Optional[asyncio.Task] = None
        self.sticky_view = CalamityZoneStickyView(self)

    async def cog_load(self):
        self.bot.add_view(self.sticky_view)
        if not self.sync_cz_web_events_loop.is_running():
            self.sync_cz_web_events_loop.start()
        if not self.daily_cz_queue_reset_loop.is_running():
            self.daily_cz_queue_reset_loop.start()
        asyncio.create_task(self._startup_sequence())

    async def cog_unload(self):
        if self._sticky_debounce_task and not self._sticky_debounce_task.done():
            self._sticky_debounce_task.cancel()
        if self.sync_cz_web_events_loop.is_running():
            self.sync_cz_web_events_loop.cancel()
        if self.daily_cz_queue_reset_loop.is_running():
            self.daily_cz_queue_reset_loop.cancel()

    def get_cz_channel(self) -> Optional[discord.TextChannel]:
        channel_id = int(getattr(config, "CALAMITY_ZONE_CHANNEL_ID", 1567819500416536678) or 1567819500416536678)
        ch = self.bot.get_channel(channel_id)
        if isinstance(ch, discord.TextChannel):
            return ch
        return None

    async def resolve_cz_channel(self) -> Optional[discord.TextChannel]:
        channel = self.get_cz_channel()
        if channel:
            return channel
        channel_id = int(getattr(config, "CALAMITY_ZONE_CHANNEL_ID", 1567819500416536678) or 1567819500416536678)
        try:
            fetched = await self.bot.fetch_channel(channel_id)
            if isinstance(fetched, discord.TextChannel):
                return fetched
        except Exception as e:
            logger.error(f"Could not fetch Calamity Zone channel {channel_id}: {e}")
        return None

    async def _warm_local_stats_from_queue(self):
        """Warms in-memory and local SQLite member_profiles with A/D stats from active Supabase queue entries."""
        try:
            rows = await asyncio.to_thread(supabase_service.fetch_calamity_zone_queue, "Nightmare")
            for r in rows:
                did_str = str(r.get("discord_id") or "").strip()
                agg = int(r.get("aggressive_stat") or 0)
                dfn = int(r.get("defensive_stat") or 0)
                if did_str.isdigit() and agg > 0 and dfn > 0:
                    _MEMBER_STATS_CACHE[int(did_str)] = {
                        "ign": str(r.get("ign") or "Member"),
                        "main_class": str(r.get("main_class") or "Adventurer"),
                        "aggressive": agg,
                        "defensive": dfn,
                    }
        except Exception as e:
            logger.debug(f"Could not warm local CZ stats from queue: {e}")

    async def _startup_sequence(self):
        try:
            await self.bot.wait_until_ready()
            await asyncio.sleep(2)
            await self._warm_local_stats_from_queue()
            channel = await self.resolve_cz_channel()
            if channel:
                logger.info(f"Checking Calamity Zone sticky in #{channel.name} ({channel.id})...")
                await self.refresh_sticky(channel, force_repost=False)
        except Exception as e:
            logger.error(f"Calamity Zone startup sequence error: {e}")

    def schedule_sticky_repost(self, channel: discord.TextChannel, delay: float = 5.0) -> None:
        """
        5-second sliding idle debounce for re-anchoring the sticky panel below user/runner chat.
        Never deletes human messages; waits for active chatting/tagging to pause before sliding
        the sticky panel to the bottom once.
        """
        if self._sticky_debounce_task and not self._sticky_debounce_task.done():
            self._sticky_debounce_task.cancel()

        async def _delayed():
            try:
                await asyncio.sleep(delay)
                await self.refresh_sticky(channel, force_repost=True)
            except asyncio.CancelledError:
                pass
            except Exception as e:
                logger.debug(f"Debounced CZ sticky repost error: {e}")

        self._sticky_debounce_task = asyncio.create_task(_delayed())

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return
        channel_id = int(getattr(config, "CALAMITY_ZONE_CHANNEL_ID", 1567819500416536678) or 1567819500416536678)
        if message.channel.id != channel_id:
            return
        if isinstance(message.channel, discord.TextChannel):
            self.schedule_sticky_repost(message.channel, delay=5.0)

    async def refresh_sticky(self, channel: discord.TextChannel, force_repost: bool = False) -> None:
        """Ensures the Calamity Zone sticky panel is up to date and anchored at the bottom of the channel."""
        async with self._sticky_lock:
            try:
                embed = build_cz_sticky_embed()
                stored_msg_id_str = database.get_setting("cz_sticky_message_id", "0")
                stored_msg_id = int(stored_msg_id_str) if str(stored_msg_id_str).isdigit() else 0

                if (
                    force_repost
                    and stored_msg_id > 0
                    and getattr(channel, "last_message_id", None) == stored_msg_id
                ):
                    return

                if stored_msg_id > 0 and not force_repost:
                    try:
                        msg = await channel.fetch_message(stored_msg_id)
                        await msg.edit(embed=embed, view=self.sticky_view)
                        logger.info(f"Updated existing Calamity Zone sticky {stored_msg_id} in #{channel.name}")
                        return
                    except discord.NotFound:
                        pass
                    except Exception as edit_err:
                        logger.debug(f"Could not edit existing CZ sticky {stored_msg_id}: {edit_err}")

                if stored_msg_id > 0:
                    try:
                        old_msg = await channel.fetch_message(stored_msg_id)
                        await old_msg.delete()
                    except Exception:
                        pass

                try:
                    async for recent_msg in channel.history(limit=15):
                        if (
                            recent_msg.author.id == self.bot.user.id
                            and recent_msg.embeds
                            and recent_msg.embeds[0].title == "CALAMITY ZONE — NIGHTMARE QUEUE"
                        ):
                            try:
                                await recent_msg.delete()
                            except Exception:
                                pass
                except Exception:
                    pass

                new_msg = await channel.send(embed=embed, view=self.sticky_view)
                database.set_setting("cz_sticky_message_id", str(new_msg.id))
                logger.info(f"Posted Calamity Zone sticky message {new_msg.id} in #{channel.name} ({channel.id})")
            except Exception as e:
                logger.warning(f"Failed to refresh Calamity Zone sticky in #{channel.name}: {e}")

    @tasks.loop(seconds=15.0)
    async def sync_cz_web_events_loop(self):
        """Synchronizes web-originated Calamity Zone queue updates, run starts, and completions to Discord."""
        if not self.bot.is_ready():
            return
        channel = await self.resolve_cz_channel()
        if not channel:
            return

        try:
            events = await asyncio.to_thread(supabase_service.fetch_unnotified_cz_web_events, 25)
            if not events:
                return

            for ev in events:
                qid = str(ev.get("id") or "")
                status = str(ev.get("status") or "Queued")
                ign = str(ev.get("ign") or "Member")
                did = str(ev.get("discord_id") or "").strip()
                mclass = str(ev.get("main_class") or "Adventurer")
                agg = int(ev.get("aggressive_stat") or 0)
                dfn = int(ev.get("defensive_stat") or 0)

                # Warm in-memory & local SQLite cache off the event loop whenever web activity occurs
                if did.isdigit() and agg > 0 and dfn > 0:
                    await asyncio.to_thread(_cache_member_ad_stats_locally, int(did), ign, mclass, agg, dfn)

                await asyncio.to_thread(supabase_service.mark_cz_web_event_notified, qid, status)
        except Exception as e:
            logger.debug(f"CZ web sync loop error: {e}")


    @tasks.loop(time=CZ_WEEKLY_RESET_TIME_UTC)
    async def daily_cz_queue_reset_loop(self):
        """Weekly Monday 06:00 AM UTC+8 automatic reset of prior-week CZ queue entries."""
        if not self.bot.is_ready():
            return
        now_manila = datetime.now(dt_timezone(timedelta(hours=8)))
        if now_manila.weekday() != 0:
            return
        try:
            cancelled_count = await asyncio.to_thread(supabase_service.reset_stale_calamity_zone_queue)
            if cancelled_count > 0:
                logger.info(f"Weekly CZ queue reset (Mon 06:00 UTC+8): automatically expired {cancelled_count} prior-week queue entries.")
                channel = await self.resolve_cz_channel()
                if channel:
                    await self.refresh_sticky(channel, force_repost=False)
        except Exception as e:
            logger.error(f"Error in weekly CZ queue reset loop: {e}")

    @app_commands.command(
        name="cz_reset_queue",
        description="Admin/Runner: Reset and expire stale Calamity Zone queue entries older than Monday 6AM (UTC+8)."
    )
    async def cz_reset_queue(self, interaction: discord.Interaction):
        if not is_cz_runner(interaction):
            await interaction.response.send_message(
                "❌ **Access Denied**: You must be a Calamity Zone Runner or Guild Officer to reset the queue.",
                ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            cancelled_count = await asyncio.to_thread(supabase_service.reset_stale_calamity_zone_queue)
            channel = await self.resolve_cz_channel()
            if channel:
                await self.refresh_sticky(channel, force_repost=False)

            if cancelled_count > 0:
                await interaction.edit_original_response(
                    content=f"✅ **Calamity Zone Queue Reset**: Successfully expired **{cancelled_count}** prior-week queue entries (older than Monday 6:00 AM UTC+8). Current week entries remain active."
                )
            else:
                await interaction.edit_original_response(
                    content="ℹ️ **Calamity Zone Queue**: No stale entries found. All active entries were queued in the current week (since Monday 6:00 AM UTC+8)."
                )
        except Exception as e:
            logger.error(f"Error in /cz_reset_queue: {e}")
            await interaction.edit_original_response(
                content=f"❌ Failed to reset queue: {e}"
            )


async def setup(bot: commands.Bot):
    await bot.add_cog(CalamityZoneCog(bot))
