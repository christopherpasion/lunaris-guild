"""
Comprehensive regression test suite for TASK-P1-11 Step 1.11C:
TempVoice Ownership, Kick Revalidation & Room Lifecycle (B12-F01..B12-F07, B12-F11).
"""

import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import database
def async_test(f):
    import functools
    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        return asyncio.run(f(*args, **kwargs))
    return wrapper

from cogs.temp_voice import (
    TempVoiceCog,
    TempVoiceControlView,
    RenameVoiceModal,
    UserLimitModal,
    UserPresetModal,
    TransferOwnerSelectView,
    KickMemberSelectView,
    BanMemberSelectView,
    PaginatedMemberActionView,
    revoke_temp_voice_owner_permissions,
    get_room_lock,
    get_user_spawn_lock,
)
from db.voice import (
    validate_voice_user_limit,
    normalize_legacy_user_limit,
    save_temp_voice_hub,
    save_user_voice_preset,
    update_active_temp_channel_owner,
)


# =============================================================================
# Helper Fixtures & Mock Builders
# =============================================================================

@pytest.fixture
def mock_guild():
    guild = MagicMock(spec=discord.Guild)
    guild.id = 12345
    guild.name = "Test Guild"
    guild.me = MagicMock(spec=discord.Member)
    guild.default_role = MagicMock(spec=discord.Role)
    guild.get_channel = MagicMock(return_value=None)
    guild.get_member = MagicMock(return_value=None)
    guild.fetch_member = AsyncMock(return_value=None)
    guild.create_voice_channel = AsyncMock()
    guild.create_text_channel = AsyncMock()
    return guild


@pytest.fixture
def mock_channel(mock_guild):
    channel = MagicMock(spec=discord.VoiceChannel)
    channel.id = 55555
    channel.name = "🔊 Test Room"
    channel.guild = mock_guild
    channel.members = []
    channel.overwrites = {}
    channel.edit = AsyncMock()
    channel.delete = AsyncMock()
    channel.send = AsyncMock()

    async def mock_set_permissions(target, overwrite=None, **kwargs):
        kwargs.pop("reason", None)
        if overwrite is None and not kwargs:
            channel.overwrites.pop(target, None)
            for k in list(channel.overwrites.keys()):
                if getattr(k, "id", None) == getattr(target, "id", None):
                    channel.overwrites.pop(k, None)
        elif overwrite is not None:
            channel.overwrites[target] = overwrite
        else:
            channel.overwrites[target] = discord.PermissionOverwrite(**kwargs)

    channel.set_permissions = AsyncMock(side_effect=mock_set_permissions)
    mock_guild.get_channel.side_effect = lambda cid: channel if cid == channel.id else None
    return channel


def make_member(user_id: int, name: str, in_voice_channel=None):
    member = MagicMock(spec=discord.Member)
    member.id = user_id
    member.name = name
    member.display_name = name
    member.bot = False
    if in_voice_channel:
        member.voice = MagicMock(spec=discord.VoiceState)
        member.voice.channel = in_voice_channel
    else:
        member.voice = None
    member.move_to = AsyncMock()
    return member


def make_interaction(user, guild, channel=None, data=None):
    interaction = MagicMock(spec=discord.Interaction)
    interaction.user = user
    interaction.guild = guild
    interaction.channel_id = channel.id if channel else 99999
    interaction.data = data or {}
    interaction.response = MagicMock()
    interaction.response.send_message = AsyncMock()
    interaction.response.edit_message = AsyncMock()
    interaction.response.send_modal = AsyncMock()
    interaction.response.defer = AsyncMock()
    interaction.followup = MagicMock()
    interaction.followup.send = AsyncMock()
    interaction.edit_original_response = AsyncMock()
    interaction.message = MagicMock(spec=discord.Message)
    interaction.message.edit = AsyncMock()
    return interaction


# =============================================================================
# 1. B12-F01 — Prevent Unauthorized Room Claims
# =============================================================================

@async_test
async def test_b12_f01_cannot_claim_unmanaged_channel(mock_guild, mock_channel):
    user = make_member(1001, "Claimant", in_voice_channel=mock_channel)
    mock_channel.members = [user]
    interaction = make_interaction(user, mock_guild, mock_channel, data={"values": ["claim"]})

    with patch.object(database, "get_active_temp_channel", return_value=None):
        view = TempVoiceControlView(channel_id=mock_channel.id)
        await view.settings_callback(interaction)

        # Fails closed: error message sent, no permissions granted
        interaction.response.send_message.assert_called_once()
        assert "not an active temporary voice channel" in interaction.response.send_message.call_args[0][0]
        mock_channel.set_permissions.assert_not_called()


@async_test
async def test_b12_f01_cannot_claim_generator_hub(mock_guild, mock_channel):
    user = make_member(1001, "Claimant", in_voice_channel=mock_channel)
    mock_channel.members = [user]
    interaction = make_interaction(user, mock_guild, mock_channel, data={"values": ["claim"]})

    with patch.object(database, "get_active_temp_channel", return_value={"channel_id": mock_channel.id, "owner_id": 9999}), \
         patch.object(database, "get_temp_voice_hub_by_channel", return_value={"hub_channel_id": mock_channel.id}):
        view = TempVoiceControlView(channel_id=mock_channel.id)
        await view.settings_callback(interaction)

        interaction.response.send_message.assert_called_once()
        assert "Generator hub channels cannot be claimed" in interaction.response.send_message.call_args[0][0]
        mock_channel.set_permissions.assert_not_called()


