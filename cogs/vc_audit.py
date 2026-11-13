import logging
import asyncio
import re
from typing import Optional, List, Dict, Set, Any, Union, Tuple
import discord
from discord import app_commands
from discord.ext import commands
import database
from dataclasses import dataclass
from datetime import datetime
from services.discord_utils import (
    EphemeralAutoCloseView,
    UserEphemeralManager,
    is_officer,
    is_commander_or_officer,
    COMMANDER_VOICE_CHANNEL_IDS,
)
from services.sheets_engine.formatting import clean_pilot_name
from services import supabase_service

logger = logging.getLogger("VCAuditCog")


def _get_pilot_mappings_ssot(guild_id: int) -> List[Dict[str, Any]]:
    """
    Fetches active pilot mappings from Supabase public.member_pilots (SSOT)
    and refreshes the local SQLite cache. Falls back to SQLite if Supabase is unavailable.
    """
    try:
        remote = supabase_service.get_active_member_pilots_from_supabase()
        if remote is not None:
            try:
                database.replace_pilot_mappings_cache(guild_id, remote)
            except Exception as cache_err:
                logger.warning(f"Failed to refresh SQLite pilot cache: {cache_err}")
            return remote
    except Exception as e:
        logger.warning(f"Supabase pilot lookup failed, falling back to SQLite: {e}")
    return database.get_pilot_mappings(guild_id)

# Known guild pilot / alt pairings
KNOWN_PILOT_ALIASES: Dict[str, str] = {
    'yuckfou': 'sykoジ',
    'dongkiee': '6th',
    'halimawumeut': 'wtfudge?!',
    'oha': 'nyxen',
    'gord': 'wizmeralda',
    'hard2get': 'wizmeralda',
}


def get_member_candidate_names(member: discord.Member, ign_map: Optional[dict] = None) -> Set[str]:
    """
    Extracts all candidate identifier names for a guild member:
    - Cleaned server nickname
    - Nickname without clan tags / brackets
    - Nickname first token
    - Discord username & global name
    - Approved IGN from database
    """
    names: Set[str] = set()
    if not member:
        return names

    # 1. Server Display Name / Nickname
    dname = member.display_name.strip()
    names.add(dname.lower())

    # Strip leadership icons & pilot tags
    cleaned_d = clean_pilot_name(dname).lower()
    if cleaned_d:
        names.add(cleaned_d)

    # Strip bracketed tags: e.g. "[AHC] Alex" -> "alex", "Alex (Knight)" -> "alex"
    no_brackets = re.sub(r"[\(\[\{].*?[\)\]\}]", "", dname).strip().lower()
    if no_brackets:
        names.add(clean_pilot_name(no_brackets).lower())

    # Split on delimiters like "|", "/", "-": e.g. "Alex | SinX" -> "alex"
    split_first = re.split(r"[\s|/\-]+", cleaned_d)[0].strip()
    if len(split_first) >= 2:
        names.add(split_first)

    # 2. Discord username & global_name
    names.add(member.name.strip().lower())
    if hasattr(member, "global_name") and member.global_name:
        names.add(member.global_name.strip().lower())

    # 3. Approved IGN from database
    if ign_map:
        info = ign_map.get(str(member.id)) or ign_map.get(member.name.lower())
        if info and isinstance(info, dict) and info.get("ign"):
            ign = str(info["ign"]).strip().lower()
            if ign:
                names.add(ign)
                names.add(clean_pilot_name(ign).lower())

    return {n for n in names if len(n) >= 2}


def check_is_pilot_for_member(voice_display_name: str, member_candidates: Set[str]) -> bool:
    """
    Determines if a voice channel member's nickname/display name indicates they are piloting a member.
    """
    if not voice_display_name or not member_candidates:
        return False

    v_raw = voice_display_name.strip()
    v_lower = v_raw.lower()

    # 1. Cleaned pilot tag check: e.g. "Alex (Pilot)", "[Pilot] Alex", "Alex - Pilot", "Alex_pilot"
    cleaned = clean_pilot_name(v_raw).lower()
    if cleaned != v_lower and cleaned in member_candidates:
        return True

    # 2. Parentheses / bracket check: e.g. "Bob (Alex)", "Bob [Alex]", "Bob (Pilot Alex)", "Bob (Alex - Pilot)"
    bracket_match = re.search(r"[\(\[\{]([^\)\]\}]+)[\)\]\}]", v_raw)
    if bracket_match:
        inside = bracket_match.group(1).strip().lower()
        inside_cleaned = clean_pilot_name(inside).lower()
        pilot_target = re.sub(r"^pilot[\s:\-_]+", "", inside_cleaned).strip()
        if pilot_target in member_candidates or inside_cleaned in member_candidates or inside in member_candidates:
            return True

    # 3. Prefix / suffix regex checks: e.g. "Pilot: Alex", "Pilot Alex", "Alex Pilot"
    prefix_match = re.search(r"^pilot[\s:\-_]+(.+)", v_raw, re.IGNORECASE)
    if prefix_match:
        target = clean_pilot_name(prefix_match.group(1)).strip().lower()
        if target in member_candidates:
            return True

    suffix_match = re.search(r"(.+)[\s:\-_]+pilot$", v_raw, re.IGNORECASE)
    if suffix_match:
        target = clean_pilot_name(suffix_match.group(1)).strip().lower()
        if target in member_candidates:
            return True

    return False


def find_pilot_for_member(
    member: discord.Member,
    candidate_names: Set[str],
    available_voice_members: List[discord.Member],
    db_mappings: List[Dict[str, Any]],
) -> Optional[discord.Member]:
    """
    Checks if any member currently in the voice channel is acting as a pilot for `member`.
    Priority:
    1. Explicit DB pilot mapping (pilot_user_id -> member_user_id or member_name)
    2. Known alias dictionary (e.g. yuckfou -> sykoジ, dongkiee -> 6th)
    3. Nickname / Display name pattern detection (Alex (Pilot), Bob (Alex), [Pilot] Alex, Pilot: Alex, etc.)
    """
    # 1. DB Mappings
    for row in db_mappings:
        p_uid = row.get("pilot_user_id")
        m_uid = row.get("member_user_id")
        m_name = (row.get("member_name") or "").strip().lower()

        if m_uid == member.id or (m_name and m_name in candidate_names):
            for v in available_voice_members:
                if v.id == p_uid:
                    return v

    # 2. Known guild aliases
    for v in available_voice_members:
        v_uname = v.name.strip().lower()
        v_dname = clean_pilot_name(v.display_name).strip().lower()
        for v_key in (v_uname, v_dname):
            if v_key in KNOWN_PILOT_ALIASES:
                target_alias = KNOWN_PILOT_ALIASES[v_key].strip().lower()
                if target_alias in candidate_names:
                    return v

    # 3. Nickname / Display Name Pattern
    for v in available_voice_members:
        if check_is_pilot_for_member(v.display_name, candidate_names):
            return v
        if check_is_pilot_for_member(v.name, candidate_names):
            return v

    return None


