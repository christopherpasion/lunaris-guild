from unittest.mock import AsyncMock, MagicMock, patch
import pytest
import discord
from discord.ext import commands
import config
from cogs.attendance import AttendanceCog, AttendanceEventChoiceView


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def bot():
    intents = discord.Intents.default()
    return commands.Bot(command_prefix="!", intents=intents)


@pytest.fixture
def attendance_cog(bot):
    with patch("discord.ext.tasks.Loop.start"):
        cog = AttendanceCog(bot)
        return cog


@pytest.mark.anyio
async def test_attendance_upload_command_registered(attendance_cog):
    """Verify /attendance upload command exists in attendance_group with expected parameters."""
    subcommands = {cmd.name: cmd for cmd in attendance_cog.attendance_group.commands}
    assert "upload" in subcommands
    upload_cmd = subcommands["upload"]
    assert upload_cmd.description == "Upload up to 3 attendance screenshots to record attendance (Attendance channel only)"
    
    param_names = [p.name for p in upload_cmd.parameters]
    assert "upload1" in param_names
    assert "upload2" in param_names
    assert "upload3" in param_names


@pytest.mark.anyio
async def test_on_attendance_channel_message_triggers_correctly(attendance_cog):
    """Verify on_attendance_channel_message responds to target channel and image attachments."""
    # 1. Non-attendance channel -> ignored
    msg_wrong_channel = MagicMock(spec=discord.Message)
    msg_wrong_channel.author.bot = False
    msg_wrong_channel.channel.id = 999999999
    msg_wrong_channel.channel.name = "general-chat"
    msg_wrong_channel.attachments = [MagicMock(content_type="image/png", filename="screen.png")]
    
    await attendance_cog.on_attendance_channel_message(msg_wrong_channel)
    msg_wrong_channel.reply.assert_not_called()

    # 2. Correct channel ID 1556059568113717291, non-officer -> ignored
    msg_att_id = MagicMock(spec=discord.Message)
    msg_att_id.author.bot = False
    msg_att_id.channel.id = 1556059568113717291
    msg_att_id.channel.name = "anything"
    att = MagicMock(content_type="image/png", filename="screen.png")
    msg_att_id.attachments = [att]
    msg_att_id.reply = AsyncMock()

    with patch("cogs.attendance.is_commander_or_officer", return_value=(False, "Restricted to guild officers, wardens, and commanders")):
        await attendance_cog.on_attendance_channel_message(msg_att_id)
        msg_att_id.reply.assert_not_called()

    # 3. Correct channel ID 1556059568113717291, officer -> prompt sent
    with patch("cogs.attendance.is_commander_or_officer", return_value=(True, "")):
        await attendance_cog.on_attendance_channel_message(msg_att_id)
        msg_att_id.reply.assert_called_once()
        args, kwargs = msg_att_id.reply.call_args
        assert "embed" in kwargs
        assert "view" in kwargs
        assert isinstance(kwargs["view"], AttendanceEventChoiceView)

    # 4. Channel name contains 'attendance' (e.g. ✅┆attendance), officer -> prompt sent
    msg_named_ch = MagicMock(spec=discord.Message)
    msg_named_ch.author.bot = False
    msg_named_ch.channel.id = 888888888
    msg_named_ch.channel.name = "✅┆attendance"
    msg_named_ch.attachments = [att]
    msg_named_ch.reply = AsyncMock()

    with patch("cogs.attendance.is_commander_or_officer", return_value=(True, "")):
        await attendance_cog.on_attendance_channel_message(msg_named_ch)
        msg_named_ch.reply.assert_called_once()


