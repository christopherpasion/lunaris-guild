import asyncio
import functools
from unittest.mock import MagicMock, AsyncMock, patch
import pytest
import discord
from discord.ext import commands

import config
import database
from services.discord_utils import (
    COMMANDER_ROLE_ID,
    COMMANDER_VOICE_CHANNEL_IDS,
    OFFICER_ROLE_IDS,
)
from cogs.vc_audit import (
    VCAuditCog,
    VCPresetControlView,
    VCPresetDropdown,
    VCAuditSnapshot,
    PilotAuditResolution,
    resolve_piloted_attendance,
    get_authoritative_guild_members,
    check_is_pilot_for_member,
    get_member_candidate_names,
)
from cogs.temp_voice import (
    TempVoiceCog,
    revoke_temp_voice_owner_permissions,
)

AUTH_GUILD_ID = next(iter(config.get_allowed_guild_ids()))


def async_test(coro):
    """Runs an async test inside an event loop for standard pytest execution."""
    @functools.wraps(coro)
    def wrapper(*args, **kwargs):
        return asyncio.run(coro(*args, **kwargs))
    return wrapper


def make_member(user_id: int, name: str, display_name: str = None, roles: list = None, bot: bool = False):
    m = MagicMock(spec=discord.Member)
    m.id = user_id
    m.name = name
    m.display_name = display_name or name
    m.global_name = None
    m.roles = roles or []
    m.bot = bot
    m.mention = f"<@{user_id}>"
    return m


def make_role(role_id: int, name: str):
    r = MagicMock(spec=discord.Role)
    r.id = role_id
    r.name = name
    r.mention = f"<@&{role_id}>"
    return r


def make_voice_channel(channel_id: int, name: str, members: list = None):
    vc = MagicMock(spec=discord.VoiceChannel)
    vc.id = channel_id
    vc.name = name
    vc.members = members or []
    vc.mention = f"<#{channel_id}>"
    vc.send = AsyncMock()
    vc.delete = AsyncMock()
    return vc


# ==============================================================================
# 1. Preflight A & B Regressions (Step 1.11C Hardening)
# ==============================================================================

@async_test
async def test_revoke_owner_permissions_preserves_explicit_denials():
    """Preflight A: Preserves connect=False and view_channel=False when revoking ownership."""
    channel = MagicMock(spec=discord.VoiceChannel)
    channel.id = 777
    channel.overwrites = {}
    channel.set_permissions = AsyncMock()

    guild = MagicMock(spec=discord.Guild)
    old_owner = make_member(1001, "FormerOwner")
    guild.get_member.return_value = old_owner

    initial_ow = discord.PermissionOverwrite(
        manage_channels=True,
        move_members=True,
        mute_members=True,
        deafen_members=True,
        connect=False,       # Explicit restriction
        view_channel=False   # Explicit restriction
    )
    channel.overwrites[old_owner] = initial_ow

    success = await revoke_temp_voice_owner_permissions(channel, old_owner.id, guild)
    assert success is True

    channel.set_permissions.assert_called_once()
    target, kwargs = channel.set_permissions.call_args
    updated_ow = kwargs.get("overwrite")
    assert updated_ow is not None
    assert updated_ow.manage_channels is None
    assert updated_ow.move_members is None
    assert updated_ow.mute_members is None
    assert updated_ow.deafen_members is None
    assert updated_ow.connect is False       # PRESERVED!
    assert updated_ow.view_channel is False  # PRESERVED!


@async_test
async def test_revoke_owner_permissions_clears_all_granted_when_no_denials():
    """Preflight A: If only granted TempVoice permissions existed, clears overwrite completely."""
    channel = MagicMock(spec=discord.VoiceChannel)
    channel.id = 777
    channel.overwrites = {}
    channel.set_permissions = AsyncMock()

    guild = MagicMock(spec=discord.Guild)
    old_owner = make_member(1002, "CleanOwner")
    guild.get_member.return_value = old_owner

    initial_ow = discord.PermissionOverwrite(
        manage_channels=True,
        move_members=True,
        mute_members=True,
        deafen_members=True,
        connect=True,
        view_channel=True
    )
    channel.overwrites[old_owner] = initial_ow

    success = await revoke_temp_voice_owner_permissions(channel, old_owner.id, guild)
    assert success is True

    channel.set_permissions.assert_called_once_with(old_owner, overwrite=None, reason="TempVoice: Revoked prior owner overwrites")