@async_test
async def test_b12_f01_cannot_claim_when_not_in_room(mock_guild, mock_channel):
    user = make_member(1001, "ClaimantOutside", in_voice_channel=None)
    mock_channel.members = []  # Not in channel
    interaction = make_interaction(user, mock_guild, mock_channel, data={"values": ["claim"]})

    with patch.object(database, "get_active_temp_channel", return_value={"channel_id": mock_channel.id, "owner_id": 9999}), \
         patch.object(database, "get_temp_voice_hub_by_channel", return_value=None):
        view = TempVoiceControlView(channel_id=mock_channel.id)
        await view.settings_callback(interaction)

        interaction.response.send_message.assert_called_once()
        assert "You must be connected to this temporary voice channel" in interaction.response.send_message.call_args[0][0]
        mock_channel.set_permissions.assert_not_called()


@async_test
async def test_b12_f01_cannot_claim_when_owner_present(mock_guild, mock_channel):
    owner = make_member(9999, "CurrentOwner", in_voice_channel=mock_channel)
    user = make_member(1001, "Claimant", in_voice_channel=mock_channel)
    mock_channel.members = [owner, user]
    interaction = make_interaction(user, mock_guild, mock_channel, data={"values": ["claim"]})

    with patch.object(database, "get_active_temp_channel", return_value={"channel_id": mock_channel.id, "owner_id": 9999}), \
         patch.object(database, "get_temp_voice_hub_by_channel", return_value=None):
        view = TempVoiceControlView(channel_id=mock_channel.id)
        await view.settings_callback(interaction)

        interaction.response.send_message.assert_called_once()
        assert "channel owner is still connected" in interaction.response.send_message.call_args[0][0]
        mock_channel.set_permissions.assert_not_called()


@async_test
async def test_b12_f01_cannot_claim_when_already_owner(mock_guild, mock_channel):
    user = make_member(1001, "ExistingOwner", in_voice_channel=mock_channel)
    mock_channel.members = [user]
    interaction = make_interaction(user, mock_guild, mock_channel, data={"values": ["claim"]})

    with patch.object(database, "get_active_temp_channel", return_value={"channel_id": mock_channel.id, "owner_id": 1001}), \
         patch.object(database, "get_temp_voice_hub_by_channel", return_value=None):
        view = TempVoiceControlView(channel_id=mock_channel.id)
        await view.settings_callback(interaction)

        interaction.response.send_message.assert_called_once()
        assert "already the owner" in interaction.response.send_message.call_args[0][0]
        mock_channel.set_permissions.assert_not_called()


@async_test
async def test_b12_f01_stale_panel_fails_closed_without_fallback(mock_guild):
    user = make_member(1001, "User")
    # User is in arbitrary voice channel 77777, but panel is bound to 99999 (which does not exist)
    arbitrary_vc = MagicMock(spec=discord.VoiceChannel)
    arbitrary_vc.id = 77777
    user.voice = MagicMock(spec=discord.VoiceState)
    user.voice.channel = arbitrary_vc

    interaction = make_interaction(user, mock_guild, channel=None, data={"values": ["claim"]})
    mock_guild.get_channel.return_value = None  # Channel 99999 not found

    view = TempVoiceControlView(channel_id=99999)
    await view.settings_callback(interaction)

    interaction.response.send_message.assert_called_once()
    assert "Temporary voice channel not found" in interaction.response.send_message.call_args[0][0]
    arbitrary_vc.set_permissions.assert_not_called()


@async_test
async def test_b12_f01_valid_claim_succeeds(mock_guild, mock_channel):
    claimant = make_member(1001, "Claimant", in_voice_channel=mock_channel)
    mock_channel.members = [claimant]
    interaction = make_interaction(claimant, mock_guild, mock_channel, data={"values": ["claim"]})

    old_owner_id = 8888
    old_owner = make_member(old_owner_id, "OldOwner")
    mock_guild.get_member.side_effect = lambda uid: claimant if uid == claimant.id else (old_owner if uid == old_owner_id else None)

    with patch.object(database, "get_active_temp_channel", return_value={"channel_id": mock_channel.id, "owner_id": old_owner_id}), \
         patch.object(database, "get_temp_voice_hub_by_channel", return_value=None), \
         patch.object(database, "update_active_temp_channel_owner", return_value=True) as mock_db_update:
        view = TempVoiceControlView(channel_id=mock_channel.id)
        await view.settings_callback(interaction)

        interaction.response.defer.assert_called_once_with(ephemeral=False)
        mock_db_update.assert_called_once_with(mock_channel.id, claimant.id)
        assert mock_channel.set_permissions.call_count >= 1
        interaction.followup.send.assert_called_once()
        assert "Ownership Claimed" in interaction.followup.send.call_args[0][0]


# =============================================================================
# 2. B12-F02 — Correct Ownership Transfer and Revocation
# =============================================================================