@pytest.mark.anyio
async def test_upload_cmd_channel_lock_and_validation(attendance_cog):
    """Verify /attendance upload channel restriction, officer check, and image validation."""
    upload_fn = attendance_cog.upload_cmd.callback

    # 1. Reject if wrong channel
    inter_wrong_ch = MagicMock(spec=discord.Interaction)
    inter_wrong_ch.channel_id = 999999999
    inter_wrong_ch.channel.name = "bot-commands"
    inter_wrong_ch.response.send_message = AsyncMock()
    
    mock_att = MagicMock(spec=discord.Attachment)
    mock_att.content_type = "image/png"
    mock_att.filename = "test.png"

    await upload_fn(attendance_cog, inter_wrong_ch, upload1=mock_att)
    inter_wrong_ch.response.send_message.assert_called_once()
    assert "This command can only be used in" in inter_wrong_ch.response.send_message.call_args[0][0]

    # 2. Reject if not officer
    inter_att_ch = MagicMock(spec=discord.Interaction)
    inter_att_ch.channel_id = 1556059568113717291
    inter_att_ch.channel.name = "✅┆attendance"
    inter_att_ch.response.send_message = AsyncMock()

    with patch("cogs.attendance.is_commander_or_officer", return_value=(False, "Restricted to guild officers, wardens, and commanders")):
        await upload_fn(attendance_cog, inter_att_ch, upload1=mock_att)
        inter_att_ch.response.send_message.assert_called_once()
        assert "Restricted to guild officers" in inter_att_ch.response.send_message.call_args[0][0]

    # 3. Reject if non-image attachments
    inter_officer = MagicMock(spec=discord.Interaction)
    inter_officer.channel_id = 1556059568113717291
    inter_officer.channel.name = "✅┆attendance"
    inter_officer.response.send_message = AsyncMock()

    bad_att = MagicMock(spec=discord.Attachment)
    bad_att.content_type = "text/plain"
    bad_att.filename = "report.txt"

    # B22-F04: Test commander authorization fallback path when not officer
    with patch("cogs.attendance.is_officer", return_value=False), patch("cogs.attendance.is_commander_or_officer", return_value=(True, "")):
        await upload_fn(attendance_cog, inter_officer, upload1=bad_att)
        inter_officer.response.send_message.assert_called_once()
        assert "valid image files" in inter_officer.response.send_message.call_args[0][0]

    # 4. Success path with 1, 2, or 3 images (officer direct authorization path)
    inter_success = MagicMock(spec=discord.Interaction)
    inter_success.channel_id = 1556059568113717291
    inter_success.channel.name = "✅┆attendance"
    inter_success.user.mention = "<@12345>"
    inter_success.response.send_message = AsyncMock()
    inter_success.original_response = AsyncMock(return_value=MagicMock())

    att2 = MagicMock(spec=discord.Attachment)
    att2.content_type = "image/jpeg"
    att2.filename = "screen2.jpg"

    with patch("cogs.attendance.is_officer", return_value=True), patch("cogs.attendance.is_commander_or_officer", return_value=(False, "Unauthorized")):
        await upload_fn(attendance_cog, inter_success, upload1=mock_att, upload2=att2)
        inter_success.response.send_message.assert_called_once()
        kwargs = inter_success.response.send_message.call_args[1]
        assert kwargs.get("ephemeral") is True
        assert "embed" in kwargs
        assert "view" in kwargs
        view = kwargs["view"]
        assert isinstance(view, AttendanceEventChoiceView)
        assert len(view.attachments) == 2

    # 5. Unauthorized caller rejection path (B22-F04)
    inter_unauth = MagicMock(spec=discord.Interaction)
    inter_unauth.channel_id = 1556059568113717291
    inter_unauth.channel.name = "✅┆attendance"
    inter_unauth.response.send_message = AsyncMock()

    with patch("cogs.attendance.is_officer", return_value=False), patch("cogs.attendance.is_commander_or_officer", return_value=(False, "Unauthorized attendance action")):
        await upload_fn(attendance_cog, inter_unauth, upload1=mock_att)
        inter_unauth.response.send_message.assert_called_once_with("Unauthorized attendance action", ephemeral=True)