@async_test
async def test_revoke_owner_permissions_handles_api_failure():
    """Preflight A: Returns False when Discord set_permissions raises an exception."""
    channel = MagicMock(spec=discord.VoiceChannel)
    channel.id = 777
    channel.overwrites = {}
    channel.set_permissions = AsyncMock(side_effect=discord.HTTPException(MagicMock(status=500), "Discord Error"))

    guild = MagicMock(spec=discord.Guild)
    old_owner = make_member(1003, "OwnerFail")
    guild.get_member.return_value = old_owner
    channel.overwrites[old_owner] = discord.PermissionOverwrite(manage_channels=True)

    success = await revoke_temp_voice_owner_permissions(channel, old_owner.id, guild)
    assert success is False


@async_test
async def test_startup_sweep_never_deletes_generator_hub():
    """Preflight B: Protects permanent generator hub if errantly registered in active_temp_channels."""
    bot = MagicMock()
    cog = TempVoiceCog(bot)

    hub_channel = make_voice_channel(999111, "➕ Create Voice")
    bot.get_channel.return_value = hub_channel

    active_records = [{"channel_id": 999111, "owner_id": 10}]

    with patch.object(database, "get_all_active_temp_channels", return_value=active_records), \
         patch.object(database, "get_temp_voice_hub_by_channel", return_value={"id": 1, "channel_id": 999111}), \
         patch.object(database, "remove_active_temp_channel") as mock_remove:
        await cog.on_ready()

        hub_channel.delete.assert_not_called()
        mock_remove.assert_called_once_with(999111)


@async_test
async def test_startup_sweep_retains_db_record_when_channel_delete_fails():
    """Preflight B: Retains DB record for operator reconciliation when channel deletion fails."""
    bot = MagicMock()
    cog = TempVoiceCog(bot)

    empty_channel = make_voice_channel(888222, "EmptyRoom", members=[])
    empty_channel.delete = AsyncMock(side_effect=discord.HTTPException(MagicMock(status=500), "Delete failed"))
    bot.get_channel.return_value = empty_channel

    active_records = [{"channel_id": 888222, "owner_id": 10}]

    with patch.object(database, "get_all_active_temp_channels", return_value=active_records), \
         patch.object(database, "get_temp_voice_hub_by_channel", return_value=None), \
         patch.object(database, "remove_active_temp_channel") as mock_remove:
        await cog.on_ready()

        empty_channel.delete.assert_called_once()
        mock_remove.assert_not_called()


# ==============================================================================
# 2. B12-F08 — Commander Authorization Scope Across All Callbacks
# ==============================================================================

@async_test
async def test_commander_authorized_for_commander_vc_preset():
    """B12-F08: Commander is authorized for presets targeting COMMANDER_VOICE_CHANNEL_IDS."""
    guild = MagicMock(spec=discord.Guild)
    guild.id = AUTH_GUILD_ID

    commander_vc_id = next(iter(COMMANDER_VOICE_CHANNEL_IDS))
    vc = make_voice_channel(commander_vc_id, "GUILD HALL")
    guild.get_channel.return_value = vc

    commander_role = make_role(COMMANDER_ROLE_ID, "RONW - Commander")
    commander_member = make_member(2001, "CommanderUser", roles=[commander_role])
    commander_member.guild_permissions = discord.Permissions(0)
    commander_member.guild = guild

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = guild
    interaction.guild_id = guild.id
    interaction.user = commander_member

    preset = {"id": 1, "guild_id": guild.id, "name": "Guild Hall Audit", "channel_id": commander_vc_id, "role_id": 100}

    with patch.object(database, "get_vc_presets", return_value=[preset]), \
         patch.object(database, "get_vc_preset_by_id", return_value=preset):
        view = VCPresetControlView(MagicMock(), guild, active_preset_id=1, interaction=interaction)
        authorized, reason, target_preset, channel = view.validate_action_authorization(interaction, preset=preset)
        assert authorized is True
        assert reason is None
        assert channel == vc