@dataclass
class PilotAuditResolution:
    piloted_present: Dict[discord.Member, discord.Member]  # member -> pilot
    truly_missing: List[discord.Member]                   # members confirmed missing (no pilot in VC)
    unresolved_conflicts: List[Dict[str, Any]]            # list of conflicts for officer review


@dataclass
class VCAuditSnapshot:
    guild_id: int
    preset_id: int
    target_channel_id: int
    target_role_id: int
    generation: int
    timestamp: datetime
    truly_missing: List[discord.Member]
    piloted_present: Dict[discord.Member, discord.Member]
    unresolved_conflicts: List[Dict[str, Any]]
    is_complete: bool


def _add_chunked_fields(embed: discord.Embed, base_name: str, lines: List[str]):
    """Adds fields to an embed, chunking lines to stay within Discord's 1024-character field limit."""
    chunk = ""
    field_count = 1
    for line in lines:
        if len(chunk) + len(line) + 1 > 1000:
            fname = base_name if field_count == 1 else f"{base_name} (Cont. {field_count})"
            embed.add_field(name=fname, value=chunk, inline=False)
            chunk = line + "\n"
            field_count += 1
        else:
            chunk += line + "\n"
    if chunk:
        fname = base_name if field_count == 1 else f"{base_name} (Cont. {field_count})"
        embed.add_field(name=fname, value=chunk, inline=False)


async def get_authoritative_guild_members(
    guild: discord.Guild,
) -> Tuple[Dict[int, discord.Member], bool, Optional[str]]:
    """
    Authoritatively enumerates all human guild members (B12-F09).
    Queries fetch_members and merges with guild.members cache, keyed by member.id.
    Returns (members_by_id, is_complete, failure_reason).
    """
    members_by_id: Dict[int, discord.Member] = {}
    for m in guild.members:
        if not m.bot:
            members_by_id[m.id] = m

    is_complete = True
    failure_reason = None

    try:
        client_intents = getattr(guild._state, "intents", None)
        has_member_intent = client_intents.members if client_intents else True
        if not has_member_intent and len(guild.members) < (guild.member_count or 0):
            is_complete = False
            failure_reason = "Server Members Intent is disabled; member roster cannot be fully verified."

        async for m in guild.fetch_members(limit=None):
            if not m.bot:
                members_by_id[m.id] = m
    except discord.Forbidden as f_err:
        is_complete = False
        failure_reason = f"Missing Server Members Intent to enumerate guild roster: {f_err}"
    except Exception as fetch_err:
        is_complete = False
        failure_reason = f"Discord API error during member enumeration: {fetch_err}"

    return members_by_id, is_complete, failure_reason


def resolve_piloted_attendance(
    candidate_missing: List[discord.Member],
    vc_members: Set[discord.Member],
    db_mappings: List[Dict[str, Any]],
    ign_map: Optional[dict] = None,
) -> PilotAuditResolution:
    """
    Authoritative-first multi-pass pilot matching (B12-F12).
    - Input ordering independence: sorts candidate_missing by member.id.
    - Pass 1: Authoritative DB mappings. Detect duplicate pilot-to-member and member-to-pilot conflicts.
      Reserve matched pilots so heuristic matching cannot steal them.
    - Pass 2: Known aliases and display name heuristics on remaining unmatched members and voice members.
      Considers all eligible candidates; detects ambiguity rather than guessing.
    - Ambiguous mappings are marked UNRESOLVED rather than MISSING or PRESENT.
    - truly_missing contains ONLY candidates confirmed to have no pilot in VC.
    """
    sorted_missing = sorted(list(candidate_missing), key=lambda m: getattr(m, "id", 0))
    vc_by_id = {v.id: v for v in vc_members if not getattr(v, "bot", False)}
    vc_member_list = sorted(list(vc_by_id.values()), key=lambda v: getattr(v, "id", 0))

    piloted_present: Dict[discord.Member, discord.Member] = {}
    reserved_pilot_ids: Set[int] = set()
    unresolved_conflicts: List[Dict[str, Any]] = []
    unresolved_member_ids: Set[int] = set()

    # Index DB mappings
    db_by_pilot: Dict[int, List[Dict[str, Any]]] = {}
    db_by_member: Dict[int, List[Dict[str, Any]]] = {}
    for row in db_mappings:
        p_uid = row.get("pilot_user_id")
        m_uid = row.get("member_user_id")
        if p_uid in vc_by_id:
            db_by_pilot.setdefault(p_uid, []).append(row)
        if m_uid:
            db_by_member.setdefault(m_uid, []).append(row)

    # -------------------------------------------------------------
    # Pass 1: Authoritative Database Mappings
    # -------------------------------------------------------------
    for m in sorted_missing:
        m_rows = [r for r in db_by_member.get(m.id, []) if r.get("pilot_user_id") in vc_by_id]
        m_cands = get_member_candidate_names(m, ign_map=ign_map)
        for row in db_mappings:
            if not row.get("member_user_id") and row.get("pilot_user_id") in vc_by_id:
                m_name = (row.get("member_name") or "").strip().lower()
                if m_name and m_name in m_cands:
                    if row not in m_rows:
                        m_rows.append(row)

        if not m_rows:
            continue

        distinct_pilots_in_vc = {r["pilot_user_id"] for r in m_rows if r.get("pilot_user_id") in vc_by_id}
        if len(distinct_pilots_in_vc) > 1:
            unresolved_member_ids.add(m.id)
            unresolved_conflicts.append({
                "member": m,
                "reason": f"Database maps member to multiple pilots currently in voice ({[vc_by_id[pid].display_name for pid in sorted(distinct_pilots_in_vc)]})",
                "pilot": None
            })
            for pid in distinct_pilots_in_vc:
                reserved_pilot_ids.add(pid)
            continue

        pilot_id = next(iter(distinct_pilots_in_vc))
        pilot_obj = vc_by_id[pilot_id]

        pilot_all_rows = db_by_pilot.get(pilot_id, [])
        if len(pilot_all_rows) > 1:
            unresolved_member_ids.add(m.id)
            all_target_names = [pr.get("member_name") or str(pr.get("member_user_id")) for pr in pilot_all_rows]
            unresolved_conflicts.append({
                "member": m,
                "reason": f"Pilot '{pilot_obj.display_name}' has duplicate database mappings ({all_target_names})",
                "pilot": pilot_obj
            })
            reserved_pilot_ids.add(pilot_id)
            continue

        piloted_present[m] = pilot_obj
        reserved_pilot_ids.add(pilot_id)

    # -------------------------------------------------------------
    # Pass 2: Known Aliases & Display Name Heuristics
    # -------------------------------------------------------------
    unmatched_missing = [m for m in sorted_missing if m not in piloted_present and m.id not in unresolved_member_ids]
    available_pilots = [v for v in vc_member_list if v.id not in reserved_pilot_ids]

    pilot_to_candidates: Dict[int, List[discord.Member]] = {}
    member_to_pilots: Dict[int, List[discord.Member]] = {}

    for p in available_pilots:
        p_uname = p.name.strip().lower()
        p_dname = clean_pilot_name(p.display_name).strip().lower()
        for m in unmatched_missing:
            m_cands = get_member_candidate_names(m, ign_map=ign_map)
            is_match = False

            for v_key in (p_uname, p_dname):
                if v_key in KNOWN_PILOT_ALIASES:
                    target_alias = KNOWN_PILOT_ALIASES[v_key].strip().lower()
                    if target_alias in m_cands:
                        is_match = True
                        break

            if not is_match:
                if check_is_pilot_for_member(p.display_name, m_cands) or check_is_pilot_for_member(p.name, m_cands):
                    is_match = True

            if is_match:
                pilot_to_candidates.setdefault(p.id, []).append(m)
                member_to_pilots.setdefault(m.id, []).append(p)

    for p in available_pilots:
        cands = pilot_to_candidates.get(p.id, [])
        if len(cands) > 1:
            for cand in cands:
                if cand.id not in unresolved_member_ids:
                    unresolved_member_ids.add(cand.id)
                    unresolved_conflicts.append({
                        "member": cand,
                        "reason": f"Ambiguous heuristic: Pilot '{p.display_name}' matches multiple missing members ({[c.display_name for c in cands]})",
                        "pilot": p
                    })
            reserved_pilot_ids.add(p.id)

    for m in unmatched_missing:
        if m.id in unresolved_member_ids:
            continue
        pilots = member_to_pilots.get(m.id, [])
        if len(pilots) > 1:
            unresolved_member_ids.add(m.id)
            unresolved_conflicts.append({
                "member": m,
                "reason": f"Ambiguous heuristic: Member matches multiple candidate pilots in voice ({[p.display_name for p in pilots]})",
                "pilot": None
            })
            continue
        if len(pilots) == 1:
            p = pilots[0]
            if p.id not in reserved_pilot_ids and len(pilot_to_candidates.get(p.id, [])) == 1:
                piloted_present[m] = p
                reserved_pilot_ids.add(p.id)

    # -------------------------------------------------------------
    # Pass 3: Truly Missing
    # -------------------------------------------------------------
    truly_missing = [m for m in sorted_missing if m not in piloted_present and m.id not in unresolved_member_ids]

    return PilotAuditResolution(
        piloted_present=piloted_present,
        truly_missing=truly_missing,
        unresolved_conflicts=unresolved_conflicts
    )