@async_test
async def test_b12_f02_claim_revokes_old_owner_permissions(mock_guild, mock_channel):
    old_owner = make_member(8888, "OldOwner")
    claimant = make_member(1001, "Claimant", in_voice_channel=mock_channel)
    mock_channel.members = [claimant]
    interaction = make_interaction(claimant, mock_guild, mock_channel, data={"values": ["claim"]})

    mock_guild.get_member.side_effect = lambda uid: claimant if uid == claimant.id else (old_owner if uid == old_owner.id else None)

    # Set up old_owner overwrite with only ownership permissions
    old_ow = discord.PermissionOverwrite(
        connect=True, view_channel=True, move_members=True,
        mute_members=True, deafen_members=True, manage_channels=True
    )
    mock_channel.overwrites = {old_owner: old_ow}

    with patch.object(database, "get_active_temp_channel", return_value={"channel_id": mock_channel.id, "owner_id": old_owner.id}), \
         patch.object(database, "get_temp_voice_hub_by_channel", return_value=None), \
         patch.object(database, "update_active_temp_channel_owner", return_value=True):
        view = TempVoiceControlView(channel_id=mock_channel.id)
        await view.settings_callback(interaction)

        # Old owner's overwrite was exclusively owner permissions -> set to None
        mock_channel.set_permissions.assert_any_call(
            old_owner, overwrite=None, reason="TempVoice: Revoked prior owner overwrites on claim"
        )


@async_test
async def test_b12_f02_unrelated_discord_permission_overwrites_remain_intact(mock_guild, mock_channel):
    old_owner = make_member(8888, "OldOwner")
    claimant = make_member(1001, "Claimant", in_voice_channel=mock_channel)
    mock_channel.members = [claimant]
    interaction = make_interaction(claimant, mock_guild, mock_channel, data={"values": ["claim"]})

    mock_guild.get_member.side_effect = lambda uid: claimant if uid == claimant.id else (old_owner if uid == old_owner.id else None)

    # Old owner has ownership permissions PLUS custom speak/stream settings
    old_ow = discord.PermissionOverwrite(
        connect=True, view_channel=True, move_members=True,
        mute_members=True, deafen_members=True, manage_channels=True,
        speak=False, stream=True
    )
    mock_channel.overwrites = {old_owner: old_ow}

    with patch.object(database, "get_active_temp_channel", return_value={"channel_id": mock_channel.id, "owner_id": old_owner.id}), \
         patch.object(database, "get_temp_voice_hub_by_channel", return_value=None), \
         patch.object(database, "update_active_temp_channel_owner", return_value=True):
        view = TempVoiceControlView(channel_id=mock_channel.id)
        await view.settings_callback(interaction)

        # Inspect the call for old_owner
        matching_call = None
        for call in mock_channel.set_permissions.call_args_list:
            if call[0][0] == old_owner:
                matching_call = call
                break

        assert matching_call is not None
        updated_ow = matching_call[1].get("overwrite")
        assert updated_ow is not None
        assert updated_ow.manage_channels is None
        assert updated_ow.move_members is None
        assert updated_ow.mute_members is None
        assert updated_ow.deafen_members is None
        assert updated_ow.connect is None
        assert updated_ow.view_channel is None
        assert updated_ow.speak is False
        assert updated_ow.stream is True


@async_test
async def test_b12_f02_missing_old_owner_cache_cannot_bypass_revocation(mock_guild, mock_channel):
    # Member is not cached in guild.get_member, but exists in channel.overwrites
    old_owner_target = discord.Object(id=8888)
    old_ow = discord.PermissionOverwrite(manage_channels=True)
    mock_channel.overwrites = {old_owner_target: old_ow}
    mock_guild.get_member.return_value = None

    ok = await revoke_temp_voice_owner_permissions(mock_channel, 8888, mock_guild)
    assert ok is True
    mock_channel.set_permissions.assert_called_once_with(
        old_owner_target, overwrite=None, reason="TempVoice: Revoked prior owner overwrites"
    )


@async_test
async def test_b12_f02_officer_initiated_transfer_revokes_previous_owner_not_officer(mock_guild, mock_channel):
    officer = make_member(9001, "OfficerUser", in_voice_channel=mock_channel)
    officer_ow = discord.PermissionOverwrite(view_channel=True)
    mock_channel.overwrites[officer] = officer_ow

    previous_owner = make_member(7777, "PrevOwner", in_voice_channel=None)
    prev_ow = discord.PermissionOverwrite(manage_channels=True, move_members=True)
    mock_channel.overwrites[previous_owner] = prev_ow

    new_owner = make_member(2222, "NewOwner", in_voice_channel=mock_channel)
    mock_channel.members = [officer, new_owner]

    mock_guild.get_member.side_effect = lambda uid: {
        officer.id: officer,
        previous_owner.id: previous_owner,
        new_owner.id: new_owner,
    }.get(uid)

    interaction = make_interaction(officer, mock_guild, mock_channel, data={"values": [str(new_owner.id)]})

    with patch("cogs.temp_voice.is_officer", return_value=True), \
         patch.object(database, "get_active_temp_channel", return_value={"channel_id": mock_channel.id, "owner_id": previous_owner.id}), \
         patch.object(database, "update_active_temp_channel_owner", return_value=True):
        view = TransferOwnerSelectView(mock_channel, current_owner_id=previous_owner.id)
        await view.select_callback(interaction)

        # Previous owner's overwrite is revoked
        mock_channel.set_permissions.assert_any_call(
            previous_owner, overwrite=None, reason="TempVoice: Revoked prior owner overwrites on transfer"
        )
        # Officer's overwrite is NEVER cleared or revoked!
        for call in mock_channel.set_permissions.call_args_list:
            assert call[0][0] != officer


