import pytest
from unittest.mock import AsyncMock, MagicMock
import discord
from cogs.vc_audit import VCAuditCog

@pytest.mark.anyio
async def test_move_not_officer():
    bot = MagicMock()
    cog = VCAuditCog(bot)

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = MagicMock(spec=discord.Guild)
    interaction.user = MagicMock(spec=discord.Member)
    interaction.user.guild_permissions.administrator = False
    interaction.user.guild_permissions.manage_roles = False
    interaction.user.guild_permissions.manage_guild = False
    interaction.user.roles = []
    interaction.response = AsyncMock()

    target_member = MagicMock(spec=discord.Member)

    await cog.move_cmd.callback(cog, interaction, target_member, None)

    interaction.response.send_message.assert_called_once()
    args, kwargs = interaction.response.send_message.call_args
    assert "Only officers and bot moderators" in args[0]
    assert kwargs.get("ephemeral") is True


@pytest.mark.anyio
async def test_move_caller_not_in_voice_without_destination():
    bot = MagicMock()
    cog = VCAuditCog(bot)

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = MagicMock(spec=discord.Guild)
    interaction.user = MagicMock(spec=discord.Member)
    interaction.user.guild_permissions.administrator = True
    interaction.user.voice = None
    interaction.response = AsyncMock()

    target_member = MagicMock(spec=discord.Member)

    await cog.move_cmd.callback(cog, interaction, target_member, None)

    interaction.response.send_message.assert_called_once()
    args, kwargs = interaction.response.send_message.call_args
    assert "must be connected to a voice channel or specify a destination" in args[0]
    assert kwargs.get("ephemeral") is True


@pytest.mark.anyio
async def test_move_target_not_in_voice():
    bot = MagicMock()
    cog = VCAuditCog(bot)

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = MagicMock(spec=discord.Guild)
    interaction.user = MagicMock(spec=discord.Member)
    interaction.user.guild_permissions.administrator = True
    interaction.user.voice = MagicMock()
    interaction.user.voice.channel = MagicMock(spec=discord.VoiceChannel)
    bot_member = MagicMock(spec=discord.Member)
    bot_member.guild_permissions.move_members = True
    interaction.guild.me = bot_member
    interaction.response = AsyncMock()

    target_member = MagicMock(spec=discord.Member)
    target_member.display_name = "OfflinePlayer"
    target_member.voice = None

    await cog.move_cmd.callback(cog, interaction, target_member, None)

    interaction.response.send_message.assert_called_once()
    args, kwargs = interaction.response.send_message.call_args
    assert "is not currently connected to any voice channel" in args[0]
    assert kwargs.get("ephemeral") is True


@pytest.mark.anyio
async def test_move_target_already_in_destination():
    bot = MagicMock()
    cog = VCAuditCog(bot)

    caller_vc = MagicMock(spec=discord.VoiceChannel)
    caller_vc.id = 11111
    caller_vc.mention = "#WarRoom"

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = MagicMock(spec=discord.Guild)
    interaction.user = MagicMock(spec=discord.Member)
    interaction.user.guild_permissions.administrator = True
    interaction.user.voice = MagicMock()
    interaction.user.voice.channel = caller_vc
    bot_member = MagicMock(spec=discord.Member)
    bot_member.guild_permissions.move_members = True
    interaction.guild.me = bot_member
    interaction.response = AsyncMock()

    target_member = MagicMock(spec=discord.Member)
    target_member.display_name = "PlayerInRoom"
    target_member.voice = MagicMock()
    target_member.voice.channel = caller_vc

    await cog.move_cmd.callback(cog, interaction, target_member, None)

    interaction.response.send_message.assert_called_once()
    args, kwargs = interaction.response.send_message.call_args
    assert "already in" in args[0]
    assert kwargs.get("ephemeral") is True