class CreatePresetModal(discord.ui.Modal, title="➕ Create New VC Preset"):
    preset_name = discord.ui.TextInput(
        label="Preset Name",
        placeholder="e.g. Main Raid, GvG War, Officer Meeting",
        required=True,
        max_length=50
    )

    def __init__(self, cog: "VCAuditCog", parent_view: Optional[EphemeralAutoCloseView] = None):
        super().__init__()
        self.cog = cog
        self.parent_view = parent_view

    async def on_submit(self, interaction: discord.Interaction):
        if self.parent_view:
            self.parent_view.on_modal_submit()
        name = self.preset_name.value.strip()
        if not name:
            await interaction.response.send_message("❌ Preset name cannot be empty.", ephemeral=True)
            return

        view = PresetSelectorConfigView(self.cog, name=name)
        view.interaction = interaction
        embed = view.build_setup_embed()
        await interaction.response.edit_message(embed=embed, view=view)


class EditPresetModal(discord.ui.Modal, title="✏️ Rename Preset"):
    new_name = discord.ui.TextInput(
        label="New Preset Name",
        placeholder="Enter updated name",
        required=True,
        max_length=50
    )

    def __init__(self, cog: "VCAuditCog", preset_id: int, current_channel_id: int, current_role_id: int, parent_view: Optional[EphemeralAutoCloseView] = None):
        super().__init__()
        self.cog = cog
        self.preset_id = preset_id
        self.channel_id = current_channel_id
        self.role_id = current_role_id
        self.parent_view = parent_view

    async def on_submit(self, interaction: discord.Interaction):
        if self.parent_view:
            self.parent_view.on_modal_submit()
        updated_name = self.new_name.value.strip()
        if not updated_name:
            await interaction.response.send_message("❌ Preset name cannot be empty.", ephemeral=True)
            return

        await asyncio.to_thread(database.update_vc_preset, self.preset_id, updated_name, self.channel_id, self.role_id)
        control_view = VCPresetControlView(self.cog, interaction.guild, active_preset_id=self.preset_id)
        control_view.interaction = interaction
        embed = await control_view.build_panel_embed()
        embed.set_footer(text=f"✅ Renamed preset to '{updated_name}'!")
        await interaction.response.edit_message(embed=embed, view=control_view)


class PresetSelectorConfigView(EphemeralAutoCloseView):
    def __init__(self, cog: "VCAuditCog", name: str, preset_id: Optional[int] = None):
        super().__init__(timeout=60)
        self.cog = cog
        self.preset_name = name
        self.preset_id = preset_id
        self.selected_channel_id: Optional[int] = None
        self.selected_role_id: Optional[int] = None

    def build_setup_embed(self, error_msg: Optional[str] = None) -> discord.Embed:
        vc_str = f"<#{self.selected_channel_id}>" if self.selected_channel_id else "*Not selected yet*"
        role_str = f"<@&{self.selected_role_id}>" if self.selected_role_id else "*Not selected yet*"
        
        desc = (
            f"Please select the **Voice Channel** and **Target Role** using the dropdowns below.\n\n"
            f"🔊 **Selected VC**: {vc_str}\n"
            f"🎭 **Selected Role**: {role_str}"
        )
        if error_msg:
            desc += f"\n\n⚠️ **{error_msg}**"

        return discord.Embed(
            title=f"⚙️ Setup Preset: **{self.preset_name}**",
            description=desc,
            color=discord.Color.blue()
        )

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        channel_types=[discord.ChannelType.voice, discord.ChannelType.stage_voice],
        placeholder="Select Voice Channel..."
    )
    async def select_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        if select.values:
            self.selected_channel_id = select.values[0].id
            embed = self.build_setup_embed()
            await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.select(
        cls=discord.ui.RoleSelect,
        placeholder="Select Target Role..."
    )
    async def select_role(self, interaction: discord.Interaction, select: discord.ui.RoleSelect):
        if select.values:
            self.selected_role_id = select.values[0].id
            embed = self.build_setup_embed()
            await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="💾 Save Preset", style=discord.ButtonStyle.success)
    async def save_preset(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.selected_channel_id or not self.selected_role_id:
            embed = self.build_setup_embed(error_msg="Please select BOTH a Voice Channel and a Role before saving.")
            await interaction.response.edit_message(embed=embed, view=self)
            return

        guild_id = interaction.guild_id or 0
        if self.preset_id:
            await asyncio.to_thread(database.update_vc_preset, self.preset_id, self.preset_name, self.selected_channel_id, self.selected_role_id)
            preset_id = self.preset_id
        else:
            preset_id = await asyncio.to_thread(database.create_vc_preset, guild_id, self.preset_name, self.selected_channel_id, self.selected_role_id)

        control_view = VCPresetControlView(self.cog, interaction.guild, active_preset_id=preset_id)
        control_view.interaction = interaction
        embed = await control_view.build_panel_embed()
        embed.set_footer(text=f"✅ Saved preset '{self.preset_name}'!")
        await interaction.response.edit_message(embed=embed, view=control_view)
        self.stop()


class ManagePresetView(EphemeralAutoCloseView):
    def __init__(self, cog: "VCAuditCog", preset: dict):
        super().__init__(timeout=60)
        self.cog = cog
        self.preset = preset

    @discord.ui.button(label="✏️ Rename Preset", style=discord.ButtonStyle.primary)
    async def rename_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        modal = EditPresetModal(self.cog, self.preset["id"], self.preset["channel_id"], self.preset["role_id"], parent_view=self)
        await self.on_modal_open(interaction, modal)

    @discord.ui.button(label="⚙️ Reassign Channel & Role", style=discord.ButtonStyle.secondary)
    async def reassign_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = PresetSelectorConfigView(self.cog, name=self.preset["name"], preset_id=self.preset["id"])
        view.interaction = interaction
        embed = view.build_setup_embed()
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="🗑️ Delete Preset", style=discord.ButtonStyle.danger)
    async def delete_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await asyncio.to_thread(database.delete_vc_preset, self.preset["id"])
        control_view = VCPresetControlView(self.cog, interaction.guild)
        control_view.interaction = interaction
        embed = await control_view.build_panel_embed()
        embed.set_footer(text=f"🗑️ Deleted preset '{self.preset['name']}'!")
        await interaction.response.edit_message(embed=embed, view=control_view)
        self.stop()

    @discord.ui.button(label="◀️ Back to Panel", style=discord.ButtonStyle.secondary)
    async def back_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        control_view = VCPresetControlView(self.cog, interaction.guild, active_preset_id=self.preset["id"])
        control_view.interaction = interaction
        embed = await control_view.build_panel_embed()
        await interaction.response.edit_message(embed=embed, view=control_view)
        self.stop()