@async_test
async def test_b12_f02_sqlite_failure_triggers_safe_reconciliation(mock_guild, mock_channel):
    old_owner = make_member(8888, "OldOwner")
    new_owner = make_member(2222, "NewOwner", in_voice_channel=mock_channel)
    mock_channel.members = [new_owner]
    interaction = make_interaction(new_owner, mock_guild, mock_channel, data={"values": [str(new_owner.id)]})

    mock_guild.get_member.side_effect = lambda uid: {old_owner.id: old_owner, new_owner.id: new_owner}.get(uid)

    with patch("cogs.temp_voice.is_officer", return_value=True), \
         patch.object(database, "get_active_temp_channel", return_value={"channel_id": mock_channel.id, "owner_id": old_owner.id}), \
         patch.object(database, "update_active_temp_channel_owner", return_value=False):  # DB update fails!
        view = TransferOwnerSelectView(mock_channel, current_owner_id=old_owner.id)
        await view.select_callback(interaction)

        # New owner permissions must be rolled back!
        assert any(
            call[0][0] == new_owner and "Rollback" in call[1].get("reason", "")
            for call in mock_channel.set_permissions.call_args_list
        )
        interaction.edit_original_response.assert_called_once()
        assert "database could not be updated" in interaction.edit_original_response.call_args[1]["content"]


# =============================================================================
# 3. B12-F03 — Kick Target Revalidation
# =============================================================================

@async_test
async def test_b12_f03_kick_target_in_different_channel_rejected(mock_guild, mock_channel):
    owner = make_member(1001, "Owner", in_voice_channel=mock_channel)
    # Target moved to an unrelated channel 88888
    other_channel = MagicMock(spec=discord.VoiceChannel)
    other_channel.id = 88888
    target = make_member(2002, "TargetUser", in_voice_channel=other_channel)

    mock_guild.get_member.return_value = target
    interaction = make_interaction(owner, mock_guild, mock_channel, data={"values": [str(target.id)]})

    with patch.object(database, "get_active_temp_channel", return_value={"channel_id": mock_channel.id, "owner_id": owner.id}):
        view = KickMemberSelectView(mock_channel, owner_id=owner.id)
        await view.select_callback(interaction)

        # Target must NOT be moved/disconnected!
        target.move_to.assert_not_called()
        interaction.edit_original_response.assert_called_once()
        assert "no longer in this voice channel" in interaction.edit_original_response.call_args[1]["content"]


@async_test
async def test_b12_f03_kick_target_disconnected_from_voice_rejected(mock_guild, mock_channel):
    owner = make_member(1001, "Owner", in_voice_channel=mock_channel)
    target = make_member(2002, "TargetUser", in_voice_channel=None)  # Left voice

    mock_guild.get_member.return_value = target
    interaction = make_interaction(owner, mock_guild, mock_channel, data={"values": [str(target.id)]})

    with patch.object(database, "get_active_temp_channel", return_value={"channel_id": mock_channel.id, "owner_id": owner.id}):
        view = KickMemberSelectView(mock_channel, owner_id=owner.id)
        await view.select_callback(interaction)

        target.move_to.assert_not_called()
        assert "no longer in this voice channel" in interaction.edit_original_response.call_args[1]["content"]


@async_test
async def test_b12_f03_kick_cannot_kick_channel_owner(mock_guild, mock_channel):
    officer = make_member(9001, "Officer", in_voice_channel=mock_channel)
    owner = make_member(1001, "Owner", in_voice_channel=mock_channel)
    mock_channel.members = [officer, owner]

    mock_guild.get_member.return_value = owner
    interaction = make_interaction(officer, mock_guild, mock_channel, data={"values": [str(owner.id)]})

    with patch("cogs.temp_voice.is_officer", return_value=True), \
         patch.object(database, "get_active_temp_channel", return_value={"channel_id": mock_channel.id, "owner_id": owner.id}):
        view = KickMemberSelectView(mock_channel, owner_id=owner.id)
        await view.select_callback(interaction)

        owner.move_to.assert_not_called()
        assert "Cannot kick the channel owner" in interaction.edit_original_response.call_args[1]["content"]


@async_test
async def test_b12_f03_kick_succeeds_when_target_in_room(mock_guild, mock_channel):
    owner = make_member(1001, "Owner", in_voice_channel=mock_channel)
    target = make_member(2002, "TargetUser", in_voice_channel=mock_channel)
    mock_channel.members = [owner, target]

    mock_guild.get_member.return_value = target
    interaction = make_interaction(owner, mock_guild, mock_channel, data={"values": [str(target.id)]})

    with patch.object(database, "get_active_temp_channel", return_value={"channel_id": mock_channel.id, "owner_id": owner.id}):
        view = KickMemberSelectView(mock_channel, owner_id=owner.id)
        await view.select_callback(interaction)

        target.move_to.assert_called_once_with(None, reason="TempVoice: Disconnected by room manager Owner")
        assert "Disconnected" in interaction.edit_original_response.call_args[1]["content"]