@pytest.mark.anyio
async def test_move_success_default_destination():
    bot = MagicMock()
    cog = VCAuditCog(bot)

    caller_vc = MagicMock(spec=discord.VoiceChannel)
    caller_vc.id = 11111
    caller_vc.mention = "#WarRoom"

    other_vc = MagicMock(spec=discord.VoiceChannel)
    other_vc.id = 22222
    other_vc.mention = "#Lobby"

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = MagicMock(spec=discord.Guild)
    interaction.user = MagicMock(spec=discord.Member)
    interaction.user.display_name = "Commander"
    interaction.user.mention = "@Commander"
    interaction.user.guild_permissions.administrator = True
    interaction.user.voice = MagicMock()
    interaction.user.voice.channel = caller_vc
    bot_member = MagicMock(spec=discord.Member)
    bot_member.guild_permissions.move_members = True
    interaction.guild.me = bot_member
    interaction.response = AsyncMock()
    interaction.followup = AsyncMock()

    target_member = MagicMock(spec=discord.Member)
    target_member.display_name = "LatePlayer"
    target_member.mention = "@LatePlayer"
    target_member.voice = MagicMock()
    target_member.voice.channel = other_vc
    target_member.move_to = AsyncMock()

    await cog.move_cmd.callback(cog, interaction, target_member, None)

    interaction.response.defer.assert_called_once_with(ephemeral=True)
    target_member.move_to.assert_called_once_with(caller_vc, reason="/move by Commander")

    interaction.followup.send.assert_called_once()
    kwargs = interaction.followup.send.call_args[1]
    embed = kwargs.get("embed")
    assert embed is not None
    assert "Player Moved Successfully" in embed.title


@pytest.mark.anyio
async def test_move_success_explicit_destination():
    bot = MagicMock()
    cog = VCAuditCog(bot)

    dest_vc = MagicMock(spec=discord.VoiceChannel)
    dest_vc.id = 33333
    dest_vc.mention = "#SquadB"

    source_vc = MagicMock(spec=discord.VoiceChannel)
    source_vc.id = 22222
    source_vc.mention = "#Lobby"

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = MagicMock(spec=discord.Guild)
    interaction.user = MagicMock(spec=discord.Member)
    interaction.user.display_name = "RaidLead"
    interaction.user.mention = "@RaidLead"
    interaction.user.guild_permissions.administrator = True
    # Caller is NOT in voice, but specified explicit destination
    interaction.user.voice = None
    bot_member = MagicMock(spec=discord.Member)
    bot_member.guild_permissions.move_members = True
    interaction.guild.me = bot_member
    interaction.response = AsyncMock()
    interaction.followup = AsyncMock()

    target_member = MagicMock(spec=discord.Member)
    target_member.display_name = "SquadPlayer"
    target_member.mention = "@SquadPlayer"
    target_member.voice = MagicMock()
    target_member.voice.channel = source_vc
    target_member.move_to = AsyncMock()

    await cog.move_cmd.callback(cog, interaction, target_member, dest_vc)

    interaction.response.defer.assert_called_once_with(ephemeral=True)
    target_member.move_to.assert_called_once_with(dest_vc, reason="/move by RaidLead")

    interaction.followup.send.assert_called_once()
    kwargs = interaction.followup.send.call_args[1]
    embed = kwargs.get("embed")
    assert embed is not None
    assert "Player Moved Successfully" in embed.title