@async_test
async def test_commander_denied_for_officer_vc_preset():
    """B12-F08: Commander is rejected for presets targeting voice channels outside Commander scope."""
    guild = MagicMock(spec=discord.Guild)
    guild.id = AUTH_GUILD_ID

    officer_vc_id = 999999999999  # NOT in COMMANDER_VOICE_CHANNEL_IDS
    vc = make_voice_channel(officer_vc_id, "Officer Lounge")
    guild.get_channel.return_value = vc

    commander_role = make_role(COMMANDER_ROLE_ID, "RONW - Commander")
    commander_member = make_member(2002, "CommanderUser2", roles=[commander_role])
    commander_member.guild_permissions = discord.Permissions(0)
    commander_member.guild = guild

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = guild
    interaction.guild_id = guild.id
    interaction.user = commander_member

    preset = {"id": 2, "guild_id": guild.id, "name": "Officer Audit", "channel_id": officer_vc_id, "role_id": 100}

    with patch.object(database, "get_vc_presets", return_value=[preset]), \
         patch.object(database, "get_vc_preset_by_id", return_value=preset):
        view = VCPresetControlView(MagicMock(), guild, active_preset_id=2, interaction=interaction)
        authorized, reason, target_preset, channel = view.validate_action_authorization(interaction, preset=preset)
        assert authorized is False
        assert "Channel Restricted" in reason


@async_test
async def test_officer_unrestricted_across_all_presets():
    """B12-F08: Full Officers are authorized across all presets regardless of channel."""
    guild = MagicMock(spec=discord.Guild)
    guild.id = AUTH_GUILD_ID

    arbitrary_vc_id = 88888888
    vc = make_voice_channel(arbitrary_vc_id, "Any Voice Channel")
    guild.get_channel.return_value = vc

    officer_role = make_role(next(iter(OFFICER_ROLE_IDS)), "Officer")
    officer_member = make_member(2003, "OfficerUser", roles=[officer_role])
    officer_member.guild_permissions = discord.Permissions(0)
    officer_member.guild = guild

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = guild
    interaction.guild_id = guild.id
    interaction.user = officer_member

    preset = {"id": 3, "guild_id": guild.id, "name": "Any Audit", "channel_id": arbitrary_vc_id, "role_id": 100}

    with patch.object(database, "get_vc_presets", return_value=[preset]), \
         patch.object(database, "get_vc_preset_by_id", return_value=preset):
        view = VCPresetControlView(MagicMock(), guild, active_preset_id=3, interaction=interaction)
        authorized, reason, target_preset, channel = view.validate_action_authorization(interaction, preset=preset)
        assert authorized is True
        assert reason is None


@async_test
async def test_dropdown_switch_revalidates_commander_scope():
    """B12-F08: Dropdown selection revalidates scope and rejects unauthorized preset switch."""
    guild = MagicMock(spec=discord.Guild)
    guild.id = AUTH_GUILD_ID

    officer_vc_id = 999999999999
    vc = make_voice_channel(officer_vc_id, "Officer Lounge")
    guild.get_channel.return_value = vc

    commander_role = make_role(COMMANDER_ROLE_ID, "RONW - Commander")
    commander_member = make_member(2004, "CommanderUser3", roles=[commander_role])
    commander_member.guild_permissions = discord.Permissions(0)
    commander_member.guild = guild

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = guild
    interaction.guild_id = guild.id
    interaction.user = commander_member
    interaction.response = MagicMock()
    interaction.response.send_message = AsyncMock()

    preset_unauthorized = {"id": 99, "guild_id": guild.id, "name": "Secret Preset", "channel_id": officer_vc_id, "role_id": 100}

    dropdown = VCPresetDropdown([{"id": 1, "name": "Allowed", "channel_id": next(iter(COMMANDER_VOICE_CHANNEL_IDS)), "role_id": 100}])
    view = MagicMock()
    view.guild = guild
    view.validate_action_authorization = MagicMock(return_value=(False, "❌ Channel Restricted", None, None))
    dropdown._view = view
    dropdown._values = ["99"]

    with patch.object(database, "get_vc_preset_by_id", return_value=preset_unauthorized):
        await dropdown.callback(interaction)

        interaction.response.send_message.assert_called_once_with("❌ Channel Restricted", ephemeral=True)
        assert getattr(view, "active_preset_id", None) != 99


# ==============================================================================
# 3. B12-F09 — Member Enumeration Completeness
# ==============================================================================