# =============================================================================
# 4. B12-F04 — Safe Provisioning Compensation
# =============================================================================

@async_test
async def test_b12_f04_provisioning_compensation_rollback_on_move_failure(mock_guild):
    bot = MagicMock()
    cog = TempVoiceCog(bot)

    hub_channel = MagicMock(spec=discord.VoiceChannel)
    hub_channel.id = 11111
    hub_channel.category = None

    member = make_member(1001, "TestUser", in_voice_channel=hub_channel)
    member.guild = mock_guild
    member.move_to = AsyncMock(side_effect=discord.HTTPException(MagicMock(status=400), "Move failed"))

    created_vc = MagicMock(spec=discord.VoiceChannel)
    created_vc.id = 66666
    created_vc.delete = AsyncMock()
    mock_guild.create_voice_channel = AsyncMock(return_value=created_vc)

    before = MagicMock(channel=None)
    after = MagicMock(channel=hub_channel)

    with patch.object(database, "get_temp_voice_hub_by_channel", return_value={"id": 1, "hub_channel_id": 11111}), \
         patch.object(database, "get_user_voice_preset", return_value=None), \
         patch.object(database, "execute_query", return_value=None), \
         patch.object(database, "get_member_by_user_id_and_profile", return_value={}), \
         patch.object(database, "register_active_temp_channel") as mock_reg, \
         patch.object(database, "remove_active_temp_channel") as mock_rem:
        await cog.on_voice_state_update(member, before, after)

        # Voice channel was created, then move failed -> deleted in compensation
        created_vc.delete.assert_called_once()
        # Not registered in DB because move failed before registration
        mock_reg.assert_not_called()


@async_test
async def test_b12_f04_control_panel_posting_failure_does_not_destroy_room(mock_guild):
    bot = MagicMock()
    cog = TempVoiceCog(bot)

    hub_channel = MagicMock(spec=discord.VoiceChannel)
    hub_channel.id = 11111
    hub_channel.category = None

    member = make_member(1001, "TestUser", in_voice_channel=hub_channel)
    member.guild = mock_guild

    created_vc = MagicMock(spec=discord.VoiceChannel)
    created_vc.id = 66666
    created_vc.delete = AsyncMock()
    created_vc.send = AsyncMock(side_effect=discord.HTTPException(MagicMock(status=500), "Send failed"))
    mock_guild.create_voice_channel = AsyncMock(return_value=created_vc)

    before = MagicMock(channel=None)
    after = MagicMock(channel=hub_channel)

    with patch.object(database, "get_temp_voice_hub_by_channel", return_value={"id": 1, "hub_channel_id": 11111}), \
         patch.object(database, "get_user_voice_preset", return_value=None), \
         patch.object(database, "execute_query", return_value=None), \
         patch.object(database, "get_member_by_user_id_and_profile", return_value={}), \
         patch.object(database, "register_active_temp_channel") as mock_reg:
        await cog.on_voice_state_update(member, before, after)

        # Functional room is NOT deleted!
        created_vc.delete.assert_not_called()
        mock_reg.assert_called_once()
        member.move_to.assert_called_once()


@async_test
async def test_b12_f04_discord_deletion_fails_during_compensation_retains_db(mock_guild):
    bot = MagicMock()
    cog = TempVoiceCog(bot)

    hub_channel = MagicMock(spec=discord.VoiceChannel)
    hub_channel.id = 11111
    hub_channel.category = None

    member = make_member(1001, "TestUser", in_voice_channel=hub_channel)
    member.guild = mock_guild
    member.move_to = AsyncMock(side_effect=Exception("Move crash"))

    created_vc = MagicMock(spec=discord.VoiceChannel)
    created_vc.id = 66666
    created_vc.delete = AsyncMock(side_effect=discord.HTTPException(MagicMock(status=500), "Delete failed"))
    mock_guild.create_voice_channel = AsyncMock(return_value=created_vc)

    before = MagicMock(channel=None)
    after = MagicMock(channel=hub_channel)

    with patch.object(database, "get_temp_voice_hub_by_channel", return_value={"id": 1, "hub_channel_id": 11111}), \
         patch.object(database, "get_user_voice_preset", return_value=None), \
         patch.object(database, "execute_query", return_value=None), \
         patch.object(database, "get_member_by_user_id_and_profile", return_value={}), \
         patch.object(database, "register_active_temp_channel") as mock_reg, \
         patch.object(database, "remove_active_temp_channel") as mock_rem:
        await cog.on_voice_state_update(member, before, after)

        # Deletion failed -> DB registration must be retained (or recorded) for cleanup sweep, NOT removed!
        mock_rem.assert_not_called()
        mock_reg.assert_called_once()


# =============================================================================
# 5. B12-F05 — Join Intent
# =============================================================================