@pytest.mark.anyio
async def test_move_forbidden_hierarchy():
    bot = MagicMock()
    cog = VCAuditCog(bot)

    dest_vc = MagicMock(spec=discord.VoiceChannel)
    dest_vc.id = 33333
    dest_vc.mention = "#SquadB"

    source_vc = MagicMock(spec=discord.VoiceChannel)
    source_vc.id = 22222
    source_vc.mention = "#Lobby"

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = MagicMock(spec=discord.Guild)
    interaction.user = MagicMock(spec=discord.Member)
    interaction.user.display_name = "Officer"
    interaction.user.guild_permissions.administrator = True
    interaction.user.voice = None
    bot_member = MagicMock(spec=discord.Member)
    bot_member.guild_permissions.move_members = True
    interaction.guild.me = bot_member
    interaction.response = AsyncMock()
    interaction.followup = AsyncMock()

    target_member = MagicMock(spec=discord.Member)
    target_member.display_name = "ServerOwner"
    target_member.voice = MagicMock()
    target_member.voice.channel = source_vc
    mock_resp = MagicMock()
    mock_resp.status = 403
    mock_resp.reason = "Forbidden"
    target_member.move_to = AsyncMock(side_effect=discord.Forbidden(mock_resp, "Missing Permissions"))

    await cog.move_cmd.callback(cog, interaction, target_member, dest_vc)

    interaction.followup.send.assert_called_once()
    args, kwargs = interaction.followup.send.call_args
    assert "Permission Denied" in args[0]
    assert kwargs.get("ephemeral") is True


@pytest.mark.anyio
async def test_move_commander_channel_scoping():
    from services.discord_utils import COMMANDER_ROLE_ID

    bot = MagicMock()
    cog = VCAuditCog(bot)

    guild_hall_vc = MagicMock(spec=discord.VoiceChannel)
    guild_hall_vc.id = 1556063735213465650  # 🏰┆GUILD HALL
    guild_hall_vc.mention = "#GUILD_HALL"

    random_vc = MagicMock(spec=discord.VoiceChannel)
    random_vc.id = 999999
    random_vc.mention = "#RandomVC"

    source_vc = MagicMock(spec=discord.VoiceChannel)
    source_vc.id = 22222
    source_vc.mention = "#Lobby"

    # 1. Commander in GUILD HALL -> Allowed
    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = MagicMock(spec=discord.Guild)
    interaction.user = MagicMock(spec=discord.Member)
    interaction.user.display_name = "RaidCommander"
    interaction.user.mention = "@RaidCommander"
    interaction.user.guild_permissions = MagicMock()
    interaction.user.guild_permissions.administrator = False
    interaction.user.guild_permissions.manage_roles = False
    interaction.user.guild_permissions.manage_guild = False
    cmd_role = MagicMock(spec=discord.Role)
    cmd_role.id = COMMANDER_ROLE_ID
    interaction.user.roles = [cmd_role]
    interaction.user.voice = MagicMock()
    interaction.user.voice.channel = guild_hall_vc

    bot_member = MagicMock(spec=discord.Member)
    bot_member.guild_permissions.move_members = True
    interaction.guild.me = bot_member
    interaction.response = AsyncMock()
    interaction.followup = AsyncMock()

    target_member = MagicMock(spec=discord.Member)
    target_member.display_name = "PlayerToMove"
    target_member.mention = "@PlayerToMove"
    target_member.voice = MagicMock()
    target_member.voice.channel = source_vc
    target_member.move_to = AsyncMock()

    await cog.move_cmd.callback(cog, interaction, target_member, None)

    interaction.response.defer.assert_called_once_with(ephemeral=True)
    target_member.move_to.assert_called_once_with(guild_hall_vc, reason="/move by RaidCommander")

    # 2. Commander in unauthorized voice channel -> Blocked
    interaction_blocked = MagicMock(spec=discord.Interaction)
    interaction_blocked.guild = MagicMock(spec=discord.Guild)
    interaction_blocked.user = MagicMock(spec=discord.Member)
    interaction_blocked.user.guild_permissions = MagicMock()
    interaction_blocked.user.guild_permissions.administrator = False
    interaction_blocked.user.guild_permissions.manage_roles = False
    interaction_blocked.user.guild_permissions.manage_guild = False
    interaction_blocked.user.roles = [cmd_role]
    interaction_blocked.user.voice = MagicMock()
    interaction_blocked.user.voice.channel = random_vc
    interaction_blocked.response = AsyncMock()

    await cog.move_cmd.callback(cog, interaction_blocked, target_member, None)
    interaction_blocked.response.send_message.assert_called_once()
    assert "Channel Restricted" in interaction_blocked.response.send_message.call_args[0][0]