@async_test
async def test_get_authoritative_guild_members_merges_and_deduplicates():
    """B12-F09: Merges cached and fetched members, deduplicating by ID."""
    guild = MagicMock(spec=discord.Guild)
    guild.id = AUTH_GUILD_ID
    guild.member_count = 3
    guild._state = MagicMock()
    guild._state.intents = MagicMock()
    guild._state.intents.members = True

    m1 = make_member(101, "Alice")
    m2_cached = make_member(102, "BobCached")
    m2_fetched = make_member(102, "BobAuthoritative")
    m3_fetched = make_member(103, "CharlieUncached")

    guild.members = [m1, m2_cached]

    async def async_fetch_gen(limit=None):
        for m in [m2_fetched, m3_fetched]:
            yield m

    guild.fetch_members = async_fetch_gen

    members_by_id, is_complete, failure_reason = await get_authoritative_guild_members(guild)
    assert is_complete is True
    assert failure_reason is None
    assert len(members_by_id) == 3
    assert set(members_by_id.keys()) == {101, 102, 103}
    assert members_by_id[102] == m2_fetched


@async_test
async def test_get_authoritative_guild_members_handles_intent_disabled():
    """B12-F09: Detects when Server Members Intent is disabled and marks unverified."""
    guild = MagicMock(spec=discord.Guild)
    guild.id = AUTH_GUILD_ID
    guild.member_count = 100
    guild._state = MagicMock()
    guild._state.intents = MagicMock()
    guild._state.intents.members = False
    guild.members = [make_member(1, "Alice")]

    async def async_fetch_forbidden(limit=None):
        raise discord.Forbidden(MagicMock(status=403), "Missing Intent")
        if False:
            yield None

    guild.fetch_members = async_fetch_forbidden

    members_by_id, is_complete, failure_reason = await get_authoritative_guild_members(guild)
    assert is_complete is False
    assert "Missing Server Members Intent" in failure_reason


# ==============================================================================
# 4. B12-F10 — Preset State Isolation
# ==============================================================================

@async_test
async def test_preset_switch_clears_audit_state():
    """B12-F10: Switching presets in dropdown clears last_missing_members and active_audit_snapshot."""
    guild = MagicMock(spec=discord.Guild)
    guild.id = AUTH_GUILD_ID

    target_preset = {"id": 10, "guild_id": guild.id, "name": "New Preset", "channel_id": next(iter(COMMANDER_VOICE_CHANNEL_IDS)), "role_id": 100}

    view = VCPresetControlView(MagicMock(), guild, active_preset_id=5)
    view.active_audit_snapshot = MagicMock()
    view.last_missing_members = [make_member(99, "OldMissing")]
    view.last_target_channel = MagicMock()
    view.current_generation = 1
    view.update_panel = AsyncMock()

    dropdown = VCPresetDropdown([{"id": 10, "name": "New Preset", "channel_id": next(iter(COMMANDER_VOICE_CHANNEL_IDS)), "role_id": 100}])
    dropdown._view = view
    dropdown._values = ["10"]

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = guild
    interaction.guild_id = guild.id

    with patch.object(database, "get_vc_preset_by_id", return_value=target_preset), \
         patch.object(view, "validate_action_authorization", return_value=(True, None, target_preset, MagicMock())):
        await dropdown.callback(interaction)

        assert view.active_preset_id == 10
        assert view.active_audit_snapshot is None
        assert view.last_missing_members == []
        assert view.last_target_channel is None
        assert view.current_generation == 2
        view.update_panel.assert_called_once()


@async_test
async def test_ping_missing_rejects_stale_audit_snapshot():
    """B12-F10: ping_missing rejects if active_audit_snapshot is stale or mismatched."""
    guild = MagicMock(spec=discord.Guild)
    guild.id = AUTH_GUILD_ID

    vc = make_voice_channel(next(iter(COMMANDER_VOICE_CHANNEL_IDS)), "VC")
    preset = {"id": 1, "guild_id": guild.id, "name": "P1", "channel_id": vc.id, "role_id": 100}

    view = VCPresetControlView(MagicMock(), guild, active_preset_id=1)
    view.current_generation = 2
    view.active_audit_snapshot = VCAuditSnapshot(
        guild_id=guild.id,
        preset_id=1,
        target_channel_id=vc.id,
        target_role_id=100,
        generation=1,  # STALE
        timestamp=discord.utils.utcnow(),
        truly_missing=[make_member(50, "MissingMember")],
        piloted_present={},
        unresolved_conflicts=[],
        is_complete=True
    )

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = guild
    interaction.guild_id = guild.id
    interaction.message = MagicMock()
    interaction.message.id = 9999
    interaction.message.embeds = [discord.Embed(title="Panel")]
    interaction.response = MagicMock()
    interaction.response.defer = AsyncMock()
    interaction.edit_original_response = AsyncMock()
    interaction.followup = MagicMock()
    interaction.followup.edit_message = AsyncMock()

    with patch.object(view, "validate_action_authorization", return_value=(True, None, preset, vc)):
        await view.ping_missing.callback(interaction)

        interaction.response.defer.assert_called_once()
        interaction.edit_original_response.assert_called_once()
        _, kwargs = interaction.edit_original_response.call_args
        embed = kwargs.get("embed")
        assert "Run 📊 Check Attendance first" in embed.footer.text