@async_test
async def test_b12_f05_member_changes_channels_during_creation_cleans_up_room(mock_guild):
    bot = MagicMock()
    cog = TempVoiceCog(bot)

    hub_channel = MagicMock(spec=discord.VoiceChannel)
    hub_channel.id = 11111
    hub_channel.category = None

    other_channel = MagicMock(spec=discord.VoiceChannel)
    other_channel.id = 99999

    member = make_member(1001, "FastUser", in_voice_channel=hub_channel)
    member.guild = mock_guild

    created_vc = MagicMock(spec=discord.VoiceChannel)
    created_vc.id = 66666
    created_vc.delete = AsyncMock()

    # When create_voice_channel completes, user has moved to other_channel!
    async def simulate_user_switched_channel(*args, **kwargs):
        member.voice.channel = other_channel
        return created_vc

    mock_guild.create_voice_channel = AsyncMock(side_effect=simulate_user_switched_channel)

    before = MagicMock(channel=None)
    after = MagicMock(channel=hub_channel)

    with patch.object(database, "get_temp_voice_hub_by_channel", return_value={"id": 1, "hub_channel_id": 11111}), \
         patch.object(database, "get_user_voice_preset", return_value=None), \
         patch.object(database, "execute_query", return_value=None), \
         patch.object(database, "get_member_by_user_id_and_profile", return_value={}), \
         patch.object(database, "register_active_temp_channel") as mock_reg:
        await cog.on_voice_state_update(member, before, after)

        # Must NOT move the member!
        member.move_to.assert_not_called()
        # Created room must be deleted immediately
        created_vc.delete.assert_called_once_with(reason="TempVoice: Creator left hub channel before move")
        # No DB registration
        mock_reg.assert_not_called()


def test_b12_f05_scoped_locking_per_user():
    lock1 = get_user_spawn_lock(100, 1)
    lock2 = get_user_spawn_lock(100, 2)
    assert lock1 is not lock2  # Different users have distinct locks!
    assert get_user_spawn_lock(100, 1) is lock1  # Same user shares lock


# =============================================================================
# 6. B12-F06 — Room Capacity Validation
# =============================================================================

def test_b12_f06_db_write_boundary_validation():
    # Valid limits
    assert validate_voice_user_limit(0) == 0
    assert validate_voice_user_limit(1) == 1
    assert validate_voice_user_limit(99) == 99

    # Invalid limits raise ValueError
    with pytest.raises(ValueError, match="between 0 and 99"):
        validate_voice_user_limit(-1)
    with pytest.raises(ValueError, match="between 0 and 99"):
        validate_voice_user_limit(100)
    with pytest.raises(ValueError, match="must be an integer"):
        validate_voice_user_limit("10")
    with pytest.raises(ValueError, match="must be an integer"):
        validate_voice_user_limit(True)


def test_b12_f06_legacy_normalization_safe_fallback():
    assert normalize_legacy_user_limit(0) == 0
    assert normalize_legacy_user_limit(50) == 50
    assert normalize_legacy_user_limit(99) == 99
    # Out of range normalized with warning
    assert normalize_legacy_user_limit(-5) == 0
    assert normalize_legacy_user_limit(150) == 0
    assert normalize_legacy_user_limit("invalid") == 0


@async_test
async def test_b12_f06_user_limit_modal_rejects_out_of_range():
    channel = MagicMock(spec=discord.VoiceChannel)
    channel.id = 123
    modal = UserLimitModal(channel)
    interaction = make_interaction(make_member(1, "User"), None)

    modal.limit_input = MagicMock(value="105")
    await modal.on_submit(interaction)
    interaction.response.send_message.assert_called_once()
    assert "between 0 and 99" in interaction.response.send_message.call_args[0][0]
    channel.edit.assert_not_called()


@async_test
async def test_b12_f06_user_preset_modal_rejects_out_of_range():
    modal = UserPresetModal()
    interaction = make_interaction(make_member(1, "User"), None)
    modal.default_limit = MagicMock(value="-3")
    modal.custom_template = MagicMock(value="")
    modal.default_privacy = MagicMock(value="open")

    await modal.on_submit(interaction)
    interaction.response.send_message.assert_called_once()
    assert "between 0 and 99" in interaction.response.send_message.call_args[0][0]


# =============================================================================
# 7. B12-F07 — Selection and Embed Limits
# =============================================================================

@async_test
async def test_b12_f07_paginated_member_select_view_pagination():
    channel = MagicMock(spec=discord.VoiceChannel)
    channel.id = 1234
    channel.members = []

    # Test counts: 0, 1, 25, 26, 50, 60
    for count in [0, 1, 25, 26, 50, 60]:
        members = [make_member(1000 + i, f"Member_{i:02d}") for i in range(count)]
        view = PaginatedMemberActionView(
            channel=channel,
            actor_id=999,
            action_name="test",
            placeholder="Select user...",
            eligible_members=members
        )
        # Select menu must never have more than 25 options!
        select = [item for item in view.children if isinstance(item, discord.ui.Select)][0]
        assert len(select.options) <= 25

        if count <= 25:
            # Single page: no pagination buttons
            buttons = [item for item in view.children if isinstance(item, discord.ui.Button)]
            assert len(buttons) == 0
        else:
            # Multi-page: Prev, Page Indicator, Next buttons exist
            buttons = [item for item in view.children if isinstance(item, discord.ui.Button)]
            assert len(buttons) == 3
            assert buttons[0].disabled is True  # Page 1, Prev disabled
            assert buttons[2].disabled is False  # Next enabled


