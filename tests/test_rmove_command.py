import pytest
from unittest.mock import AsyncMock, MagicMock
import discord
from cogs.vc_audit import VCAuditCog

@pytest.mark.anyio
async def test_rmove_not_in_voice():
    bot = MagicMock()
    cog = VCAuditCog(bot)

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = MagicMock(spec=discord.Guild)
    interaction.user = MagicMock(spec=discord.Member)
    interaction.user.voice = None  # Not in voice
    interaction.response = AsyncMock()

    # Make is_officer return True
    interaction.user.guild_permissions.administrator = True

    role = MagicMock(spec=discord.Role)
    role.name = "TestRole"
    role.members = []

    await cog.rmove_cmd.callback(cog, interaction, role)

    interaction.response.send_message.assert_called_once()
    args, kwargs = interaction.response.send_message.call_args
    assert "must be connected to a voice channel" in args[0]
    assert kwargs.get("ephemeral") is True


@pytest.mark.anyio
async def test_rmove_success_with_members():
    bot = MagicMock()
    cog = VCAuditCog(bot)

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = MagicMock(spec=discord.Guild)
    interaction.user = MagicMock(spec=discord.Member)
    interaction.user.display_name = "Officer"
    interaction.user.mention = "@Officer"
    interaction.user.guild_permissions.administrator = True

    target_vc = MagicMock(spec=discord.VoiceChannel)
    target_vc.id = 12345
    target_vc.mention = "#WarRoom"
    interaction.user.voice = MagicMock()
    interaction.user.voice.channel = target_vc

    # Bot permissions
    bot_member = MagicMock(spec=discord.Member)
    bot_member.guild_permissions.move_members = True
    interaction.guild.me = bot_member

    interaction.response = AsyncMock()
    interaction.followup = AsyncMock()

    # Members in role
    # Member 1: in another VC (should be moved)
    m1 = MagicMock(spec=discord.Member)
    m1.bot = False
    m1.display_name = "Player1"
    other_vc = MagicMock(spec=discord.VoiceChannel)
    other_vc.id = 99999
    m1.voice = MagicMock()
    m1.voice.channel = other_vc
    m1.move_to = AsyncMock()

    # Member 2: already in target VC
    m2 = MagicMock(spec=discord.Member)
    m2.bot = False
    m2.display_name = "Player2"
    m2.voice = MagicMock()
    m2.voice.channel = target_vc

    # Member 3: not in voice
    m3 = MagicMock(spec=discord.Member)
    m3.bot = False
    m3.display_name = "Player3"
    m3.voice = None

    role = MagicMock(spec=discord.Role)
    role.name = "MainTeam"
    role.mention = "@MainTeam"
    role.members = [m1, m2, m3]

    await cog.rmove_cmd.callback(cog, interaction, role)

    # Check defer was called
    interaction.response.defer.assert_called_once_with(ephemeral=True)

    # Check m1 was moved to target_vc
    m1.move_to.assert_called_once()
    assert m1.move_to.call_args[0][0] == target_vc

    # Check followup sent embed
    interaction.followup.send.assert_called_once()
    send_kwargs = interaction.followup.send.call_args[1]
    embed = send_kwargs.get("embed")
    assert embed is not None
    assert "Role Voice Move Complete" in embed.title