@async_test
async def test_ping_missing_filters_members_who_joined_since_audit():
    """B12-F10: ping_missing filters out members who have connected to the voice channel since audit."""
    guild = MagicMock(spec=discord.Guild)
    guild.id = AUTH_GUILD_ID

    m1 = make_member(101, "StillMissing")
    m2 = make_member(102, "JoinedLate")

    vc = make_voice_channel(next(iter(COMMANDER_VOICE_CHANNEL_IDS)), "VC", members=[m2])
    preset = {"id": 1, "guild_id": guild.id, "name": "P1", "channel_id": vc.id, "role_id": 100}

    view = VCPresetControlView(MagicMock(), guild, active_preset_id=1)
    view.current_generation = 1
    view.active_audit_snapshot = VCAuditSnapshot(
        guild_id=guild.id,
        preset_id=1,
        target_channel_id=vc.id,
        target_role_id=100,
        generation=1,
        timestamp=discord.utils.utcnow(),
        truly_missing=[m1, m2],
        piloted_present={},
        unresolved_conflicts=[],
        is_complete=True
    )

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = guild
    interaction.guild_id = guild.id
    interaction.channel = MagicMock()
    sent_msg = MagicMock()
    sent_msg.delete = AsyncMock()
    interaction.channel.send = AsyncMock(return_value=sent_msg)
    interaction.message = MagicMock()
    interaction.message.id = 9999
    interaction.message.embeds = [discord.Embed(title="Panel")]
    interaction.response = MagicMock()
    interaction.response.defer = AsyncMock()
    interaction.followup = MagicMock()
    interaction.followup.edit_message = AsyncMock()

    with patch.object(view, "validate_action_authorization", return_value=(True, None, preset, vc)):
        await view.ping_missing.callback(interaction)

        interaction.channel.send.assert_called_once()
        msg_text = interaction.channel.send.call_args[0][0]
        assert m1.mention in msg_text
        assert m2.mention not in msg_text


# ==============================================================================
# 5. B12-F11 — Interaction Lifecycle & Deferral
# ==============================================================================

@async_test
async def test_ping_missing_defers_before_slow_broadcast():
    """B12-F11: ping_missing immediately defers interaction before looping or sleeping."""
    guild = MagicMock(spec=discord.Guild)
    guild.id = AUTH_GUILD_ID

    vc = make_voice_channel(next(iter(COMMANDER_VOICE_CHANNEL_IDS)), "VC", members=[])
    preset = {"id": 1, "guild_id": guild.id, "name": "P1", "channel_id": vc.id, "role_id": 100}

    missing_members = [make_member(i, f"Missing{i}") for i in range(1, 25)]

    view = VCPresetControlView(MagicMock(), guild, active_preset_id=1)
    view.current_generation = 1
    view.active_audit_snapshot = VCAuditSnapshot(
        guild_id=guild.id,
        preset_id=1,
        target_channel_id=vc.id,
        target_role_id=100,
        generation=1,
        timestamp=discord.utils.utcnow(),
        truly_missing=missing_members,
        piloted_present={},
        unresolved_conflicts=[],
        is_complete=True
    )

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = guild
    interaction.guild_id = guild.id
    interaction.channel = MagicMock()
    sent_msg = MagicMock()
    sent_msg.delete = AsyncMock()
    interaction.channel.send = AsyncMock(return_value=sent_msg)
    interaction.message = MagicMock()
    interaction.message.id = 9999
    interaction.message.embeds = [discord.Embed(title="Panel")]
    interaction.response = MagicMock()
    interaction.response.defer = AsyncMock()
    interaction.edit_original_response = AsyncMock()
    interaction.followup = MagicMock()
    interaction.followup.edit_message = AsyncMock()

    call_order = []
    interaction.response.defer.side_effect = lambda **kwargs: call_order.append("defer")
    interaction.channel.send.side_effect = lambda *args, **kwargs: (call_order.append("send"), sent_msg)[1]

    with patch.object(view, "validate_action_authorization", return_value=(True, None, preset, vc)), \
         patch("asyncio.sleep", AsyncMock()):
        await view.ping_missing.callback(interaction)

        assert call_order[0] == "defer"
        assert "send" in call_order[1:]
        interaction.edit_original_response.assert_called_once()