class VCPresetDropdown(discord.ui.Select):
    def __init__(self, presets: List[dict], active_preset_id: Optional[int] = None):
        options = []
        for p in presets[:25]:
            label = f"{p['name']}"[:100]
            desc = f"VC: {p['channel_id']} | Role: {p['role_id']}"[:100]
            is_def = (p["id"] == active_preset_id)
            options.append(discord.SelectOption(label=label, value=str(p["id"]), description=desc, default=is_def))

        if not options:
            options.append(discord.SelectOption(label="No Presets Saved", value="none", description="Click ➕ New Preset below to create one."))

        super().__init__(placeholder="Select Audit Preset Profile...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "none":
            embed = interaction.message.embeds[0] if (interaction.message and interaction.message.embeds) else await self.view.build_panel_embed()
            embed.set_footer(text="ℹ️ No saved preset selected. Click ➕ New Preset below to create one.")
            await interaction.response.edit_message(embed=embed, view=self.view)
            return

        selected_id = int(self.values[0])
        view: VCPresetControlView = self.view
        target_preset = await asyncio.to_thread(database.get_vc_preset_by_id, selected_id)
        if not target_preset or target_preset.get("guild_id") != view.guild.id:
            await interaction.response.send_message("❌ Selected preset not found or belongs to another guild.", ephemeral=True)
            return

        # B12-F08: Revalidate Commander scope for selected preset
        authorized, reason, _, _ = view.validate_action_authorization(interaction, preset=target_preset)
        if not authorized:
            await interaction.response.send_message(reason, ephemeral=True)
            return

        # B12-F10: Preset State Isolation - invalidate previous audit results on preset switch
        view.active_preset_id = selected_id
        view.current_generation += 1
        view.active_audit_snapshot = None
        view.last_missing_members = []
        view.last_target_channel = None
        await view.update_panel(interaction)


class VCPresetControlView(EphemeralAutoCloseView):
    def __init__(
        self,
        cog: "VCAuditCog",
        guild: discord.Guild,
        active_preset_id: Optional[int] = None,
        return_to_admin: bool = False,
        interaction: Optional[discord.Interaction] = None,
    ):
        super().__init__(timeout=60, interaction=interaction)
        self.cog = cog
        self.guild = guild
        self.active_preset_id = active_preset_id
        self.return_to_admin = return_to_admin
        self.last_missing_members: List[discord.Member] = []
        self.last_target_channel: Optional[discord.VoiceChannel] = None
        self.message: Optional[discord.InteractionMessage] = None
        self.current_generation: int = 0
        self.active_audit_snapshot: Optional[VCAuditSnapshot] = None

        presets = database.get_vc_presets(guild.id)
        if interaction and not is_officer(interaction):
            # Non-officer Commander: filter presets to allowed Commander channels (B12-F08)
            presets = [p for p in presets if int(p.get("channel_id") or 0) in COMMANDER_VOICE_CHANNEL_IDS]

        if presets and not self.active_preset_id:
            self.active_preset_id = presets[0]["id"]

        self.dropdown = VCPresetDropdown(presets, self.active_preset_id)
        self.add_item(self.dropdown)

    async def _safe_edit_panel(self, interaction: discord.Interaction, embed: discord.Embed):
        """
        Safely updates the control panel message across both ephemeral interaction responses
        and ordinary bot-authored public channel messages without webhook mismatch errors.
        """
        if not interaction.response.is_done():
            try:
                await interaction.response.edit_message(embed=embed, view=self)
                return
            except Exception as err:
                logger.debug(f"interaction.response.edit_message failed: {err}")

        # 1. Try editing original interaction response (@original)
        try:
            if hasattr(interaction, "edit_original_response"):
                await interaction.edit_original_response(embed=embed, view=self)
                return
        except Exception as orig_err:
            logger.debug(f"interaction.edit_original_response failed: {orig_err}")

        # 2. Try editing ordinary bot message directly via message.edit
        if interaction.message and hasattr(interaction.message, "edit"):
            try:
                await interaction.message.edit(embed=embed, view=self)
                return
            except Exception as msg_err:
                logger.debug(f"interaction.message.edit failed: {msg_err}")

        # 3. Last fallback: followup.edit_message
        if hasattr(interaction, "followup") and hasattr(interaction.followup, "edit_message") and interaction.message:
            try:
                await interaction.followup.edit_message(message_id=interaction.message.id, embed=embed, view=self)
            except Exception as fu_err:
                logger.error(f"All panel edit attempts failed: {fu_err}")

    def validate_action_authorization(
        self,
        interaction: discord.Interaction,
        preset: Optional[dict] = None
    ) -> Tuple[bool, Optional[str], Optional[dict], Optional[discord.VoiceChannel]]:
        """
        Revalidates:
        1. Guild context matches view guild.
        2. Actor exists and is a Member.
        3. Preset exists in DB (or passed preset exists).
        4. Target voice channel exists.
        5. Actor is Officer/Admin or Commander scoped to target voice channel.
        """
        if not interaction.guild or interaction.guild.id != self.guild.id:
            return False, "❌ Permission denied: Guild context mismatch.", None, None

        target_preset = preset or self.get_current_preset()
        if not target_preset:
            return False, "❌ No active audit preset found.", None, None

        channel_id = int(target_preset.get("channel_id") or 0)
        channel = self.guild.get_channel(channel_id)
        if not channel or not isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            return False, f"❌ Target Voice Channel (ID: {channel_id}) not found in server.", None, None

        # Revalidate authorization at action boundary (B12-F08)
        authorized, reason = is_commander_or_officer(interaction, scope="voice", target_channel_id=channel.id)
        if not authorized:
            return False, reason, target_preset, channel

        return True, None, target_preset, channel

    def get_current_preset(self) -> Optional[dict]:
        presets = getattr(self, "presets", None)
        if presets is None:
            presets = database.get_vc_presets(self.guild.id)
            self.presets = presets
        if not presets:
            return None
        if self.active_preset_id:
            for p in presets:
                if p["id"] == self.active_preset_id:
                    return p
        return presets[0]

    async def build_panel_embed(self) -> discord.Embed:
        preset = self.get_current_preset()
        embed = discord.Embed(
            title="🔊 Voice Channel Attendance Audit Panel",
            color=discord.Color.blurple()
        )

        if not preset:
            embed.description = "⚠️ **No audit presets found.**\nClick **➕ New Preset** below to set up your first Voice Channel & Role preset!"
            return embed

        vc = self.guild.get_channel(int(preset["channel_id"]))
        role = self.guild.get_role(int(preset["role_id"]))

        vc_str = vc.mention if vc else f"`Unknown Channel ({preset['channel_id']})`"
        role_str = role.mention if role else f"`Unknown Role ({preset['role_id']})`"

        embed.description = (
            f"📌 **Active Preset**: **{preset['name']}**\n"
            f"🔊 **Target VC**: {vc_str}\n"
            f"🎭 **Target Role**: {role_str}\n\n"
            f"Select a preset from the dropdown menu or click a control button below."
        )
        return embed

    async def update_panel(self, interaction: discord.Interaction, embed: Optional[discord.Embed] = None):
        presets = await asyncio.to_thread(database.get_vc_presets, self.guild.id)
        self.presets = presets
        if not is_officer(interaction):
            presets = [p for p in presets if int(p.get("channel_id") or 0) in COMMANDER_VOICE_CHANNEL_IDS]

        self.remove_item(self.dropdown)
        self.dropdown = VCPresetDropdown(presets, self.active_preset_id)
        self.add_item(self.dropdown)

        if not embed:
            embed = await self.build_panel_embed()

        await self._safe_edit_panel(interaction, embed)

    @discord.ui.button(label="📊 Check Attendance", style=discord.ButtonStyle.primary, row=1)
    async def check_attendance(self, interaction: discord.Interaction, button: discord.ui.Button):
        # B12-F08: Authorize FIRST before deferral
        authorized, reason, preset, channel = self.validate_action_authorization(interaction)
        if not authorized:
            await interaction.response.send_message(reason, ephemeral=True)
            return

        # B12-F11: Defer immediately before slow enumeration & Discord API calls
        await interaction.response.defer()

        role = self.guild.get_role(int(preset["role_id"]))
        if not role:
            embed = interaction.message.embeds[0] if (interaction.message and interaction.message.embeds) else await self.build_panel_embed()
            embed.set_footer(text=f"❌ Target Role (ID: {preset['role_id']}) not found in server.")
            await self._safe_edit_panel(interaction, embed)
            return

        # B12-F10: Generation tracking
        self.current_generation += 1
        this_generation = self.current_generation

        # B12-F09: Authoritative Member Enumeration Completeness
        members_by_id, is_complete, failure_reason = await get_authoritative_guild_members(self.guild)

        if self.current_generation != this_generation:
            logger.info("Audit execution invalidated by concurrent preset switch.")
            return

        role_members = {m for m in members_by_id.values() if role in m.roles}
        vc_members = {m for m in channel.members if not m.bot}

        direct_present = role_members.intersection(vc_members)
        candidate_missing = [m for m in role_members if m not in vc_members]

        try:
            db_mappings = await asyncio.to_thread(_get_pilot_mappings_ssot, self.guild.id)
        except Exception as e:
            logger.warning(f"Error fetching pilot mappings: {e}")
            db_mappings = []

        try:
            ign_map = database.get_member_ign_map()
        except Exception as e:
            logger.warning(f"Error fetching IGN map: {e}")
            ign_map = {}

        # B12-F12: Deterministic Multi-Pass Pilot Resolution
        resolution = resolve_piloted_attendance(
            candidate_missing=candidate_missing,
            vc_members=vc_members,
            db_mappings=db_mappings,
            ign_map=ign_map
        )

        truly_missing = resolution.truly_missing
        piloted_present = resolution.piloted_present
        unresolved_conflicts = resolution.unresolved_conflicts

        if self.current_generation != this_generation:
            logger.info("Audit execution invalidated by concurrent preset switch before save.")
            return

        # B12-F10: Bind snapshot
        self.active_audit_snapshot = VCAuditSnapshot(
            guild_id=self.guild.id,
            preset_id=preset["id"],
            target_channel_id=channel.id,
            target_role_id=role.id,
            generation=this_generation,
            timestamp=discord.utils.utcnow(),
            truly_missing=list(truly_missing),
            piloted_present=dict(piloted_present),
            unresolved_conflicts=list(unresolved_conflicts),
            is_complete=is_complete
        )
        self.last_missing_members = list(truly_missing)
        self.last_target_channel = channel

        total = len(role_members)
        p_cnt = len(direct_present) + len(piloted_present)
        m_cnt = len(truly_missing)
        u_cnt = len(unresolved_conflicts)
        pct = round((p_cnt / total * 100), 1) if total > 0 else 0

        now_str = discord.utils.utcnow().strftime("%m/%d/%Y, %I:%M:%S %p")
        pilot_subtext = f" *(incl. {len(piloted_present)} pilot)*" if len(piloted_present) == 1 else (f" *(incl. {len(piloted_present)} pilots)*" if len(piloted_present) > 1 else "")

        desc_lines = [
            f"List of active members with target role and their voice status:\n",
            f"🔊 **Target VC**: {channel.mention}  |  🎭 **Target Role**: {role.mention}",
            f"👥 **Present**: `{p_cnt}/{total}` ({pct}%){pilot_subtext}  |  ❌ **Missing**: `{m_cnt}/{total}` ({round(100 - pct, 1)}%)"
        ]
        if u_cnt > 0:
            desc_lines.append(f"⚠️ **Unresolved Pilot Conflicts**: `{u_cnt}` (excluded from pings)")
        if not is_complete:
            desc_lines.insert(0, f"⚠️ **INCOMPLETE AUDIT WARNING**: {failure_reason}\n")

        embed = discord.Embed(
            title=f"Voice Channel Attendance Audit - {preset['name']}",
            color=discord.Color.orange() if not is_complete else (discord.Color.red() if (m_cnt > 0 or u_cnt > 0) else discord.Color.green()),
            description="\n".join(desc_lines)
        )

        if self.guild.icon:
            embed.set_thumbnail(url=self.guild.icon.url)
        embed.set_footer(text=f"Checked at {now_str} UTC")

        # 1. Members currently IN Voice (Direct + Piloted)
        all_present_items = []
        for m in direct_present:
            all_present_items.append((m.display_name.lower(), f"{m.display_name}"))
        for m, pilot in piloted_present.items():
            all_present_items.append((m.display_name.lower(), f"{m.display_name} *(✈️ Pilot: {pilot.display_name})*"))

        if all_present_items:
            all_present_items.sort(key=lambda x: x[0])
            p_lines = [f"{idx}. {item[1]}" for idx, item in enumerate(all_present_items, 1)]
            _add_chunked_fields(embed, f"✅ In Voice ({p_cnt})", p_lines)
        else:
            embed.add_field(name="✅ In Voice (0)", value="*None*", inline=False)

        # 2. Members NOT in Voice (Truly Missing only, Piloted and Unresolved members excluded)
        if truly_missing:
            sorted_missing = sorted(truly_missing, key=lambda x: x.display_name.lower())
            m_lines = [f"{idx}. {m.display_name}" for idx, m in enumerate(sorted_missing, 1)]
            _add_chunked_fields(embed, f"❌ Not in Voice ({m_cnt})", m_lines)
        else:
            embed.add_field(name="❌ Not in Voice (0)", value="🎉 *All members are connected to the voice channel!*", inline=False)

        # 3. Unresolved Pilot Conflicts
        if unresolved_conflicts:
            c_lines = []
            for idx, conf in enumerate(unresolved_conflicts, 1):
                mem = conf["member"]
                c_lines.append(f"{idx}. {mem.display_name} — *{conf['reason']}*")
            _add_chunked_fields(embed, f"⚠️ Unresolved Conflicts ({u_cnt})", c_lines)

        panel_embed = await self.build_panel_embed()
        channel_name = getattr(interaction.channel, "name", "channel")

        # B12-F09: Only post publicly if audit is complete and verified
        if is_complete and interaction.channel:
            try:
                await interaction.channel.send(embed=embed)
                panel_embed.set_footer(text=f"✅ VC Attendance list posted publicly to #{channel_name} at {now_str}")
            except Exception as send_err:
                panel_embed.set_footer(text=f"⚠️ Attendance evaluated, but public posting failed: {send_err}")
        else:
            try:
                if hasattr(interaction, "followup") and hasattr(interaction.followup, "send"):
                    await interaction.followup.send(embed=embed, ephemeral=True)
            except Exception as fup_err:
                logger.warning(f"Failed to send ephemeral incomplete audit warning: {fup_err}")
            panel_embed.set_footer(text=f"⚠️ Unverified audit displayed ephemerally. Public publication blocked.")

        await self.update_panel(interaction, embed=panel_embed)

    @discord.ui.button(label="🔔 Ping Missing", style=discord.ButtonStyle.secondary, row=1)
    async def ping_missing(self, interaction: discord.Interaction, button: discord.ui.Button):
        # B12-F08: Authorize FIRST before deferral
        authorized, reason, preset, channel = self.validate_action_authorization(interaction)
        if not authorized:
            await interaction.response.send_message(reason, ephemeral=True)
            return

        # B12-F11: Defer immediately before sending loop
        await interaction.response.defer()

        snapshot = self.active_audit_snapshot
        # B12-F10: Preset state isolation
        if not snapshot or snapshot.preset_id != preset["id"] or snapshot.target_channel_id != channel.id or snapshot.generation != self.current_generation:
            embed = interaction.message.embeds[0] if (interaction.message and interaction.message.embeds) else await self.build_panel_embed()
            embed.set_footer(text="ℹ️ No fresh audit found for this preset! Run 📊 Check Attendance first.")
            await self._safe_edit_panel(interaction, embed)
            return

        # B12-F09: Require complete/verified audit
        if not snapshot.is_complete:
            embed = interaction.message.embeds[0] if (interaction.message and interaction.message.embeds) else await self.build_panel_embed()
            embed.set_footer(text="⛔ Cannot ping missing members: Member audit is unverified or incomplete.")
            await self._safe_edit_panel(interaction, embed)
            return

        # Live presence revalidation
        current_vc_ids = {m.id for m in channel.members}
        still_missing = [m for m in snapshot.truly_missing if m.id not in current_vc_ids]

        if not still_missing:
            embed = interaction.message.embeds[0] if (interaction.message and interaction.message.embeds) else await self.build_panel_embed()
            embed.set_footer(text="🎉 All previously missing members have joined the voice channel!")
            await self._safe_edit_panel(interaction, embed)
            return

        vc_mention = channel.mention
        mentions = [m.mention for m in still_missing]
        success_count = 0
        send_error = None

        # Batch pings in chunks of 10 to avoid rate limits
        for i in range(0, len(mentions), 10):
            chunk_mentions = " ".join(mentions[i:i+10])
            msg = f"🔊 **Attention Missing Members**: Please join {vc_mention}!\n{chunk_mentions}"
            try:
                sent_msg = await interaction.channel.send(msg)
                success_count += len(mentions[i:i+10])
                try:
                    await sent_msg.delete(delay=60)
                except Exception:
                    pass
            except Exception as err:
                logger.error(f"Failed to send public missing ping: {err}")
                send_error = err
                break
            await asyncio.sleep(0.5)

        embed = interaction.message.embeds[0] if (interaction.message and interaction.message.embeds) else await self.build_panel_embed()
        if send_error:
            embed.set_footer(text=f"⚠️ Pinged {success_count}/{len(still_missing)} members (partial error: {send_error})")
        else:
            embed.set_footer(text=f"✅ Pinged {len(still_missing)} missing member(s)! (Ping auto-deletes in 1 min)")
        await self._safe_edit_panel(interaction, embed)

    @discord.ui.button(label="➕ New Preset", style=discord.ButtonStyle.success, row=2)
    async def new_preset(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_officer(interaction):
            await interaction.response.send_message("⛔ Only Officers/Admins can create presets.", ephemeral=True)
            return

        modal = CreatePresetModal(self.cog, parent_view=self)
        await self.on_modal_open(interaction, modal)

    @discord.ui.button(label="⚙️ Manage Preset", style=discord.ButtonStyle.secondary, row=2)
    async def manage_preset(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_officer(interaction):
            await interaction.response.send_message("⛔ Only Officers/Admins can manage presets.", ephemeral=True)
            return

        preset = self.get_current_preset()
        if not preset:
            await interaction.response.send_message("❌ No active preset to manage.", ephemeral=True)
            return

        view = ManagePresetView(self.cog, preset)
        view.interaction = interaction
        embed = discord.Embed(
            title=f"⚙️ Manage Preset: **{preset['name']}**",
            description="Choose an action below to **Rename**, **Reconfigure Channel & Role**, or **Delete** this preset profile.",
            color=discord.Color.dark_grey()
        )
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="✈️ Pilot Links", style=discord.ButtonStyle.secondary, row=2)
    async def pilot_links(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_officer(interaction):
            await interaction.response.send_message("⛔ Only Officers/Admins can manage pilot links.", ephemeral=True)
            return

        view = ManagePilotsView(self.cog, self.guild, origin_view=self)
        view.interaction = interaction
        embed = view.build_embed()
        await interaction.response.edit_message(embed=embed, view=view)


class AddPilotModal(discord.ui.Modal, title="✈️ Link Pilot to Member"):
    pilot_input = discord.ui.TextInput(
        label="Pilot (User ID, Mention, or Discord Name)",
        placeholder="e.g. PilotBob or 123456789012345678",
        required=True,
        max_length=100
    )
    member_input = discord.ui.TextInput(
        label="Member Being Piloted (User ID or Name)",
        placeholder="e.g. MissingAlex or 987654321098765432",
        required=True,
        max_length=100
    )

    def __init__(self, parent_view: "ManagePilotsView"):
        super().__init__()
        self.parent_view = parent_view

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()
        guild = interaction.guild
        p_raw = self.pilot_input.value.strip()
        m_raw = self.member_input.value.strip()

        def resolve_member(query: str) -> Optional[discord.Member]:
            clean_digits = re.sub(r"[<@!>]", "", query).strip()
            if clean_digits.isdigit():
                m = guild.get_member(int(clean_digits))
                if m:
                    return m
            q_lower = query.lower()
            for m in guild.members:
                if m.display_name.lower() == q_lower or m.name.lower() == q_lower:
                    return m
            for m in guild.members:
                if m.display_name.lower().startswith(q_lower) or m.name.lower().startswith(q_lower):
                    return m
            return None

        pilot_member = resolve_member(p_raw)
        target_member = resolve_member(m_raw)

        if not pilot_member:
            await interaction.followup.send(f"❌ Could not find pilot member: `{p_raw}`. Use their exact Discord name or ID.", ephemeral=True)
            return

        if not target_member:
            await interaction.followup.send(f"❌ Could not find target member: `{m_raw}`. Use their exact Discord name or ID.", ephemeral=True)
            return

        await asyncio.to_thread(
            supabase_service.upsert_member_pilot_in_supabase,
            pilot_member.id,
            pilot_member.display_name,
            target_member.id,
            created_by=str(interaction.user.id),
        )
        database.add_pilot_mapping(
            guild_id=guild.id,
            pilot_user_id=pilot_member.id,
            pilot_name=pilot_member.display_name,
            member_user_id=target_member.id,
            member_name=target_member.display_name
        )

        embed = self.parent_view.build_embed()
        self.parent_view.refresh_dropdown()
        await interaction.followup.edit_message(message_id=interaction.message.id, embed=embed, view=self.parent_view)


class RemovePilotSelect(discord.ui.Select):
    def __init__(self, mappings: List[Dict[str, Any]]):
        options = []
        for m in mappings[:25]:
            label = f"{m['pilot_name']} -> {m['member_name']}"[:100]
            options.append(discord.SelectOption(
                label=label,
                value=f"{m['pilot_user_id']}:{m['member_user_id']}",
                description=f"Unlink pilot {m['pilot_name']}"[:100],
                emoji="✈️"
            ))
        super().__init__(
            placeholder="🗑️ Select a pilot link to unlink...",
            min_values=1,
            max_values=1,
            options=options,
            row=0
        )

    async def callback(self, interaction: discord.Interaction):
        raw_val = self.values[0]
        if ":" in raw_val:
            p_str, m_str = raw_val.split(":", 1)
            pilot_id = int(p_str)
            member_id: Optional[int] = int(m_str)
        else:
            pilot_id = int(raw_val)
            member_id = None
        await asyncio.to_thread(supabase_service.remove_member_pilot_in_supabase, pilot_id, member_id)
        database.remove_pilot_mapping(interaction.guild.id, pilot_id, member_id)
        view: ManagePilotsView = self.view
        embed = view.build_embed()
        view.refresh_dropdown()
        await interaction.response.edit_message(embed=embed, view=view)


class ManagePilotsView(EphemeralAutoCloseView):
    def __init__(self, cog: "VCAuditCog", guild: discord.Guild, origin_view: "VCPresetControlView"):
        super().__init__(timeout=180.0)
        self.cog = cog
        self.guild = guild
        self.origin_view = origin_view
        self.refresh_dropdown()

    def refresh_dropdown(self):
        for item in list(self.children):
            if isinstance(item, RemovePilotSelect):
                self.remove_item(item)
        mappings = _get_pilot_mappings_ssot(self.guild.id)
        if mappings:
            self.add_item(RemovePilotSelect(mappings))

    def build_embed(self) -> discord.Embed:
        mappings = _get_pilot_mappings_ssot(self.guild.id)
        embed = discord.Embed(
            title="✈️ VC Pilot Attendance Registry",
            color=discord.Color.blue(),
            description=(
                "A linked pilot in voice can count toward attendance. Conflicting or unresolved links need review before pinging members.\n\n"

            )
        )
        if mappings:
            lines = []
            for idx, m in enumerate(mappings, 1):
                lines.append(f"`{idx}.` ✈️ <@{m['pilot_user_id']}> (`{m['pilot_name']}`) ➡️ 👤 <@{m['member_user_id']}> (`{m['member_name']}`)")
            embed.description += "\n".join(lines)
        else:
            embed.description += "*No pilot mappings currently registered.* Click **➕ Add Pilot** below to link one."

        embed.set_footer(text="Automatic nickname tags (e.g. 'Bob (Alex)', 'Alex (Pilot)') are also detected automatically.")
        return embed

    @discord.ui.button(label="➕ Add Pilot", style=discord.ButtonStyle.success, row=1)
    async def add_pilot_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_officer(interaction):
            await interaction.response.send_message("⛔ Only Officers/Admins can manage pilots.", ephemeral=True)
            return
        modal = AddPilotModal(parent_view=self)
        await interaction.response.send_modal(modal)

    @discord.ui.button(label="🔙 Back to Audit Panel", style=discord.ButtonStyle.secondary, row=1)
    async def back_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed = await self.origin_view.build_panel_embed()
        await interaction.response.edit_message(embed=embed, view=self.origin_view)


class VCAuditCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="vc", description="Spawn interactive Voice Channel Attendance Audit control panel")
    async def vc_cmd(self, interaction: discord.Interaction):
        if not interaction.guild:
            await interaction.response.send_message("❌ This command can only be used inside a Discord server.", ephemeral=True)
            return

        author = interaction.user
        caller_vc_id = author.voice.channel.id if (isinstance(author, discord.Member) and author.voice and author.voice.channel) else None
        check_id = caller_vc_id or interaction.channel_id
        authorized, reason = is_commander_or_officer(interaction, scope="voice", target_channel_id=check_id)
        if not authorized:
            await interaction.response.send_message(reason, ephemeral=True)
            return

        view = VCPresetControlView(self, interaction.guild, interaction=interaction)
        view.interaction = interaction
        embed = await view.build_panel_embed()
        
        # Respond ephemerally to keep channel clean, re-using 1 single message
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        await UserEphemeralManager.register(interaction.user.id, interaction.channel_id, interaction, view)

    @app_commands.command(
        name="rmove",
        description="Move all members with a specific role into your current voice channel"
    )
    @app_commands.describe(role="The role whose members will be moved into your current voice channel")
    async def rmove_cmd(self, interaction: discord.Interaction, role: discord.Role):
        if not interaction.guild:
            await interaction.response.send_message("❌ This command can only be used inside a Discord server.", ephemeral=True)
            return

        author = interaction.user
        if not isinstance(author, discord.Member) or not author.voice or not author.voice.channel:
            await interaction.response.send_message(
                "❌ **You must be connected to a voice channel to use `/rmove`.**",
                ephemeral=True
            )
            return

        target_vc = author.voice.channel
        authorized, reason = is_commander_or_officer(interaction, scope="voice", target_channel_id=target_vc.id)
        if not authorized:
            await interaction.response.send_message(reason, ephemeral=True)
            return

        bot_member = interaction.guild.me
        if not bot_member.guild_permissions.move_members:
            await interaction.response.send_message("❌ The bot lacks `Move Members` permission in this server.", ephemeral=True)
            return

        # Defer immediately to allow safe throttled execution without timing out
        await interaction.response.defer(ephemeral=True)

        role_members = [m for m in role.members if not m.bot]
        if not role_members:
            await interaction.followup.send(f"⚠️ No human members found with role {role.mention}.", ephemeral=True)
            return

        moved: List[str] = []
        already_in_vc: List[str] = []
        not_in_voice: List[str] = []
        failed: List[str] = []

        for m in role_members:
            if not m.voice or not m.voice.channel:
                not_in_voice.append(m.display_name)
            elif m.voice.channel.id == target_vc.id:
                already_in_vc.append(m.display_name)
            else:
                try:
                    await m.move_to(target_vc, reason=f"/rmove by {author.display_name} ({role.name})")
                    moved.append(m.display_name)
                    # Anti-rate-limit throttle
                    await asyncio.sleep(0.12)
                except discord.Forbidden:
                    failed.append(f"{m.display_name} (Role Hierarchy)")
                except Exception as e:
                    logger.warning(f"Failed to move {m.display_name}: {e}")
                    failed.append(f"{m.display_name} (Error)")

        embed = discord.Embed(
            title="🚀 Role Voice Move Complete",
            color=0x2ECC71 if (moved or already_in_vc) else 0xE74C3C,
            timestamp=discord.utils.utcnow()
        )
        embed.description = (
            f"**Destination**: 🔊 {target_vc.mention}\n"
            f"**Target Role**: 🏷️ {role.mention}\n"
            f"**Initiated by**: {author.mention}\n"
        )

        embed.add_field(
            name=f"✅ Moved to your VC ({len(moved)})",
            value=", ".join(moved[:25]) + (f" *+{len(moved)-25} more*" if len(moved) > 25 else "") if moved else "*None*",
            inline=False
        )

        if already_in_vc:
            embed.add_field(
                name=f"📍 Already in your VC ({len(already_in_vc)})",
                value=", ".join(already_in_vc[:20]) + (f" *+{len(already_in_vc)-20} more*" if len(already_in_vc) > 20 else ""),
                inline=False
            )

        if not_in_voice:
            embed.add_field(
                name=f"💤 Not in Voice ({len(not_in_voice)})",
                value=", ".join(not_in_voice[:20]) + (f" *+{len(not_in_voice)-20} more*" if len(not_in_voice) > 20 else ""),
                inline=False
            )

        if failed:
            embed.add_field(
                name=f"⛔ Failed ({len(failed)})",
                value=", ".join(failed),
                inline=False
            )

        embed.set_footer(text=f"Total {len(role_members)} members checked")
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(
        name="move",
        description="Move a player to your voice channel (or a specified channel)"
    )
    @app_commands.describe(
        member="The guild member / player to move",
        destination="Optional destination voice channel (defaults to your current voice channel)"
    )
    async def move_cmd(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        destination: Optional[Union[discord.VoiceChannel, discord.StageChannel]] = None
    ):
        if not interaction.guild:
            await interaction.response.send_message("❌ This command can only be used inside a Discord server.", ephemeral=True)
            return

        author = interaction.user
        target_vc = destination
        if not target_vc:
            if not isinstance(author, discord.Member) or not author.voice or not author.voice.channel:
                await interaction.response.send_message(
                    "❌ **You must be connected to a voice channel or specify a destination channel.**",
                    ephemeral=True
                )
                return
            target_vc = author.voice.channel

        authorized, reason = is_commander_or_officer(interaction, scope="voice", target_channel_id=target_vc.id)
        if not authorized:
            await interaction.response.send_message(reason, ephemeral=True)
            return

        bot_member = interaction.guild.me
        if not bot_member.guild_permissions.move_members:
            await interaction.response.send_message("❌ The bot lacks `Move Members` permission in this server.", ephemeral=True)
            return

        if not member.voice or not member.voice.channel:
            await interaction.response.send_message(
                f"⚠️ **{member.display_name}** is not currently connected to any voice channel.",
                ephemeral=True
            )
            return

        source_vc = member.voice.channel
        if source_vc.id == target_vc.id:
            await interaction.response.send_message(
                f"ℹ️ **{member.display_name}** is already in {target_vc.mention}.",
                ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)

        try:
            await member.move_to(target_vc, reason=f"/move by {author.display_name}")
        except discord.Forbidden:
            await interaction.followup.send(
                f"❌ Permission Denied: The bot cannot move **{member.display_name}** due to Discord role hierarchy or channel restrictions.",
                ephemeral=True
            )
            return
        except Exception as e:
            logger.warning(f"Failed to move {member.display_name}: {e}")
            await interaction.followup.send(
                f"❌ An error occurred while moving **{member.display_name}**: {e}",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="🚀 Player Moved Successfully",
            color=0x2ECC71,
            timestamp=discord.utils.utcnow()
        )
        embed.add_field(name="👤 Player", value=f"{member.mention} ({member.display_name})", inline=False)
        embed.add_field(name="🔊 From", value=source_vc.mention, inline=True)
        embed.add_field(name="🎯 To", value=target_vc.mention, inline=True)
        embed.add_field(name="👮 Initiated by", value=author.mention, inline=False)

        await interaction.followup.send(embed=embed, ephemeral=True)



async def setup(bot: commands.Bot):
    await bot.add_cog(VCAuditCog(bot))
