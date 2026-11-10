import re
import time
import logging
import asyncio
from typing import Optional, List, Dict
import discord
from discord import app_commands
from discord.ext import commands

import config
import database
from database import normalize_legacy_user_limit, validate_voice_user_limit
from services.discord_utils import EphemeralAutoCloseView, UserEphemeralManager, is_officer

logger = logging.getLogger("TempVoiceCog")

# In-memory rename cooldown tracker: channel_id -> list of timestamp floats
RENAME_COOLDOWNS: Dict[int, List[float]] = {}
# Concurrency lock to prevent double-spawning on rapid joins (legacy fallback)
VOICE_CREATE_LOCKS: Dict[int, asyncio.Lock] = {}
# Concurrency lock to serialize room ownership mutations per channel (B12-F02)
ROOM_MUTATION_LOCKS: Dict[int, asyncio.Lock] = {}
# Concurrency lock to serialize room spawning per (guild_id, user_id) (B12-F05)
USER_SPAWN_LOCKS: Dict[tuple[int, int], asyncio.Lock] = {}


def cleanup_room_state(channel_id: int) -> None:
    """Evicts in-memory locks and cooldowns for deleted temporary voice channels to prevent memory leaks."""
    ROOM_MUTATION_LOCKS.pop(channel_id, None)
    RENAME_COOLDOWNS.pop(channel_id, None)
    VOICE_CREATE_LOCKS.pop(channel_id, None)


def get_room_lock(channel_id: int) -> asyncio.Lock:
    if channel_id not in ROOM_MUTATION_LOCKS:
        ROOM_MUTATION_LOCKS[channel_id] = asyncio.Lock()
    return ROOM_MUTATION_LOCKS[channel_id]


def get_user_spawn_lock(guild_id: int, user_id: int) -> asyncio.Lock:
    key = (guild_id, user_id)
    if key not in USER_SPAWN_LOCKS:
        if len(USER_SPAWN_LOCKS) > 512:
            unlocked = [k for k, l in USER_SPAWN_LOCKS.items() if not l.locked()]
            for k in unlocked[:256]:
                USER_SPAWN_LOCKS.pop(k, None)
        USER_SPAWN_LOCKS[key] = asyncio.Lock()
    return USER_SPAWN_LOCKS[key]


async def revoke_temp_voice_owner_permissions(
    channel: discord.VoiceChannel,
    old_owner_id: int,
    guild: Optional[discord.Guild],
    reason: str = "TempVoice: Revoked prior owner overwrites"
) -> bool:
    """
    Safely revokes TempVoice ownership permissions from old_owner_id (B12-F02).
    Inspects existing overwrite:
    - Removes only TempVoice ownership permissions:
      manage_channels, move_members, mute_members, deafen_members, connect, view_channel.
    - Preserves any unrelated explicit permission overrides (e.g. speak, stream).
    - If no other explicit overrides remain, clears overwrite completely (overwrite=None).
    - Resolves member via guild.get_member, channel.overwrites key, or guild.fetch_member.
    Returns True if successfully revoked or no overwrite exists; False if API failed.
    """
    if not old_owner_id or not guild:
        return True

    old_owner_target = guild.get_member(old_owner_id)
    existing_ow = None

    # Check if target key exists in channel.overwrites
    for target_obj, ow in channel.overwrites.items():
        if getattr(target_obj, "id", None) == old_owner_id:
            old_owner_target = target_obj
            existing_ow = ow
            break

    if not old_owner_target:
        try:
            old_owner_target = await guild.fetch_member(old_owner_id)
        except (discord.NotFound, discord.HTTPException) as fetch_err:
            logger.info(f"Could not fetch former owner {old_owner_id} from guild: {fetch_err}")
            if not existing_ow:
                return True
            old_owner_target = discord.Object(id=old_owner_id)

    if existing_ow is None and old_owner_target:
        existing_ow = channel.overwrites.get(old_owner_target)

    if existing_ow is None:
        return True

    updated_ow = discord.PermissionOverwrite.from_pair(*existing_ow.pair())
    # Preflight A: Revoke granted ownership privileges, strictly preserving explicit denials (e.g. connect=False, view_channel=False)
    for perm_name in ("manage_channels", "move_members", "mute_members", "deafen_members", "connect", "view_channel"):
        if getattr(existing_ow, perm_name) is True:
            setattr(updated_ow, perm_name, None)

    try:
        if updated_ow.is_empty():
            await channel.set_permissions(old_owner_target, overwrite=None, reason=reason)
        else:
            await channel.set_permissions(old_owner_target, overwrite=updated_ow, reason=reason)
        return True
    except Exception as perm_err:
        logger.error(f"Failed to revoke owner permissions for {old_owner_id} in {channel.id}: {perm_err}")
        return False


def check_rename_cooldown(channel_id: int) -> Optional[int]:
    """
    Enforces Discord's rate limit of 2 renames per 10 minutes per channel.
    Returns seconds remaining if on cooldown, or None if allowed.
    """
    now = time.time()
    ten_mins_ago = now - 600
    timestamps = [t for t in RENAME_COOLDOWNS.get(channel_id, []) if t > ten_mins_ago]
    RENAME_COOLDOWNS[channel_id] = timestamps

    if len(timestamps) >= 2:
        oldest = timestamps[0]
        retry_after = int(600 - (now - oldest))
        return max(1, retry_after)
    return None


def record_rename(channel_id: int):
    now = time.time()
    if channel_id not in RENAME_COOLDOWNS:
        RENAME_COOLDOWNS[channel_id] = []
    RENAME_COOLDOWNS[channel_id].append(now)


def get_dashboard_url() -> str:
    """Returns the web dashboard base URL safely with env and config fallback."""
    if hasattr(config, "WEB_URL") and config.WEB_URL:
        return config.WEB_URL
    host = getattr(config, "WEB_HOST", "localhost")
    port = getattr(config, "WEB_PORT", 8000)
    if host in ("0.0.0.0", "", "localhost", "127.0.0.1"):
        return f"http://localhost:{port}"
    return f"http://{host}:{port}"


# =========================================================================
# 📝 Interactive Modals (Rename, Limit, Personal Presets)
# =========================================================================

class RenameVoiceModal(discord.ui.Modal, title="🔊 LUNARIS Voice • Room Name"):
    channel_name = discord.ui.TextInput(
        label="What would you like to call your room?",
        placeholder="e.g. ⚔️ Party Squad, 🎮 Chill Lounge",
        required=True,
        max_length=100
    )

    def __init__(self, channel: discord.VoiceChannel, message: Optional[discord.Message] = None):
        super().__init__()
        self.channel = channel
        self.message = message

    async def on_submit(self, interaction: discord.Interaction):
        cooldown = check_rename_cooldown(self.channel.id)
        if cooldown:
            await interaction.response.send_message(
                f"Room rename cooldown: try again in {cooldown} seconds.",
                ephemeral=True
            )
            return

        new_name = self.channel_name.value.strip()
        if not new_name:
            await interaction.response.send_message("❌ Channel name cannot be empty.", ephemeral=True)
            return

        # B12-F11: Prompt acknowledgement before multi-call channel edits
        await interaction.response.defer(ephemeral=True)
        try:
            await self.channel.edit(name=new_name, reason=f"TempVoice: Renamed by {interaction.user.name}")
            record_rename(self.channel.id)
            if self.message:
                try:
                    await self.message.edit(view=TempVoiceControlView(self.channel.id))
                except Exception:
                    pass
            await interaction.followup.send(f"✅ Renamed channel to **`{new_name}`**!", ephemeral=True)
        except Exception as e:
            logger.error(f"Error renaming voice channel {self.channel.id}: {e}")
            await interaction.followup.send(f"❌ Failed to rename channel: {e}", ephemeral=True)


class UserLimitModal(discord.ui.Modal, title="👥 LUNARIS Voice • Member Limit"):
    limit_input = discord.ui.TextInput(
        label="How many members can join your room?",
        placeholder="Type 0 for Unlimited, or 2 to 99",
        required=True,
        max_length=3
    )

    def __init__(self, channel: discord.VoiceChannel, message: Optional[discord.Message] = None):
        super().__init__()
        self.channel = channel
        self.message = message

    async def on_submit(self, interaction: discord.Interaction):
        val = self.limit_input.value.strip()
        # B12-F06: Actionable validation error on invalid input
        if not val.isdigit():
            await interaction.response.send_message("❌ Please enter a valid number between 0 and 99.", ephemeral=True)
            return

        limit_num = int(val)
        if limit_num < 0 or limit_num > 99:
            await interaction.response.send_message("❌ Limit must be between 0 and 99 (0 for unlimited).", ephemeral=True)
            return

        # B12-F11: Prompt acknowledgement before multi-call channel edits
        await interaction.response.defer(ephemeral=True)
        try:
            await self.channel.edit(user_limit=limit_num, reason=f"TempVoice: Limit set by {interaction.user.name}")
            limit_str = "Unlimited" if limit_num == 0 else f"{limit_num} members"
            if self.message:
                try:
                    await self.message.edit(view=TempVoiceControlView(self.channel.id))
                except Exception:
                    pass
            await interaction.followup.send(f"✅ Set channel limit to **`{limit_str}`**!", ephemeral=True)
        except Exception as e:
            logger.error(f"Error setting limit for voice channel {self.channel.id}: {e}")
            await interaction.followup.send(f"❌ Failed to set user limit: {e}", ephemeral=True)