@async_test
async def test_safe_edit_panel_falls_back_to_message_edit_for_ordinary_bot_message():
    """PART A: _safe_edit_panel falls back to message.edit when edit_original_response fails (ordinary bot message)."""
    guild = MagicMock(spec=discord.Guild)
    view = VCPresetControlView(MagicMock(), guild)
    
    interaction = MagicMock(spec=discord.Interaction)
    interaction.response.is_done.return_value = True
    interaction.edit_original_response = AsyncMock(side_effect=discord.HTTPException(MagicMock(), "Not an interaction response"))
    interaction.message = MagicMock()
    interaction.message.edit = AsyncMock()
    interaction.followup = MagicMock()
    interaction.followup.edit_message = AsyncMock()

    test_embed = discord.Embed(title="Panel Update")
    await view._safe_edit_panel(interaction, test_embed)

    interaction.edit_original_response.assert_called_once_with(embed=test_embed, view=view)
    interaction.message.edit.assert_called_once_with(embed=test_embed, view=view)
    interaction.followup.edit_message.assert_not_called()


@async_test
async def test_safe_edit_panel_uses_response_edit_if_not_done():
    """PART A: _safe_edit_panel uses response.edit_message if interaction is not yet responded/deferred."""
    guild = MagicMock(spec=discord.Guild)
    view = VCPresetControlView(MagicMock(), guild)

    interaction = MagicMock(spec=discord.Interaction)
    interaction.response.is_done.return_value = False
    interaction.response.edit_message = AsyncMock()
    interaction.edit_original_response = AsyncMock()

    test_embed = discord.Embed(title="Panel Update")
    await view._safe_edit_panel(interaction, test_embed)

    interaction.response.edit_message.assert_called_once_with(embed=test_embed, view=view)
    interaction.edit_original_response.assert_not_called()


@async_test
async def test_unauthorized_action_remains_private_and_does_not_defer():
    """PART A: validate_action_authorization failure replies ephemerally and avoids deferral/edits."""
    guild = MagicMock(spec=discord.Guild)
    view = VCPresetControlView(MagicMock(), guild)

    interaction = MagicMock(spec=discord.Interaction)
    interaction.response = MagicMock()
    interaction.response.send_message = AsyncMock()
    interaction.response.defer = AsyncMock()
    interaction.edit_original_response = AsyncMock()

    with patch.object(view, "validate_action_authorization", return_value=(False, "⛔ Unauthorized", None, None)):
        await view.check_attendance.callback(interaction)

        interaction.response.send_message.assert_called_once_with("⛔ Unauthorized", ephemeral=True)
        interaction.response.defer.assert_not_called()
        interaction.edit_original_response.assert_not_called()