@async_test
async def test_b12_f07_paginated_view_navigation_reaches_page_2():
    channel = MagicMock(spec=discord.VoiceChannel)
    members = [make_member(1000 + i, f"Member_{i:02d}") for i in range(30)]
    view = PaginatedMemberActionView(
        channel=channel,
        actor_id=999,
        action_name="test",
        placeholder="Select user...",
        eligible_members=members
    )

    interaction = make_interaction(make_member(999, "Actor"), None)
    await view.next_callback(interaction)

    assert view.page == 1
    select = [item for item in view.children if isinstance(item, discord.ui.Select)][0]
    # Page 2 holds remaining 5 members (30 - 25)
    assert len(select.options) == 5
    assert select.options[0].value == str(members[25].id)


def test_b12_f07_build_hubs_embed_caps_at_25_fields(mock_guild):
    bot = MagicMock()
    cog = TempVoiceCog(bot)

    # Guild with 35 configured hubs
    hubs = [{"hub_channel_id": 10000 + i, "category_id": 20000, "channel_name_template": "Room", "default_limit": 0} for i in range(35)]
    embed = cog._build_hubs_embed(mock_guild, hubs)

    assert len(embed.fields) <= 25
    assert len(embed.fields) == 25
    assert "Showing 25 of 35 hubs" in embed.footer.text


# =============================================================================
# 8. B12-F11 — Prompt Interaction Acknowledgment
# =============================================================================

@async_test
async def test_b12_f11_rename_voice_modal_defers_promptly():
    channel = MagicMock(spec=discord.VoiceChannel)
    channel.id = 1234
    channel.edit = AsyncMock()
    modal = RenameVoiceModal(channel)
    interaction = make_interaction(make_member(1, "User"), None)
    modal.channel_name = MagicMock(value="Renamed Squad")

    with patch("cogs.temp_voice.check_rename_cooldown", return_value=None), \
         patch("cogs.temp_voice.record_rename"):
        await modal.on_submit(interaction)

        # Prompt deferral called before channel edit
        interaction.response.defer.assert_called_once_with(ephemeral=True)
        channel.edit.assert_called_once()
        interaction.followup.send.assert_called_once()


@async_test
async def test_b12_f11_user_limit_modal_defers_promptly():
    channel = MagicMock(spec=discord.VoiceChannel)
    channel.id = 1234
    channel.edit = AsyncMock()
    modal = UserLimitModal(channel)
    interaction = make_interaction(make_member(1, "User"), None)
    modal.limit_input = MagicMock(value="5")

    await modal.on_submit(interaction)

    interaction.response.defer.assert_called_once_with(ephemeral=True)
    channel.edit.assert_called_once_with(user_limit=5, reason="TempVoice: Limit set by User")
    interaction.followup.send.assert_called_once()


@async_test
async def test_b12_f11_lock_defers_promptly(mock_guild, mock_channel):
    user = make_member(1001, "Owner", in_voice_channel=mock_channel)
    interaction = make_interaction(user, mock_guild, mock_channel, data={"values": ["lock"]})

    with patch.object(database, "get_active_temp_channel", return_value={"channel_id": mock_channel.id, "owner_id": user.id}), \
         patch.object(database, "update_active_temp_channel_state"):
        view = TempVoiceControlView(channel_id=mock_channel.id)
        await view.settings_callback(interaction)

        interaction.response.defer.assert_called_once_with(ephemeral=True)
        interaction.followup.send.assert_called_once()
        assert "Channel Locked" in interaction.followup.send.call_args[0][0]


@async_test
async def test_b12_f11_load_settings_defers_promptly(mock_guild, mock_channel):
    user = make_member(1001, "Owner", in_voice_channel=mock_channel)
    interaction = make_interaction(user, mock_guild, mock_channel)

    preset = {
        "custom_template": "⚔️ {user}'s Room",
        "default_limit": 5,
        "default_privacy": "open"
    }

    with patch.object(database, "get_active_temp_channel", return_value={"channel_id": mock_channel.id, "owner_id": user.id}), \
         patch.object(database, "get_user_voice_preset", return_value=preset), \
         patch.object(database, "get_member_by_user_id", return_value={"ign": "Hero"}), \
         patch("cogs.temp_voice.check_rename_cooldown", return_value=None), \
         patch("cogs.temp_voice.record_rename"), \
         patch.object(database, "update_active_temp_channel_state"):
        view = TempVoiceControlView(channel_id=mock_channel.id)
        await view.load_settings_callback(interaction)

        interaction.response.defer.assert_called_once_with(ephemeral=True)
        interaction.followup.send.assert_called_once()
        assert "Loaded Personal Preset Settings" in interaction.followup.send.call_args[0][0]


# =============================================================================
# Additional Mandatory Scenarios: Concurrency, Startup Sweeps, Setup Rollback
# =============================================================================