class UserPresetModal(discord.ui.Modal, title="⚙️ LUNARIS Voice • My Defaults"):
    custom_template = discord.ui.TextInput(
        label="What is your default room name template?",
        placeholder="e.g. ⚔️ {ign}'s Squad, 🎮 {name}'s Lounge",
        required=False,
        max_length=80
    )
    default_limit = discord.ui.TextInput(
        label="Default Max Capacity (0 for Unlimited)",
        placeholder="e.g. 5, 10, 0",
        required=False,
        max_length=3,
        default="0"
    )
    default_privacy = discord.ui.TextInput(
        label="Default Privacy (open, locked, hidden)",
        placeholder="open / locked / hidden",
        required=False,
        max_length=10,
        default="open"
    )

    def __init__(
        self,
        message: Optional[discord.Message] = None,
        parent_view: Optional[EphemeralAutoCloseView] = None,
        channel_id: int = 0,
    ):
        super().__init__()
        self.message = message
        self.parent_view = parent_view
        self.channel_id = channel_id

    async def on_submit(self, interaction: discord.Interaction):
        if self.parent_view:
            self.parent_view.on_modal_submit(interaction)
        template_val = self.custom_template.value.strip()
        limit_str = self.default_limit.value.strip() or "0"
        privacy_val = self.default_privacy.value.strip().lower()

        # B12-F06: Actionable validation error on invalid input
        if not limit_str.isdigit():
            await interaction.response.send_message("❌ Default capacity limit must be a number between 0 and 99.", ephemeral=True)
            return

        limit_num = int(limit_str)
        if limit_num < 0 or limit_num > 99:
            await interaction.response.send_message("❌ Default capacity limit must be between 0 and 99 (0 for unlimited).", ephemeral=True)
            return

        if privacy_val not in ("open", "locked", "hidden"):
            privacy_val = "open"

        database.save_user_voice_preset(
            user_id=interaction.user.id,
            custom_template=template_val,
            default_limit=limit_num,
            default_privacy=privacy_val
        )

        if self.message and self.channel_id:
            try:
                await self.message.edit(view=TempVoiceControlView(self.channel_id))
            except Exception:
                pass

        preview_template = template_val or "Default"
        await interaction.response.send_message(
            f"✅ **Saved Personal Voice Presets!**\n"
            f"• **Template**: `{preview_template}`\n"
            f"• **Default Limit**: `{'Unlimited' if limit_num == 0 else limit_num}`\n"
            f"• **Default Privacy**: `{privacy_val.capitalize()}`\n\n"
            f"Your next temporary voice room will automatically use these settings!",
            ephemeral=True
        )


# =========================================================================
# 👥 Member Interaction Select Views (Kick, Ban, Trust, Transfer)
# =========================================================================