@async_test
async def test_check_attendance_incomplete_audit_ephemeral_followup_and_no_public_send():
    """PART A: Incomplete audit sends private ephemeral followup and blocks public channel broadcast."""
    guild = MagicMock(spec=discord.Guild)
    guild.id = AUTH_GUILD_ID
    vc = make_voice_channel(next(iter(COMMANDER_VOICE_CHANNEL_IDS)), "VC", members=[])
    preset = {"id": 1, "guild_id": guild.id, "name": "P1", "channel_id": vc.id, "role_id": 100}
    role = MagicMock(spec=discord.Role)
    role.id = 100
    guild.get_role.return_value = role

    view = VCPresetControlView(MagicMock(), guild, active_preset_id=1)
    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = guild
    interaction.guild_id = guild.id
    interaction.channel = MagicMock()
    interaction.channel.send = AsyncMock()
    interaction.response = MagicMock()
    interaction.response.defer = AsyncMock()
    interaction.response.is_done.return_value = True
    interaction.edit_original_response = AsyncMock()
    interaction.followup = MagicMock()
    interaction.followup.send = AsyncMock()

    with patch.object(view, "validate_action_authorization", return_value=(True, None, preset, vc)), \
         patch("cogs.vc_audit.get_authoritative_guild_members", AsyncMock(return_value=({}, False, "Members Intent disabled"))):
        await view.check_attendance.callback(interaction)

        # Verified: private ephemeral followup sent to caller
        interaction.followup.send.assert_called_once()
        _, fup_kwargs = interaction.followup.send.call_args
        assert fup_kwargs.get("ephemeral") is True
        # Verified: public channel broadcast BLOCKED
        interaction.channel.send.assert_not_called()


@async_test
async def test_check_attendance_public_send_failure_records_error_in_footer():
    """PART A: Discord API error on public broadcast logs and updates panel footer without falsely reporting success."""
    guild = MagicMock(spec=discord.Guild)
    guild.id = AUTH_GUILD_ID
    vc = make_voice_channel(next(iter(COMMANDER_VOICE_CHANNEL_IDS)), "VC", members=[])
    preset = {"id": 1, "guild_id": guild.id, "name": "P1", "channel_id": vc.id, "role_id": 100}
    role = MagicMock(spec=discord.Role)
    role.id = 100
    guild.get_role.return_value = role

    view = VCPresetControlView(MagicMock(), guild, active_preset_id=1)
    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = guild
    interaction.guild_id = guild.id
    interaction.channel = MagicMock()
    interaction.channel.name = "general"
    interaction.channel.send = AsyncMock(side_effect=discord.HTTPException(MagicMock(), "API failure"))
    interaction.response = MagicMock()
    interaction.response.defer = AsyncMock()
    interaction.response.is_done.return_value = True
    interaction.edit_original_response = AsyncMock()

    with patch.object(view, "validate_action_authorization", return_value=(True, None, preset, vc)), \
         patch("cogs.vc_audit.get_authoritative_guild_members", AsyncMock(return_value=({}, True, None))):
        await view.check_attendance.callback(interaction)

        interaction.edit_original_response.assert_called()
        _, edit_kwargs = interaction.edit_original_response.call_args
        embed = edit_kwargs.get("embed")
        assert "Attendance evaluated, but public posting failed" in embed.footer.text
        assert "posted publicly to #general" not in embed.footer.text

# ==============================================================================
# 6. B12-F12 — Safe Deterministic Pilot Resolution
# ==============================================================================

def test_pilot_db_mapping_not_stolen_by_heuristic():
    """B12-F12: Authoritative DB mapping has strict precedence; cannot be stolen by nickname heuristic."""
    member_a = make_member(101, "Alex", display_name="Alex")
    member_b = make_member(102, "Bob", display_name="Bob")

    pilot_p = make_member(201, "pilot_user", display_name="Bob (Alex)")

    vc_members = {pilot_p}
    db_mappings = [
        {"pilot_user_id": 201, "pilot_name": "pilot_user", "member_user_id": 101, "member_name": "Alex"}
    ]

    res_b_first = resolve_piloted_attendance([member_b, member_a], vc_members, db_mappings)
    assert res_b_first.piloted_present.get(member_a) == pilot_p
    assert member_b in res_b_first.truly_missing

    res_a_first = resolve_piloted_attendance([member_a, member_b], vc_members, db_mappings)
    assert res_a_first.piloted_present.get(member_a) == pilot_p
    assert member_b in res_a_first.truly_missing


def test_db_pilot_mapped_to_multiple_missing_members_marked_unresolved():
    """B12-F12: If DB maps 1 pilot in voice to multiple missing members, mark UNRESOLVED conflict."""
    member_a = make_member(101, "Alex")
    member_b = make_member(102, "Bob")
    pilot_p = make_member(201, "SharedPilot")

    vc_members = {pilot_p}
    db_mappings = [
        {"pilot_user_id": 201, "pilot_name": "SharedPilot", "member_user_id": 101, "member_name": "Alex"},
        {"pilot_user_id": 201, "pilot_name": "SharedPilot", "member_user_id": 102, "member_name": "Bob"}
    ]

    res = resolve_piloted_attendance([member_a, member_b], vc_members, db_mappings)
    assert len(res.piloted_present) == 0
    assert len(res.truly_missing) == 0
    assert len(res.unresolved_conflicts) == 2
    conflict_members = {c["member"] for c in res.unresolved_conflicts}
    assert conflict_members == {member_a, member_b}