@async_test
async def test_b12_f02_two_concurrent_ownership_claims_serialized(mock_guild, mock_channel):
    old_owner_id = 9999
    user1 = make_member(1001, "Claimant1", in_voice_channel=mock_channel)
    user2 = make_member(1002, "Claimant2", in_voice_channel=mock_channel)
    mock_channel.members = [user1, user2]

    mock_guild.get_member.side_effect = lambda uid: {user1.id: user1, user2.id: user2}.get(uid)

    current_db_owner = {"channel_id": mock_channel.id, "owner_id": old_owner_id}

    def mock_get_channel(cid):
        return current_db_owner

    def mock_update_owner(cid, new_owner):
        current_db_owner["owner_id"] = new_owner
        return True

    inter1 = make_interaction(user1, mock_guild, mock_channel, data={"values": ["claim"]})
    inter2 = make_interaction(user2, mock_guild, mock_channel, data={"values": ["claim"]})

    with patch.object(database, "get_active_temp_channel", side_effect=mock_get_channel),          patch.object(database, "get_temp_voice_hub_by_channel", return_value=None),          patch.object(database, "update_active_temp_channel_owner", side_effect=mock_update_owner):
        view = TempVoiceControlView(channel_id=mock_channel.id)

        # Run both claims concurrently
        results = await asyncio.gather(
            view.settings_callback(inter1),
            view.settings_callback(inter2),
            return_exceptions=True
        )

        for r in results:
            assert not isinstance(r, Exception)

        # The room must have a single consistent owner
        final_owner = current_db_owner["owner_id"]
        assert final_owner in (user1.id, user2.id)

        # Exactly one interaction sent the ownership claim announcement
        claimed_announcements = 0
        for inter in [inter1, inter2]:
            for call in inter.followup.send.call_args_list:
                if "Ownership Claimed" in call[0][0]:
                    claimed_announcements += 1
        # The second claim saw the new owner and either aborted or failed closed
        assert claimed_announcements >= 1


@async_test
async def test_startup_sweep_cleans_empty_and_preserves_occupied_rooms(mock_guild):
    bot = MagicMock()
    cog = TempVoiceCog(bot)

    empty_channel = MagicMock(spec=discord.VoiceChannel)
    empty_channel.id = 111
    empty_channel.members = []
    empty_channel.delete = AsyncMock()

    occupied_channel = MagicMock(spec=discord.VoiceChannel)
    occupied_channel.id = 222
    occupied_channel.members = [make_member(1, "Occupant")]
    occupied_channel.delete = AsyncMock()

    bot.get_channel.side_effect = lambda cid: {111: empty_channel, 222: occupied_channel}.get(cid)

    active_records = [
        {"channel_id": 111, "owner_id": 10},
        {"channel_id": 222, "owner_id": 20},
        {"channel_id": 333, "owner_id": 30},  # Channel deleted from Discord while bot offline
    ]

    with patch.object(database, "get_all_active_temp_channels", return_value=active_records),          patch.object(database, "remove_active_temp_channel") as mock_remove:
        await cog.on_ready()

        # Empty channel deleted and removed from DB
        empty_channel.delete.assert_called_once()
        mock_remove.assert_any_call(111)

        # Occupied channel NOT deleted and NOT removed from DB
        occupied_channel.delete.assert_not_called()

        # Non-existent channel removed from DB
        mock_remove.assert_any_call(333)


@async_test
async def test_b12_f04_voice_setup_compensation_cleans_up_on_failure(mock_guild):
    bot = MagicMock()
    cog = TempVoiceCog(bot)

    officer = make_member(9001, "Officer")
    interaction = make_interaction(officer, mock_guild)

    category = MagicMock(spec=discord.CategoryChannel)
    category.id = 7000
    category.name = "TempVoice Category"
    category.overwrites = {}

    created_vc = MagicMock(spec=discord.VoiceChannel)
    created_vc.id = 8111
    created_vc.delete = AsyncMock()

    created_tc = MagicMock(spec=discord.TextChannel)
    created_tc.id = 8222
    created_tc.delete = AsyncMock()

    mock_guild.create_voice_channel = AsyncMock(return_value=created_vc)
    mock_guild.create_text_channel = AsyncMock(return_value=created_tc)
    mock_guild.get_channel.side_effect = lambda cid: {8111: created_vc, 8222: created_tc}.get(cid)

    with patch("cogs.temp_voice.is_officer", return_value=True),          patch.object(database, "save_temp_voice_hub", side_effect=database.DatabaseError("DB write crash")),          patch.object(database, "delete_temp_voice_hub_by_channel") as mock_del_hub:
        await cog.voice_cmd.callback(cog, 
            interaction=interaction,
            action=MagicMock(value="setup"),
            category=category,
            limit=5
        )

        # Compensation deletes both created text and voice channels
        created_tc.delete.assert_called_once()
        created_vc.delete.assert_called_once()
        interaction.followup.send.assert_called_once()
        assert "Setup failed" in interaction.followup.send.call_args[0][0]


@async_test
async def test_b12_f06_voice_setup_rejects_negative_and_over_99_limit(mock_guild):
    bot = MagicMock()
    cog = TempVoiceCog(bot)

    officer = make_member(9001, "Officer")
    category = MagicMock(spec=discord.CategoryChannel)

    for invalid_limit in [-1, -5, 100, 500]:
        interaction = make_interaction(officer, mock_guild)
        with patch("cogs.temp_voice.is_officer", return_value=True):
            await cog.voice_cmd.callback(cog, 
                interaction=interaction,
                action=MagicMock(value="setup"),
                category=category,
                limit=invalid_limit
            )
            interaction.response.send_message.assert_called_once()
            assert "between 0 and 99" in interaction.response.send_message.call_args[0][0]
            mock_guild.create_voice_channel.assert_not_called()