class PaginatedMemberActionView(EphemeralAutoCloseView):
    """
    Paginated select view supporting arbitrarily large member counts (B12-F07).
    Safely presents 25 options per page with Previous / Next navigation controls.
    """
    PAGE_SIZE = 25

    def __init__(
        self,
        channel: discord.VoiceChannel,
        actor_id: int,
        action_name: str,
        placeholder: str,
        eligible_members: list,
        page: int = 0
    ):
        super().__init__(timeout=60)
        self.channel = channel
        self.actor_id = actor_id
        self.action_name = action_name
        self.base_placeholder = placeholder
        self.eligible_members = eligible_members
        self.page = page
        self._build_components()

    def _build_components(self):
        self.clear_items()
        total_members = len(self.eligible_members)
        total_pages = max(1, (total_members + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        self.page = max(0, min(self.page, total_pages - 1))

        start_idx = self.page * self.PAGE_SIZE
        end_idx = start_idx + self.PAGE_SIZE
        page_members = self.eligible_members[start_idx:end_idx]

        options = []
        for m in page_members:
            options.append(discord.SelectOption(
                label=m.display_name[:50],
                value=str(m.id),
                description=f"@{m.name}"[:50]
            ))

        if not options:
            options.append(discord.SelectOption(label="No other members in voice", value="none"))

        placeholder = self.base_placeholder
        if total_pages > 1:
            placeholder = f"{self.base_placeholder} (Page {self.page + 1}/{total_pages})"

        select = discord.ui.Select(
            placeholder=placeholder[:100],
            options=options,
            row=0
        )
        select.callback = self.select_callback
        self.add_item(select)

        if total_pages > 1:
            prev_btn = discord.ui.Button(
                label="◀️ Previous",
                style=discord.ButtonStyle.secondary,
                disabled=(self.page == 0),
                row=1
            )
            prev_btn.callback = self.prev_callback
            self.add_item(prev_btn)

            indicator_btn = discord.ui.Button(
                label=f"Page {self.page + 1}/{total_pages} ({total_members} members)",
                style=discord.ButtonStyle.secondary,
                disabled=True,
                row=1
            )
            self.add_item(indicator_btn)

            next_btn = discord.ui.Button(
                label="Next ▶️",
                style=discord.ButtonStyle.secondary,
                disabled=(self.page >= total_pages - 1),
                row=1
            )
            next_btn.callback = self.next_callback
            self.add_item(next_btn)

    async def prev_callback(self, interaction: discord.Interaction):
        if self.page > 0:
            self.page -= 1
            self._build_components()
            await interaction.response.edit_message(view=self)
        else:
            await interaction.response.defer()

    async def next_callback(self, interaction: discord.Interaction):
        total_pages = max(1, (len(self.eligible_members) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        if self.page < total_pages - 1:
            self.page += 1
            self._build_components()
            await interaction.response.edit_message(view=self)
        else:
            await interaction.response.defer()

    async def select_callback(self, interaction: discord.Interaction):
        raise NotImplementedError


class TransferOwnerSelectView(PaginatedMemberActionView):
    def __init__(self, channel: discord.VoiceChannel, current_owner_id: int):
        self.current_owner_id = current_owner_id
        # B12-F07: Sort and preserve all eligible members for paginated select
        eligible = [m for m in channel.members if m.id != current_owner_id and not m.bot]
        super().__init__(
            channel=channel,
            actor_id=current_owner_id,
            action_name="transfer",
            placeholder="Select member to transfer ownership to...",
            eligible_members=eligible
        )

    async def select_callback(self, interaction: discord.Interaction):
        val = interaction.data["values"][0]
        if val == "none":
            await interaction.response.edit_message(content="❌ No other members are in this voice channel.", view=None)
            return

        # B12-F11: Prompt acknowledgement before multi-call channel edits
        await interaction.response.defer()

        target_id = int(val)
        async with get_room_lock(self.channel.id):
            # 1. Revalidate channel and room tracking (B12-F01, B12-F02)
            ch_data = database.get_active_temp_channel(self.channel.id)
            if not ch_data:
                await interaction.edit_original_response(content="❌ Channel is no longer a managed temporary voice channel.", view=None)
                return

            # 2. Revalidate actor authority (current owner or officer)
            is_owner = (ch_data.get("owner_id") == interaction.user.id)
            is_adm = is_officer(interaction)
            if not (is_owner or is_adm):
                await interaction.edit_original_response(content="❌ You are no longer authorized to transfer ownership.", view=None)
                return

            # 3. Revalidate target presence in this exact room
            target = interaction.guild.get_member(target_id) if interaction.guild else None
            if not target or target not in self.channel.members:
                await interaction.edit_original_response(content="❌ Target member is no longer in this voice channel.", view=None)
                return

            if not target.voice or not target.voice.channel or target.voice.channel.id != self.channel.id:
                await interaction.edit_original_response(content="❌ Target member is no longer connected to this voice channel.", view=None)
                return

            actual_old_owner_id = ch_data.get("owner_id")
            if target_id == actual_old_owner_id:
                await interaction.edit_original_response(content="ℹ️ Target member is already the owner of this channel.", view=None)
                return

            # 4. Grant new owner permissions
            try:
                await self.channel.set_permissions(
                    target,
                    connect=True,
                    view_channel=True,
                    move_members=True,
                    mute_members=True,
                    deafen_members=True,
                    manage_channels=True,
                    reason=f"TempVoice: Ownership transferred to {target.name} by {interaction.user.name}"
                )
            except Exception as grant_err:
                logger.error(f"Failed to grant permissions to new owner {target_id}: {grant_err}")
                await interaction.edit_original_response(content=f"❌ Failed to transfer ownership: {grant_err}", view=None)
                return

            # 5. Revoke old owner permissions safely (B12-F02)
            revocation_ok = True
            if actual_old_owner_id and actual_old_owner_id != target_id:
                revocation_ok = await revoke_temp_voice_owner_permissions(
                    self.channel,
                    actual_old_owner_id,
                    interaction.guild,
                    reason="TempVoice: Revoked prior owner overwrites on transfer"
                )

            if not revocation_ok:
                logger.critical(
                    f"OPERATOR INTERVENTION REQUIRED: Failed to revoke former owner {actual_old_owner_id} "
                    f"permissions in channel {self.channel.id} during transfer to {target_id}. Rolling back."
                )
                try:
                    await revoke_temp_voice_owner_permissions(
                        self.channel,
                        target_id,
                        interaction.guild,
                        reason="TempVoice: Rollback new owner permissions after failed prior owner revocation"
                    )
                except Exception:
                    pass
                await interaction.edit_original_response(
                    content="❌ Transfer failed: could not safely revoke previous owner permissions. State rolled back.",
                    view=None
                )
                return

            # 6. Update SQLite
            db_ok = database.update_active_temp_channel_owner(self.channel.id, target_id)
            if not db_ok:
                logger.critical(
                    f"OPERATOR INTERVENTION REQUIRED: Database update failed for channel {self.channel.id} "
                    f"after granting Discord permissions to {target_id}. Reconciling Discord permissions."
                )
                try:
                    await revoke_temp_voice_owner_permissions(
                        self.channel,
                        target_id,
                        interaction.guild,
                        reason="TempVoice: Rollback new owner permissions after DB update failure"
                    )
                except Exception:
                    pass
                await interaction.edit_original_response(
                    content="❌ Transfer failed: database could not be updated. Permissions rolled back.",
                    view=None
                )
                return

            await interaction.edit_original_response(
                content=f"👑 **Ownership Transferred**: {target.mention} is now the owner of {self.channel.mention}!",
                view=None
            )


class KickMemberSelectView(PaginatedMemberActionView):
    def __init__(self, channel: discord.VoiceChannel, owner_id: int):
        self.owner_id = owner_id
        eligible = [m for m in channel.members if m.id != owner_id and not m.bot]
        super().__init__(
            channel=channel,
            actor_id=owner_id,
            action_name="kick",
            placeholder="Select member to disconnect from voice...",
            eligible_members=eligible
        )

    async def select_callback(self, interaction: discord.Interaction):
        val = interaction.data["values"][0]
        if val == "none":
            await interaction.response.edit_message(content="❌ No other members are in this voice channel.", view=None)
            return

        # B12-F11: Prompt acknowledgement before multi-call channel edits
        await interaction.response.defer()

        target_id = int(val)
        # 1. Revalidate room tracking (B12-F03)
        ch_data = database.get_active_temp_channel(self.channel.id)
        if not ch_data:
            await interaction.edit_original_response(
                content="❌ Channel is no longer a managed temporary voice channel.",
                view=None
            )
            return

        # 2. Revalidate actor authority (current room owner or officer)
        is_current_owner = (ch_data.get("owner_id") == interaction.user.id)
        is_officer_user = is_officer(interaction)
        if not (is_current_owner or is_officer_user):
            await interaction.edit_original_response(
                content="❌ You are no longer authorized to kick members from this room.",
                view=None
            )
            return

        # 3. Locate target member
        target = interaction.guild.get_member(target_id) if interaction.guild else None
        if not target:
            await interaction.edit_original_response(content="❌ Member not found in server.", view=None)
            return

        # 4. Critical check (B12-F03): Target voice state must match THIS exact managed channel
        if not target.voice or not target.voice.channel or target.voice.channel.id != self.channel.id:
            await interaction.edit_original_response(
                content=f"❌ {target.mention} is no longer in this voice channel.",
                view=None
            )
            return

        # 5. Target presence in channel.members
        if target not in self.channel.members:
            await interaction.edit_original_response(
                content=f"❌ {target.mention} is no longer in this voice channel.",
                view=None
            )
            return

        # 6. Cannot kick room owner
        if target.id == ch_data.get("owner_id"):
            await interaction.edit_original_response(
                content="❌ Cannot kick the channel owner.",
                view=None
            )
            return

        # Disconnect target
        try:
            await target.move_to(None, reason=f"TempVoice: Disconnected by room manager {interaction.user.name}")
            await interaction.edit_original_response(
                content=f"👢 **Disconnected**: {target.mention} has been removed from the channel.",
                view=None
            )
        except Exception as e:
            logger.error(f"Error disconnecting member {target_id} from {self.channel.id}: {e}")
            await interaction.edit_original_response(content=f"❌ Failed to disconnect member: {e}", view=None)


class BanMemberSelectView(PaginatedMemberActionView):
    def __init__(self, channel: discord.VoiceChannel, owner_id: int):
        self.owner_id = owner_id
        eligible = [m for m in channel.members if m.id != owner_id and not m.bot]
        super().__init__(
            channel=channel,
            actor_id=owner_id,
            action_name="ban",
            placeholder="Select member to ban from this channel...",
            eligible_members=eligible
        )

    async def select_callback(self, interaction: discord.Interaction):
        val = interaction.data["values"][0]
        if val == "none":
            await interaction.response.edit_message(content="❌ No other members are in this voice channel.", view=None)
            return

        # B12-F11: Prompt acknowledgement before multi-call channel edits
        await interaction.response.defer()

        target_id = int(val)
        ch_data = database.get_active_temp_channel(self.channel.id)
        if not ch_data:
            await interaction.edit_original_response(
                content="❌ Channel is no longer a managed temporary voice channel.",
                view=None
            )
            return

        is_current_owner = (ch_data.get("owner_id") == interaction.user.id)
        is_officer_user = is_officer(interaction)
        if not (is_current_owner or is_officer_user):
            await interaction.edit_original_response(
                content="❌ You are no longer authorized to ban members from this room.",
                view=None
            )
            return

        target = interaction.guild.get_member(target_id) if interaction.guild else None
        if not target:
            await interaction.edit_original_response(content="❌ Member not found in server.", view=None)
            return

        if target.id == ch_data.get("owner_id"):
            await interaction.edit_original_response(
                content="❌ Cannot ban the channel owner.",
                view=None
            )
            return

        try:
            # Deny connect permission on this specific channel
            await self.channel.set_permissions(target, connect=False, reason=f"TempVoice: Banned by room manager {interaction.user.name}")
            # If they are currently in the channel, disconnect them
            if target.voice and target.voice.channel and target.voice.channel.id == self.channel.id:
                try:
                    await target.move_to(None, reason="TempVoice: Banned from room")
                except Exception:
                    pass
            await interaction.edit_original_response(content=f"🛑 **Banned**: {target.mention} has been banned from connecting to {self.channel.mention}!", view=None)
        except Exception as e:
            logger.error(f"Error banning member {target_id} from {self.channel.id}: {e}")
            await interaction.edit_original_response(content=f"❌ Failed to ban member: {e}", view=None)


class TrustMemberView(EphemeralAutoCloseView):
    def __init__(self, channel: discord.VoiceChannel):
        super().__init__(timeout=60)
        self.channel = channel

    @discord.ui.select(
        cls=discord.ui.UserSelect,
        placeholder="Select friend to permit into this channel...",
        min_values=1,
        max_values=1
    )
    async def select_user(self, interaction: discord.Interaction, select: discord.ui.UserSelect):
        target_user = select.values[0]
        if not target_user:
            await interaction.response.edit_message(content="❌ No user selected.", view=None)
            return

        try:
            await self.channel.set_permissions(
                target_user,
                connect=True,
                view_channel=True,
                reason=f"TempVoice: Permitted by room owner {interaction.user.name}"
            )
            await interaction.response.edit_message(content=f"✅ **Permitted**: {target_user.mention} can now join {self.channel.mention} even if locked or hidden!", view=None)
        except Exception as e:
            logger.error(f"Error trusting member {target_user.id} in {self.channel.id}: {e}")
            await interaction.response.edit_message(content=f"❌ Failed to permit user: {e}", view=None)


# =========================================================================
# 🎮 VoiceMaster In-Channel Control Panel View
# =========================================================================

class TempVoiceControlView(discord.ui.View):
    def __init__(self, channel_id: int):
        super().__init__(timeout=None)
        self.channel_id = channel_id

        # Row 0: Channel Settings Dropdown
        settings_options = [
            discord.SelectOption(label="✏️ Rename Channel", value="rename", description="Change the name of your voice channel"),
            discord.SelectOption(label="👥 Set User Limit", value="limit", description="Set maximum allowed members (0-99)"),
            discord.SelectOption(label="🔒 Lock Channel", value="lock", description="Prevent other users from joining"),
            discord.SelectOption(label="🔓 Unlock Channel", value="unlock", description="Allow anyone to join your channel"),
            discord.SelectOption(label="👁️ Hide Channel", value="hide", description="Make your channel invisible to others"),
            discord.SelectOption(label="👁️‍🗨️ Unhide Channel", value="unhide", description="Make your channel visible to everyone"),
            discord.SelectOption(label="👑 Transfer Ownership", value="transfer", description="Pass channel owner privileges to someone else"),
            discord.SelectOption(label="👑 Claim Ownership", value="claim", description="Claim ownership if creator is no longer in voice"),
            discord.SelectOption(label="⚙️ Set My Defaults", value="customize", description="Save personal room presets for future channels")
        ]
        settings_select = discord.ui.Select(
            placeholder="⚙️ Change Channel Settings...",
            options=settings_options,
            custom_id=f"tv_settings_{channel_id}",
            row=0
        )
        settings_select.callback = self.settings_callback
        self.add_item(settings_select)

        # Row 1: Channel Permissions Dropdown
        perms_options = [
            discord.SelectOption(label="➕ Permit Member", value="trust", description="Grant access to a specific friend"),
            discord.SelectOption(label="🚫 Disconnect / Kick Member", value="kick", description="Disconnect someone from your channel"),
            discord.SelectOption(label="🛑 Ban Member", value="ban", description="Block someone from rejoining your room")
        ]
        perms_select = discord.ui.Select(
            placeholder="🛡️ Change Channel Permissions...",
            options=perms_options,
            custom_id=f"tv_perms_{channel_id}",
            row=1
        )
        perms_select.callback = self.perms_callback
        self.add_item(perms_select)

        # Row 2: Action Buttons
        load_btn = discord.ui.Button(
            label="⚙️ Load Settings",
            style=discord.ButtonStyle.primary,
            custom_id=f"tv_load_{channel_id}",
            row=2
        )
        load_btn.callback = self.load_settings_callback
        self.add_item(load_btn)

    def get_channel_and_validate(self, interaction: discord.Interaction) -> tuple[Optional[discord.VoiceChannel], Optional[dict], bool]:
        """
        Validates interaction user against active channel data.
        B12-F01: Removed unsafe fallback to interaction.user.voice.channel.
        Fails closed if channel is not a tracked temporary room.
        """
        guild = interaction.guild
        if not guild:
            return None, None, False

        channel = guild.get_channel(self.channel_id)
        if not channel or not isinstance(channel, discord.VoiceChannel):
            return None, None, False

        ch_data = database.get_active_temp_channel(channel.id)
        if not ch_data:
            return channel, None, False

        is_owner = bool(ch_data and ch_data.get("owner_id") == interaction.user.id)
        is_admin_or_officer = is_officer(interaction)

        return channel, ch_data, (is_owner or is_admin_or_officer)

    async def settings_callback(self, interaction: discord.Interaction):
        channel, ch_data, has_auth = self.get_channel_and_validate(interaction)
        if not channel:
            await interaction.response.send_message("❌ Temporary voice channel not found.", ephemeral=True)
            return

        action = interaction.data["values"][0]

        # Handle 'claim' action separately (B12-F01, B12-F02, B12-F11)
        if action == "claim":
            # 1. Reject if channel is not an active managed temp room (B12-F01)
            if not ch_data:
                await interaction.response.send_message(
                    "❌ This channel is not an active temporary voice channel.",
                    ephemeral=True
                )
                return

            # 2. Reject if channel is a generator hub channel (B12-F01)
            hub_check = database.get_temp_voice_hub_by_channel(channel.id)
            if hub_check:
                await interaction.response.send_message(
                    "❌ Generator hub channels cannot be claimed.",
                    ephemeral=True
                )
                return

            # 3. Reject if claimant is not currently inside this exact voice channel (B12-F01)
            if interaction.user not in channel.members:
                await interaction.response.send_message(
                    "❌ You must be connected to this temporary voice channel to claim ownership.",
                    ephemeral=True
                )
                return

            # 4. Check if current owner is still present (B12-F01)
            owner_id = ch_data.get("owner_id", 0)
            is_owner_present = any(m.id == owner_id for m in channel.members)
            if is_owner_present and owner_id != interaction.user.id:
                await interaction.response.send_message(
                    "❌ The channel owner is still connected to this room.",
                    ephemeral=True
                )
                return

            if owner_id == interaction.user.id:
                await interaction.response.send_message(
                    "ℹ️ You are already the owner of this channel.",
                    ephemeral=True
                )
                return

            # B12-F11: Prompt acknowledgement before multi-call channel edits (public claim announcement)
            await interaction.response.defer(ephemeral=False)

            async with get_room_lock(channel.id):
                # Revalidate inside room lock
                ch_data_fresh = database.get_active_temp_channel(channel.id)
                if not ch_data_fresh:
                    await interaction.followup.send(
                        "❌ Channel is no longer a managed temporary voice channel.",
                        ephemeral=True
                    )
                    return

                current_owner_id = ch_data_fresh.get("owner_id", 0)
                if any(m.id == current_owner_id for m in channel.members) and current_owner_id != interaction.user.id:
                    await interaction.followup.send(
                        "❌ The channel owner has reconnected to this room.",
                        ephemeral=True
                    )
                    return

                if interaction.user not in channel.members:
                    await interaction.followup.send(
                        "❌ You are no longer in this voice channel.",
                        ephemeral=True
                    )
                    return

                # B12-F02: Revoke old owner overwrite safely
                if current_owner_id and current_owner_id != interaction.user.id:
                    revocation_ok = await revoke_temp_voice_owner_permissions(
                        channel,
                        current_owner_id,
                        interaction.guild,
                        reason="TempVoice: Revoked prior owner overwrites on claim"
                    )
                    if not revocation_ok:
                        logger.critical(
                            f"OPERATOR INTERVENTION REQUIRED: Failed to revoke former owner {current_owner_id} "
                            f"permissions in channel {channel.id} during claim by {interaction.user.id}."
                        )
                        await interaction.followup.send(
                            "❌ Failed to claim ownership: could not safely revoke former owner permissions.",
                            ephemeral=True
                        )
                        return

                # Grant claimant new owner permissions
                try:
                    await channel.set_permissions(
                        interaction.user,
                        connect=True,
                        view_channel=True,
                        move_members=True,
                        mute_members=True,
                        deafen_members=True,
                        manage_channels=True,
                        reason=f"TempVoice: Ownership claimed by {interaction.user.name}"
                    )
                except Exception as grant_err:
                    logger.error(f"Failed to grant permissions to claimant {interaction.user.id}: {grant_err}")
                    await interaction.followup.send(
                        f"❌ Failed to claim ownership: {grant_err}",
                        ephemeral=True
                    )
                    return

                # Update SQLite
                db_ok = database.update_active_temp_channel_owner(channel.id, interaction.user.id)
                if not db_ok:
                    logger.critical(
                        f"OPERATOR INTERVENTION REQUIRED: Database update failed for channel {channel.id} "
                        f"after granting claim permissions to {interaction.user.id}."
                    )
                    try:
                        await revoke_temp_voice_owner_permissions(
                            channel,
                            interaction.user.id,
                            interaction.guild,
                            reason="TempVoice: Rollback claimant permissions after DB update failure"
                        )
                    except Exception:
                        pass
                    await interaction.followup.send(
                        "❌ Failed to claim ownership: database could not be updated.",
                        ephemeral=True
                    )
                    return

                await interaction.followup.send(
                    f"👑 **Ownership Claimed**: {interaction.user.mention} is now the channel owner!"
                )
                if interaction.message:
                    try:
                        await interaction.message.edit(view=TempVoiceControlView(channel.id))
                    except Exception:
                        pass
            return

        # Handle 'customize' action (allowed for any user to set their personal preset)
        if action == "customize":
            await interaction.response.send_modal(UserPresetModal(interaction.message))
            return

        # Remaining actions require ownership or officer authority
        if not has_auth:
            await interaction.response.send_message("❌ Only the channel owner or an Officer can manage this room.", ephemeral=True)
            if interaction.message:
                try:
                    await interaction.message.edit(view=TempVoiceControlView(channel.id))
                except Exception:
                    pass
            return

        if action == "rename":
            await interaction.response.send_modal(RenameVoiceModal(channel, interaction.message))
        elif action == "limit":
            await interaction.response.send_modal(UserLimitModal(channel, interaction.message))
        elif action == "lock":
            await interaction.response.defer(ephemeral=True)
            try:
                await channel.set_permissions(interaction.guild.default_role, connect=False, reason=f"TempVoice: Locked by {interaction.user.name}")
                database.update_active_temp_channel_state(channel.id, is_locked=True)
                await interaction.followup.send("🔒 **Channel Locked**: Non-whitelisted members can no longer connect.", ephemeral=True)
                if interaction.message:
                    try:
                        await interaction.message.edit(view=TempVoiceControlView(channel.id))
                    except Exception:
                        pass
            except Exception as e:
                await interaction.followup.send(f"❌ Failed to lock channel: {e}", ephemeral=True)
        elif action == "unlock":
            await interaction.response.defer(ephemeral=True)
            try:
                await channel.set_permissions(interaction.guild.default_role, connect=None, reason=f"TempVoice: Unlocked by {interaction.user.name}")
                database.update_active_temp_channel_state(channel.id, is_locked=False)
                await interaction.followup.send("🔓 **Channel Unlocked**: Anyone can now connect to this channel.", ephemeral=True)
                if interaction.message:
                    try:
                        await interaction.message.edit(view=TempVoiceControlView(channel.id))
                    except Exception:
                        pass
            except Exception as e:
                await interaction.followup.send(f"❌ Failed to unlock channel: {e}", ephemeral=True)
        elif action == "hide":
            await interaction.response.defer(ephemeral=True)
            try:
                await channel.set_permissions(interaction.guild.default_role, view_channel=False, reason=f"TempVoice: Hidden by {interaction.user.name}")
                database.update_active_temp_channel_state(channel.id, is_hidden=True)
                await interaction.followup.send("👁️ **Channel Hidden**: This channel is now invisible to @everyone.", ephemeral=True)
                if interaction.message:
                    try:
                        await interaction.message.edit(view=TempVoiceControlView(channel.id))
                    except Exception:
                        pass
            except Exception as e:
                await interaction.followup.send(f"❌ Failed to hide channel: {e}", ephemeral=True)
        elif action == "unhide":
            await interaction.response.defer(ephemeral=True)
            try:
                await channel.set_permissions(interaction.guild.default_role, view_channel=None, reason=f"TempVoice: Unhidden by {interaction.user.name}")
                database.update_active_temp_channel_state(channel.id, is_hidden=False)
                await interaction.followup.send("👁️‍🗨️ **Channel Visible**: This channel is now visible to everyone in the server.", ephemeral=True)
                if interaction.message:
                    try:
                        await interaction.message.edit(view=TempVoiceControlView(channel.id))
                    except Exception:
                        pass
            except Exception as e:
                await interaction.followup.send(f"❌ Failed to unhide channel: {e}", ephemeral=True)
        elif action == "transfer":
            actual_owner_id = ch_data.get("owner_id", 0) if ch_data else 0
            view = TransferOwnerSelectView(channel, current_owner_id=actual_owner_id)
            view.interaction = interaction
            await interaction.response.send_message("👑 Select a member from the dropdown below to transfer ownership to:", view=view, ephemeral=True)
            await UserEphemeralManager.register(interaction.user.id, interaction.channel_id, interaction, view)
            if interaction.message:
                try:
                    await interaction.message.edit(view=TempVoiceControlView(channel.id))
                except Exception:
                    pass

    async def perms_callback(self, interaction: discord.Interaction):
        channel, ch_data, has_auth = self.get_channel_and_validate(interaction)
        if not channel:
            await interaction.response.send_message("❌ Temporary voice channel not found.", ephemeral=True)
            return

        if not has_auth:
            await interaction.response.send_message("❌ Only the channel owner or an Officer can modify channel permissions.", ephemeral=True)
            if interaction.message:
                try:
                    await interaction.message.edit(view=TempVoiceControlView(channel.id))
                except Exception:
                    pass
            return

        action = interaction.data["values"][0]
        actual_owner_id = ch_data.get("owner_id", 0) if ch_data else 0
        if action == "trust":
            view = TrustMemberView(channel)
            view.interaction = interaction
            await interaction.response.send_message("➕ Select a friend using the menu below to permit them access:", view=view, ephemeral=True)
            await UserEphemeralManager.register(interaction.user.id, interaction.channel_id, interaction, view)
        elif action == "kick":
            view = KickMemberSelectView(channel, owner_id=actual_owner_id)
            view.interaction = interaction
            await interaction.response.send_message("🚫 Select a member to disconnect from the voice channel:", view=view, ephemeral=True)
            await UserEphemeralManager.register(interaction.user.id, interaction.channel_id, interaction, view)
        elif action == "ban":
            view = BanMemberSelectView(channel, owner_id=actual_owner_id)
            view.interaction = interaction
            await interaction.response.send_message("🛑 Select a member to ban and disconnect from this room:", view=view, ephemeral=True)
            await UserEphemeralManager.register(interaction.user.id, interaction.channel_id, interaction, view)

        if interaction.message:
            try:
                await interaction.message.edit(view=TempVoiceControlView(channel.id))
            except Exception:
                pass

    async def load_settings_callback(self, interaction: discord.Interaction):
        channel, ch_data, has_auth = self.get_channel_and_validate(interaction)
        if not channel:
            await interaction.response.send_message("❌ Temporary voice channel not found.", ephemeral=True)
            return

        if not has_auth:
            await interaction.response.send_message("❌ Only the channel owner can load their personal settings.", ephemeral=True)
            return

        preset = database.get_user_voice_preset(interaction.user.id)
        if not preset:
            await interaction.response.send_message(
                "ℹ️ **No Saved Preset Found**\n"
                "Use the **⚙️ Change Channel Settings ➔ Set My Defaults** menu (or visit the Web Dashboard) to save your personal preferences!",
                ephemeral=True
            )
            if interaction.message:
                try:
                    await interaction.message.edit(view=TempVoiceControlView(channel.id))
                except Exception:
                    pass
            return

        # B12-F11: Prompt acknowledgement before multi-call channel edits
        await interaction.response.defer(ephemeral=True)

        # Apply user's saved preset
        applied_notes = []
        custom_tpl = preset.get("custom_template", "").strip()
        if custom_tpl:
            cooldown = check_rename_cooldown(channel.id)
            if not cooldown:
                mem_info = database.get_member_by_user_id(interaction.user.id) or {}
                ign_val = mem_info.get("ign") or interaction.user.display_name
                cls_val = mem_info.get("current_class") or "N/A"
                formatted_name = custom_tpl.replace("{ign}", ign_val).replace("{user}", interaction.user.display_name).replace("{name}", interaction.user.display_name).replace("{class}", cls_val)
                try:
                    await channel.edit(name=formatted_name[:100])
                    record_rename(channel.id)
                    applied_notes.append(f"• Renamed to `{formatted_name[:100]}`")
                except Exception as err:
                    logger.warning(f"Error loading preset name for {channel.id}: {err}")
            else:
                applied_notes.append(f"• *Rename skipped (rate limit cooldown: {cooldown}s)*")

        # B12-F06: Normalize legacy limit safely
        raw_limit = preset.get("default_limit", 0)
        limit_val = normalize_legacy_user_limit(raw_limit, context=f"preset user {interaction.user.id}")
        try:
            await channel.edit(user_limit=limit_val)
            limit_label = "Unlimited" if limit_val == 0 else f"{limit_val} members"
            applied_notes.append(f"• User Limit: `{limit_label}`")
        except Exception as err:
            logger.warning(f"Error loading preset limit for {channel.id}: {err}")

        privacy_val = preset.get("default_privacy", "open").lower()
        try:
            if privacy_val == "locked":
                await channel.set_permissions(interaction.guild.default_role, connect=False)
                database.update_active_temp_channel_state(channel.id, is_locked=True)
                applied_notes.append("• Privacy: `Locked`")
            elif privacy_val == "hidden":
                await channel.set_permissions(interaction.guild.default_role, view_channel=False, connect=False)
                database.update_active_temp_channel_state(channel.id, is_locked=True, is_hidden=True)
                applied_notes.append("• Privacy: `Hidden & Locked`")
            else:
                await channel.set_permissions(interaction.guild.default_role, view_channel=None, connect=None)
                database.update_active_temp_channel_state(channel.id, is_locked=False, is_hidden=False)
                applied_notes.append("• Privacy: `Open`")
        except Exception as err:
            logger.warning(f"Error loading preset privacy for {channel.id}: {err}")

        notes_str = "\n".join(applied_notes) if applied_notes else "Settings applied."
        await interaction.followup.send(f"✅ **Loaded Personal Preset Settings**:\n{notes_str}", ephemeral=True)
        if interaction.message:
            try:
                await interaction.message.edit(view=TempVoiceControlView(channel.id))
            except Exception:
                pass


def build_control_embed(owner: discord.Member, channel_name: str) -> discord.Embed:
    """Builds the VoiceMaster-style welcome control panel embed."""
    embed = discord.Embed(
        title="⚙️ Welcome to your own temporary voice channel",
        description=(
            "Control your channel using the menus below:\n"
            "• Use **⚙️ Change Channel Settings** to rename, set limit, lock/hide, or customize defaults.\n"
            "• Use **🛡️ Change Channel Permissions** to permit friends or kick/ban users.\n"
            "• Use **⚙️ Set My Defaults** in the dropdown to save your preferred presets, then click **⚙️ Load Settings** to apply them anytime!"
        ),
        color=discord.Color.from_rgb(88, 101, 242)
    )
    if owner.avatar:
        embed.set_thumbnail(url=owner.avatar.url)
    embed.set_footer(text=f"Room owner: {owner.display_name} • LUNARIS Voice")
    return embed


# =========================================================================
# 🎙️ TempVoice Cog (Voice State Handler & Slash Commands)
# =========================================================================

class TempVoiceCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self):
        """Startup sweep to clean up orphaned empty temporary channels (Preflight B)."""
        logger.info("🎙️ TempVoiceCog initialized. Running startup cleanup sweep...")
        try:
            active_channels = database.get_all_active_temp_channels()
            for ch_entry in active_channels:
                cid = ch_entry.get("channel_id", 0)
                if not cid:
                    continue

                # Preflight B: Never delete a verified generator hub as an orphaned temporary room!
                hub_check = database.get_temp_voice_hub_by_channel(cid)
                if hub_check:
                    logger.critical(
                        f"CORRUPTED DB RECORD DETECTED: Generator hub channel {cid} was recorded in active_temp_channels! "
                        f"Preserving permanent hub channel and removing invalid registration. Hub ID: {hub_check.get('id')}"
                    )
                    database.remove_active_temp_channel(cid)
                    continue

                channel = self.bot.get_channel(cid)
                if not channel and hasattr(self.bot, "fetch_channel"):
                    try:
                        fetch_coro = self.bot.fetch_channel(cid)
                        if asyncio.iscoroutine(fetch_coro):
                            channel = await fetch_coro
                        elif isinstance(fetch_coro, discord.abc.GuildChannel):
                            channel = fetch_coro
                    except (discord.NotFound, discord.Forbidden):
                        channel = None
                    except Exception as fetch_err:
                        logger.debug(f"Startup sweep fetch_channel({cid}) error: {fetch_err}")

                if not channel:
                    logger.info(f"Startup sweep: Channel {cid} not found on Discord; removing stale registration.")
                    database.remove_active_temp_channel(cid)
                elif isinstance(channel, discord.VoiceChannel):
                    if len(channel.members) == 0:
                        try:
                            await channel.delete(reason="TempVoice: Startup sweep of empty temporary channel")
                            database.remove_active_temp_channel(cid)
                            cleanup_room_state(cid)
                            logger.info(f"Startup sweep: Cleaned up empty orphaned temporary channel {cid}")
                        except Exception as del_err:
                            logger.error(
                                f"Startup sweep: Failed to delete empty temporary channel {cid}: {del_err}. "
                                f"Retaining database record for operator reconciliation."
                            )
                    else:
                        logger.info(
                            f"Startup sweep: Preserving active occupied temporary channel {cid} "
                            f"with {len(channel.members)} member(s)."
                        )
                else:
                    logger.warning(f"Startup sweep: Channel {cid} is not a VoiceChannel ({type(channel)}). Retaining record.")
        except Exception as e:
            logger.warning(f"Error during TempVoice startup sweep: {e}")

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        """Handles Join-to-Create channel spawning and empty channel garbage collection."""
        if member.bot or not member.guild:
            return

        guild = member.guild

        # -----------------------------------------------------------------
        # 1. Check if user joined the Hub generator channel
        # -----------------------------------------------------------------
        if after.channel:
            hub_config = database.get_temp_voice_hub_by_channel(after.channel.id)
            if hub_config:
                # User-level lock to prevent double-spawning on rapid joins by the same member (B12-F05)
                async with get_user_spawn_lock(guild.id, member.id):
                    # Double-check member is still in the hub channel (B12-F05)
                    if not member.voice or member.voice.channel != after.channel:
                        return

                    category_id = hub_config.get("category_id")
                    category = guild.get_channel(category_id) if category_id else None
                    if not category or not isinstance(category, discord.CategoryChannel):
                        category = after.channel.category

                    # Fetch user preset and game profile from DB
                    user_preset = database.get_user_voice_preset(member.id)
                    profile_id = hub_config.get("profile_id", 1)
                    profile_row = database.execute_query("SELECT name FROM game_profiles WHERE id = ?", (profile_id,), fetch_one=True)
                    game_profile_name = profile_row["name"] if profile_row else None
                    mem_info = database.get_member_by_user_id_and_profile(member.id, game_profile_name) or {}

                    ign_val = mem_info.get("ign") or member.display_name
                    class_val = mem_info.get("current_class") or "N/A"
                    raw_template = (user_preset.get("custom_template") if user_preset and user_preset.get("custom_template") else "") or hub_config.get("channel_name_template", "🔊 {name}'s Room")

                    # Replace smart template placeholders
                    channel_name = raw_template.replace("{ign}", ign_val).replace("{user}", member.display_name).replace("{name}", member.display_name).replace("{class}", class_val)
                    channel_name = channel_name.strip()[:100]

                    # B12-F06: Normalize legacy DB limit safely
                    raw_limit = user_preset.get("default_limit", 0) if user_preset else hub_config.get("default_limit", 0)
                    user_limit = normalize_legacy_user_limit(raw_limit, context=f"hub {hub_config.get('id')}")

                    privacy_mode = (user_preset.get("default_privacy") if user_preset else "open").lower()
                    allowed_role_id = hub_config.get("allowed_role_id", 0)
                    allowed_role_obj = guild.get_role(allowed_role_id) if allowed_role_id else None

                    # Set channel permission overwrites
                    overwrites = {
                        member: discord.PermissionOverwrite(
                            connect=True,
                            view_channel=True,
                            move_members=True,
                            mute_members=True,
                            deafen_members=True,
                            manage_channels=True
                        ),
                        guild.me: discord.PermissionOverwrite(
                            connect=True,
                            view_channel=True,
                            manage_channels=True,
                            move_members=True
                        )
                    }

                    if allowed_role_obj:
                        overwrites[guild.default_role] = discord.PermissionOverwrite(
                            connect=False,
                            view_channel=False
                        )
                        overwrites[allowed_role_obj] = discord.PermissionOverwrite(
                            view_channel=False if privacy_mode == "hidden" else True,
                            connect=False if privacy_mode in ("locked", "hidden") else True
                        )
                    else:
                        overwrites[guild.default_role] = discord.PermissionOverwrite(
                            connect=False if privacy_mode in ("locked", "hidden") else None,
                            view_channel=False if privacy_mode == "hidden" else None
                        )

                    new_channel = None
                    db_registered = False
                    try:
                        # Create voice channel
                        new_channel = await guild.create_voice_channel(
                            name=channel_name,
                            category=category,
                            overwrites=overwrites,
                            user_limit=user_limit,
                            reason=f"TempVoice: Join-to-Create by {member.name}"
                        )

                        # B12-F05: Revalidate user join intent before move!
                        if not member.voice or member.voice.channel != after.channel:
                            logger.info(f"User {member.display_name} left hub before move; deleting spawned room {new_channel.id}")
                            await new_channel.delete(reason="TempVoice: Creator left hub channel before move")
                            return

                        # Move user into the new channel
                        await member.move_to(new_channel, reason="TempVoice: Moved to created room")

                        # Register active channel in database
                        is_locked_val = 1 if privacy_mode in ("locked", "hidden") else 0
                        is_hidden_val = 1 if privacy_mode == "hidden" else 0
                        database.register_active_temp_channel(
                            channel_id=new_channel.id,
                            guild_id=guild.id,
                            owner_id=member.id,
                            hub_id=hub_config.get("id", 0),
                            is_locked=is_locked_val,
                            is_hidden=is_hidden_val
                        )
                        db_registered = True

                        # Auto-post VoiceMaster Control Panel Embed into the new channel's text chat
                        try:
                            embed = build_control_embed(member, channel_name)
                            view = TempVoiceControlView(new_channel.id)
                            await new_channel.send(embed=embed, view=view)
                        except Exception as send_err:
                            logger.warning(f"Could not send control panel in {new_channel.id}: {send_err}. Room remains functional.")

                        logger.info(f"✅ Created TempVoice channel '{channel_name}' for {member.display_name}")

                    except Exception as err:
                        logger.error(f"Failed to create TempVoice channel for {member.name}: {err}")
                        # B12-F04: Safe provisioning compensation
                        discord_deleted = False
                        if new_channel:
                            try:
                                await new_channel.delete(reason="TempVoice: Provisioning compensation rollback")
                                discord_deleted = True
                            except Exception as del_err:
                                logger.error(f"Compensation deletion of Discord voice channel {new_channel.id} failed: {del_err}")

                        if discord_deleted:
                            if db_registered:
                                try:
                                    database.remove_active_temp_channel(new_channel.id)
                                except Exception:
                                    pass
                        else:
                            if new_channel:
                                if not db_registered:
                                    try:
                                        database.register_active_temp_channel(
                                            channel_id=new_channel.id,
                                            guild_id=guild.id,
                                            owner_id=member.id,
                                            hub_id=hub_config.get("id", 0)
                                        )
                                    except Exception:
                                        pass
                                logger.critical(
                                    f"OPERATOR INTERVENTION REQUIRED: Orphaned Discord voice channel {new_channel.id} "
                                    f"could not be deleted. Retained in DB tracking for cleanup sweep."
                                )

        # -----------------------------------------------------------------
        # 2. Check if user left a temporary voice channel (Auto-Purge GC)
        # -----------------------------------------------------------------
        if before.channel and before.channel != after.channel:
            ch_data = database.get_active_temp_channel(before.channel.id)
            if ch_data:
                # Preflight B: Never delete a verified generator hub
                if database.get_temp_voice_hub_by_channel(before.channel.id):
                    logger.critical(
                        f"Integrity alert: Generator hub {before.channel.id} found in active_temp_channels. "
                        f"Removing invalid registration without deleting channel."
                    )
                    database.remove_active_temp_channel(before.channel.id)
                elif len(before.channel.members) == 0:
                    try:
                        await before.channel.delete(reason="TempVoice: Room empty auto-purge")
                        database.remove_active_temp_channel(before.channel.id)
                        cleanup_room_state(before.channel.id)
                        logger.info(f"🧹 Purged empty TempVoice channel ID {before.channel.id}")
                    except Exception as err:
                        logger.error(
                            f"Failed to delete empty temporary channel {before.channel.id}: {err}. "
                            f"Retaining DB tracking record."
                        )

    # =====================================================================
    # 🛠️ Slash Commands (/tempvoice)
    # =====================================================================

    def _build_hubs_embed(self, guild: discord.Guild, hubs: list) -> discord.Embed:
        if not hubs:
            return discord.Embed(
                title="🎙️ Configured Game TempVoice Hubs",
                description="ℹ️ No TempVoice generator hubs configured yet in this server.",
                color=discord.Color.from_rgb(88, 101, 242)
            )

        embed = discord.Embed(
            title="🎙️ Configured Game TempVoice Hubs",
            description=f"Showing active generator hubs in **{guild.name}** (`{len(hubs)}` total):\n",
            color=discord.Color.from_rgb(88, 101, 242)
        )
        # B12-F07: Cap at 25 fields for Discord limit
        displayed_hubs = hubs[:25]
        for h in displayed_hubs:
            gen_ch = guild.get_channel(h.get("hub_channel_id", 0))
            cat_ch = guild.get_channel(h.get("category_id", 0))
            role_obj = guild.get_role(h.get("allowed_role_id", 0)) if h.get("allowed_role_id") else None

            p_id = h.get("profile_id", 1)
            p_row = database.execute_query("SELECT name FROM game_profiles WHERE id = ?", (p_id,), fetch_one=True)
            game_name = p_row["name"] if p_row else f"Profile #{p_id}"

            gen_mention = gen_ch.mention if gen_ch else f"ID: {h.get('hub_channel_id')}"
            cat_name = cat_ch.name if cat_ch else f"ID: {h.get('category_id')}"
            role_str = role_obj.mention if role_obj else "@everyone (Public)"

            embed.add_field(
                name=f"🎮 {game_name}",
                value=(
                    f"• **Generator**: {gen_mention}\n"
                    f"• **Category**: `{cat_name}`\n"
                    f"• **Role**: {role_str}\n"
                    f"• **Template**: `{h.get('channel_name_template')}`\n"
                    f"• **Limit**: `{'Unlimited' if not h.get('default_limit') else h.get('default_limit')}`"
                ),
                inline=False
            )

        if len(hubs) > 25:
            embed.set_footer(text=f"Showing 25 of {len(hubs)} hubs • LUNARIS Voice • Use /voice to manage hubs")
        else:
            embed.set_footer(text="LUNARIS Voice • Join generator channel to spawn rooms")
        return embed

    @app_commands.command(
        name="voice",
        description="Manage temporary voice channels and personal room defaults"
    )
    @app_commands.describe(
        action="Jump directly to an action (or leave empty for interactive button menu)",
        category="Target Category (used when setting up a generator hub)",
        channel_name="Generator Channel Name (default: ➕ Join to Create)",
        template="Default room name template (e.g. ⚔️ {ign}'s Squad, 🔊 {name}'s Room)",
        allowed_role="Role allowed to connect (default: @everyone)",
        limit="Room capacity limit (0 for unlimited, 2-99)"
    )
    @app_commands.choices(action=[
        app_commands.Choice(name="⚙️ My Personal Defaults (Room Name, Limit, Privacy)", value="defaults"),
        app_commands.Choice(name="📋 View Active Generator Hubs", value="list"),
        app_commands.Choice(name="➕ Setup Generator Hub (Officers Only)", value="setup"),
        app_commands.Choice(name="🗑️ Delete Generator Hub (Officers Only)", value="delete"),
        app_commands.Choice(name="🔄 Reset All Hubs (Officers Only)", value="reset")
    ])
    async def voice_cmd(
        self,
        interaction: discord.Interaction,
        action: Optional[app_commands.Choice[str]] = None,
        category: Optional[discord.CategoryChannel] = None,
        channel_name: Optional[str] = "➕ Join to Create",
        template: Optional[str] = "🔊 {name}'s Room",
        allowed_role: Optional[discord.Role] = None,
        limit: Optional[app_commands.Range[int, 0, 99]] = 0
    ):
        guild = interaction.guild
        user = interaction.user

        # 1. Action Shortcut: My Defaults
        if action and action.value == "defaults":
            preset = database.get_user_voice_preset(user.id) or {}
            modal = UserPresetModal()
            if preset.get("custom_template"):
                modal.custom_template.default = preset["custom_template"]
            if preset.get("default_limit") is not None:
                modal.default_limit.default = str(preset["default_limit"])
            if preset.get("default_privacy"):
                modal.default_privacy.default = preset["default_privacy"]
            await interaction.response.send_modal(modal)
            return

        # 2. Action Shortcut: List Hubs
        if action and action.value == "list":
            hubs = database.get_all_temp_voice_hubs(guild.id) if guild else []
            embed = self._build_hubs_embed(guild, hubs)
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        # 3. Action Shortcuts: Setup / Delete / Reset (Officer Authority)
        if action and action.value in ("setup", "delete", "reset"):
            if not is_officer(interaction):
                await interaction.response.send_message("❌ **Access Denied**: Only Officers and Administrators can configure TempVoice hubs.", ephemeral=True)
                return

            if action.value == "setup":
                if not category:
                    await interaction.response.send_message("❌ Please specify the `category` option to set up a generator hub in.", ephemeral=True)
                    return

                # B12-F06: Actionable error for out-of-range user limit
                if limit is not None:
                    if limit < 0 or limit > 99:
                        await interaction.response.send_message(
                            "❌ Room capacity limit must be between 0 and 99 (0 for unlimited).",
                            ephemeral=True
                        )
                        return
                    validated_limit = int(limit)
                else:
                    validated_limit = 0

                await interaction.response.defer(ephemeral=True)
                created_vc_id = None
                created_tc_id = None
                hub_saved = False
                try:
                    if allowed_role:
                        await category.set_permissions(guild.default_role, view_channel=False, connect=False)
                        await category.set_permissions(allowed_role, view_channel=True, connect=True)
                        await category.set_permissions(guild.me, view_channel=True, connect=True, manage_channels=True, move_members=True)

                    generator_vc = await guild.create_voice_channel(
                        name=channel_name or "➕ Join to Create",
                        category=category,
                        overwrites=dict(category.overwrites),
                        reason="TempVoice: Generator channel creation"
                    )
                    created_vc_id = generator_vc.id

                    interface_chan = await guild.create_text_channel(
                        name="voice-control",
                        category=category,
                        reason="TempVoice: Interface control channel"
                    )
                    created_tc_id = interface_chan.id

                    database.save_temp_voice_hub(
                        guild_id=guild.id,
                        hub_channel_id=generator_vc.id,
                        category_id=category.id,
                        interface_channel_id=interface_chan.id,
                        channel_name_template=template or "🔊 {name}'s Room",
                        default_limit=validated_limit,
                        allowed_role_id=allowed_role.id if allowed_role else 0,
                        profile_id=1
                    )
                    hub_saved = True

                    control_embed = discord.Embed(
                        title="🎙️ Voice Control Interface",
                        description=(
                            f"Welcome to **{category.name}**!\n\n"
                            f"1️⃣ Join {generator_vc.mention} to spawn your private room.\n"
                            f"2️⃣ Customize your room settings inside your spawned room's text chat.\n\n"
                            f"Save your room defaults anytime with `/voice`!"
                        ),
                        color=discord.Color.from_rgb(88, 101, 242)
                    )
                    try:
                        await interface_chan.send(embed=control_embed)
                    except Exception as send_err:
                        logger.warning(f"Could not send control embed to interface channel {created_tc_id}: {send_err}")

                    res_embed = discord.Embed(
                        title="✅ Generator Hub Configured!",
                        description=(
                            f"• **Category**: {category.mention}\n"
                            f"• **Generator Channel**: {generator_vc.mention}\n"
                            f"• **Control Channel**: {interface_chan.mention}\n"
                            f"• **Template**: `{template}`\n"
                            f"• **Limit**: `{'Unlimited' if validated_limit == 0 else validated_limit}`\n"
                            f"• **Access Role**: {allowed_role.mention if allowed_role else '@everyone (Public)'}"
                        ),
                        color=discord.Color.green()
                    )
                    await interaction.followup.send(embed=res_embed, ephemeral=True)
                except Exception as e:
                    logger.error(f"Error setting up TempVoice: {e}")
                    rollback_errors = []
                    if hub_saved and created_vc_id:
                        try:
                            database.delete_temp_voice_hub_by_channel(created_vc_id)
                        except Exception as dberr:
                            rollback_errors.append(f"DB cleanup failed: {dberr}")
                    if created_tc_id:
                        tc = guild.get_channel(created_tc_id)
                        if tc:
                            try:
                                await tc.delete(reason="TempVoice: Setup compensation rollback")
                            except Exception as tcerr:
                                rollback_errors.append(f"Text channel cleanup failed: {tcerr}")
                    if created_vc_id:
                        vc = guild.get_channel(created_vc_id)
                        if vc:
                            try:
                                await vc.delete(reason="TempVoice: Setup compensation rollback")
                            except Exception as vcerr:
                                rollback_errors.append(f"Voice channel cleanup failed: {vcerr}")

                    if rollback_errors:
                        logger.critical(f"Setup rollback incomplete for guild {guild.id}: {'; '.join(rollback_errors)}")
                        await interaction.followup.send(
                            f"❌ Setup failed and partial cleanup encountered errors: {e}\n"
                            f"Cleanup notes: {'; '.join(rollback_errors)}",
                            ephemeral=True
                        )
                    else:
                        await interaction.followup.send(f"❌ Setup failed: {e}", ephemeral=True)
                return
            elif action.value == "delete":
                hubs = database.get_all_temp_voice_hubs(guild.id) if guild else []
                if not hubs:
                    await interaction.response.send_message("ℹ️ No active hubs to delete.", ephemeral=True)
                    return
                view = DeleteHubSelectView(guild, hubs)
                await interaction.response.send_message("Select a generator channel to remove:", view=view, ephemeral=True)
                return

            elif action.value == "reset":
                database.delete_temp_voice_hub(guild.id)
                await interaction.response.send_message("✅ Reset and removed all TempVoice hub configurations.", ephemeral=True)
                return

        # 4. Default Flow: Interactive Dashboard with 1-Click Buttons
        embed = get_tempvoice_dashboard_embed(guild, user.id)
        view = TempVoiceDashboardView(cog=self, guild=guild, user_id=user.id)
        view.interaction = interaction
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        await UserEphemeralManager.register(user.id, interaction.channel_id, interaction, view)


def get_tempvoice_dashboard_embed(guild: Optional[discord.Guild], user_id: int) -> discord.Embed:
    preset = database.get_user_voice_preset(user_id) or {}
    hubs = database.get_all_temp_voice_hubs(guild.id) if guild else []
    t_name = preset.get("custom_template") or "🔊 {name}'s Room (Default)"
    d_limit = preset.get("default_limit", 0)
    limit_str = "Unlimited" if d_limit == 0 else str(d_limit)
    d_priv = (preset.get("default_privacy") or "open").capitalize()

    embed = discord.Embed(
        title="🎙️ LUNARIS Voice Rooms",
        description=(
            "Create, customize, and manage dynamic voice channels.\n\n"
            f"**⚙️ Your Personal Room Defaults**:\n"
            f"• **Room Name**: `{t_name}`\n"
            f"• **Capacity Limit**: `{limit_str}`\n"
            f"• **Default Privacy**: `{d_priv}`\n\n"
            f"**🔊 Active Generator Hubs**: `{len(hubs)}` active in server\n"
            "*Click **⚙️ My Personal Defaults** below to customize your room name, capacity, or privacy!*"
        ),
        color=discord.Color.from_rgb(88, 101, 242)
    )
    embed.set_footer(text="LUNARIS Voice • Join any generator channel to spawn your room")
    return embed


class TempVoiceSubScreenView(EphemeralAutoCloseView):
    def __init__(self, cog: "TempVoiceCog", guild: Optional[discord.Guild], user_id: int):
        super().__init__(timeout=60)
        self.cog = cog
        self.guild = guild
        self.user_id = user_id

        back_btn = discord.ui.Button(label="◀️ Back to TempVoice Dashboard", style=discord.ButtonStyle.secondary, emoji="◀️", row=0)
        back_btn.callback = self.back_callback
        self.add_item(back_btn)

    async def back_callback(self, interaction: discord.Interaction):
        embed = get_tempvoice_dashboard_embed(self.guild, self.user_id)
        view = TempVoiceDashboardView(cog=self.cog, guild=self.guild, user_id=self.user_id)
        view.interaction = interaction
        await interaction.response.edit_message(content=None, embed=embed, view=view)


class DeleteHubSelectView(EphemeralAutoCloseView):
    def __init__(
        self,
        guild: discord.Guild,
        hubs: list,
        cog: Optional["TempVoiceCog"] = None,
        user_id: int = 0,
        return_module: Optional[str] = None,
        interaction: Optional[discord.Interaction] = None,
    ):
        super().__init__(timeout=60, interaction=interaction)
        self.guild = guild
        self.cog = cog
        self.user_id = user_id
        self.return_module = return_module
        options = []
        for h in hubs[:25]:
            ch_id = h.get("hub_channel_id", 0)
            ch = guild.get_channel(ch_id)
            name = ch.name if ch else f"Channel ID {ch_id}"
            options.append(discord.SelectOption(
                label=name[:50],
                value=str(ch_id),
                description=f"Category ID: {h.get('category_id')}"
            ))
        select = discord.ui.Select(placeholder="Select generator channel to remove...", options=options, row=0)
        select.callback = self.callback
        self.add_item(select)

        if cog and user_id:
            back_btn = discord.ui.Button(label="◀️ Back to TempVoice Dashboard", style=discord.ButtonStyle.secondary, emoji="◀️", row=1)
            back_btn.callback = self.back_callback
            self.add_item(back_btn)
        elif return_module:
            back_btn = discord.ui.Button(label="◀️ Back to Control Panel", style=discord.ButtonStyle.secondary, emoji="◀️", row=1)
            back_btn.callback = self.back_callback
            self.add_item(back_btn)

    async def callback(self, interaction: discord.Interaction):
        ch_id = int(interaction.data["values"][0])
        database.delete_temp_voice_hub_by_channel(ch_id)
        if self.cog and self.user_id:
            view = TempVoiceSubScreenView(cog=self.cog, guild=self.guild, user_id=self.user_id)
            view.interaction = interaction
            await interaction.response.edit_message(content=f"✅ Removed TempVoice generator hub for channel ID `{ch_id}`.", embed=None, view=view)
        elif self.return_module:
            from cogs.ticket_onboarding import get_admin_dashboard_payload
            embed, view = get_admin_dashboard_payload(self.guild, current_module=self.return_module, interaction=interaction)
            await interaction.response.edit_message(content=f"✅ Removed TempVoice generator hub for channel ID `{ch_id}`.", embed=embed, view=view)
        else:
            await interaction.response.edit_message(content=f"✅ Removed TempVoice generator hub for channel ID `{ch_id}`.", view=None)

    async def back_callback(self, interaction: discord.Interaction):
        if self.cog and self.user_id:
            embed = get_tempvoice_dashboard_embed(self.guild, self.user_id)
            view = TempVoiceDashboardView(cog=self.cog, guild=self.guild, user_id=self.user_id)
            view.interaction = interaction
            await interaction.response.edit_message(content=None, embed=embed, view=view)
        elif self.return_module:
            from cogs.ticket_onboarding import get_admin_dashboard_payload
            embed, view = get_admin_dashboard_payload(self.guild, current_module=self.return_module, interaction=interaction)
            await interaction.response.edit_message(content=None, embed=embed, view=view)


class TempVoiceDashboardView(EphemeralAutoCloseView):
    def __init__(self, cog: "TempVoiceCog", guild: Optional[discord.Guild], user_id: int):
        super().__init__(timeout=60)
        self.cog = cog
        self.guild = guild
        self.user_id = user_id

    @discord.ui.button(label="⚙️ My Personal Defaults", style=discord.ButtonStyle.primary, emoji="⚙️", row=0)
    async def defaults_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        preset = database.get_user_voice_preset(interaction.user.id) or {}
        modal = UserPresetModal(parent_view=self)
        if preset.get("custom_template"):
            modal.custom_template.default = preset["custom_template"]
        if preset.get("default_limit") is not None:
            modal.default_limit.default = str(preset["default_limit"])
        if preset.get("default_privacy"):
            modal.default_privacy.default = preset["default_privacy"]
        await self.on_modal_open(interaction, modal)

    @discord.ui.button(label="📋 View Active Hubs", style=discord.ButtonStyle.secondary, emoji="📋", row=0)
    async def list_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.guild:
            await interaction.response.send_message("❌ Must be used inside a server.", ephemeral=True)
            return
        hubs = database.get_all_temp_voice_hubs(self.guild.id)
        embed = self.cog._build_hubs_embed(self.guild, hubs)
        view = TempVoiceSubScreenView(cog=self.cog, guild=self.guild, user_id=self.user_id)
        view.interaction = interaction
        await interaction.response.edit_message(content=None, embed=embed, view=view)

    @discord.ui.button(label="➕ Setup Hub", style=discord.ButtonStyle.success, emoji="➕", row=1)
    async def setup_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ **Access Denied**: Only Officers can set up TempVoice hubs.", ephemeral=True)
            return
        embed = discord.Embed(
            title="💡 Setup Generator Channel",
            description=(
                "To set up a new TempVoice generator hub, run:\n\n"
                "`/voice action:➕ Setup Generator Hub (Officers Only) category:<Select Category>`\n\n"
                "You can also optionally specify the generator channel name, access role, capacity limit, and template!"
            ),
            color=discord.Color.green()
        )
        view = TempVoiceSubScreenView(cog=self.cog, guild=self.guild, user_id=self.user_id)
        view.interaction = interaction
        await interaction.response.edit_message(content=None, embed=embed, view=view)

    @discord.ui.button(label="🗑️ Remove Hub", style=discord.ButtonStyle.danger, emoji="🗑️", row=1)
    async def delete_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ **Access Denied**: Only Officers can remove TempVoice hubs.", ephemeral=True)
            return
        hubs = database.get_all_temp_voice_hubs(self.guild.id) if self.guild else []
        if not hubs:
            embed = discord.Embed(title="ℹ️ No Active Hubs", description="There are currently no active TempVoice hubs configured in this server.", color=discord.Color.blue())
            view = TempVoiceSubScreenView(cog=self.cog, guild=self.guild, user_id=self.user_id)
            view.interaction = interaction
            await interaction.response.edit_message(content=None, embed=embed, view=view)
            return
        view = DeleteHubSelectView(self.guild, hubs, cog=self.cog, user_id=self.user_id)
        view.interaction = interaction
        await interaction.response.edit_message(content="Select a generator channel to remove:", embed=None, view=view)


async def setup(bot: commands.Bot):
    await bot.add_cog(TempVoiceCog(bot))