def test_member_mapped_to_multiple_pilots_in_vc_marked_unresolved():
    """B12-F12: If 1 member maps to multiple pilots who are BOTH in voice, mark UNRESOLVED conflict."""
    member_a = make_member(101, "Alex")
    pilot_1 = make_member(201, "Pilot1")
    pilot_2 = make_member(202, "Pilot2")

    vc_members = {pilot_1, pilot_2}
    db_mappings = [
        {"pilot_user_id": 201, "pilot_name": "Pilot1", "member_user_id": 101, "member_name": "Alex"},
        {"pilot_user_id": 202, "pilot_name": "Pilot2", "member_user_id": 101, "member_name": "Alex"}
    ]

    res = resolve_piloted_attendance([member_a], vc_members, db_mappings)
    assert len(res.piloted_present) == 0
    assert len(res.truly_missing) == 0
    assert len(res.unresolved_conflicts) == 1
    assert res.unresolved_conflicts[0]["member"] == member_a


def test_ambiguous_heuristic_pilot_matches_multiple_members_marked_unresolved():
    """B12-F12: Heuristic ambiguity (1 pilot matches multiple missing members) marks UNRESOLVED."""
    member_1 = make_member(101, "alex_one", display_name="Alex 1")
    member_2 = make_member(102, "alex_two", display_name="Alex 2")

    pilot_p = make_member(301, "pilot_alex", display_name="Alex (Pilot)")

    res = resolve_piloted_attendance([member_1, member_2], {pilot_p}, db_mappings=[])
    assert len(res.piloted_present) == 0
    assert len(res.truly_missing) == 0
    assert len(res.unresolved_conflicts) == 2


def test_unresolved_conflicts_excluded_from_ping_missing():
    """B12-F12: Unresolved conflicts are strictly excluded from truly_missing and cannot be pinged."""
    member_clear_missing = make_member(100, "ClearlyMissing")
    member_conflict = make_member(101, "ConflictMember")

    pilot_p = make_member(201, "SharedPilot")
    db_mappings = [
        {"pilot_user_id": 201, "pilot_name": "SharedPilot", "member_user_id": 101, "member_name": "ConflictMember"},
        {"pilot_user_id": 201, "pilot_name": "SharedPilot", "member_user_id": 102, "member_name": "OtherMember"}
    ]

    res = resolve_piloted_attendance([member_clear_missing, member_conflict], {pilot_p}, db_mappings)
    assert res.truly_missing == [member_clear_missing]
    assert member_conflict not in res.truly_missing
    assert len(res.unresolved_conflicts) >= 1


def test_pilot_matching_deterministic_across_shuffled_inputs():
    """B12-F12: Deterministic results regardless of candidate_missing input ordering."""
    m1 = make_member(10, "Alpha", display_name="Alpha (SinX)")
    m2 = make_member(20, "Beta", display_name="Beta")
    m3 = make_member(30, "Gamma", display_name="Gamma")

    p1 = make_member(100, "PilotAlpha", display_name="Pilot: Alpha")
    p2 = make_member(200, "PilotBeta", display_name="Beta (Pilot)")

    vc_members = {p1, p2}
    db_mappings = [{"pilot_user_id": 100, "pilot_name": "PilotAlpha", "member_user_id": 10, "member_name": "Alpha"}]

    order_1 = [m1, m2, m3]
    order_2 = [m3, m2, m1]
    order_3 = [m2, m3, m1]

    res_1 = resolve_piloted_attendance(order_1, vc_members, db_mappings)
    res_2 = resolve_piloted_attendance(order_2, vc_members, db_mappings)
    res_3 = resolve_piloted_attendance(order_3, vc_members, db_mappings)

    assert res_1.piloted_present == res_2.piloted_present == res_3.piloted_present
    assert res_1.truly_missing == res_2.truly_missing == res_3.truly_missing
    assert res_1.unresolved_conflicts == res_2.unresolved_conflicts == res_3.unresolved_conflicts
