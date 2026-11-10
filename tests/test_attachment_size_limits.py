import unittest
from unittest.mock import MagicMock, AsyncMock, patch
import os
import discord
import config
from db.connection import get_sqlite_connection, secure_db_file_permissions
from cogs.attendance import AttendanceEventChoiceView, AttendanceCog
from cogs.profile import ProfileCog


class TestAttachmentSizeLimits(unittest.IsolatedAsyncioTestCase):

    def test_max_image_attachment_bytes_constant(self):
        self.assertEqual(config.MAX_IMAGE_ATTACHMENT_BYTES, 10 * 1024 * 1024)

    def test_sqlite_cache_size_pragma(self):
        conn = get_sqlite_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("PRAGMA cache_size;")
            val = cursor.fetchone()[0]
            # SQLite returns negative value in KiB or positive value in pages
            self.assertEqual(val, -64000)
        finally:
            conn.close()

    def test_secure_db_file_permissions_posix(self):
        with patch("os.name", "posix"), \
             patch("os.path.exists", return_value=True), \
             patch("os.chmod") as mock_chmod:
            secure_db_file_permissions("/fake/path/onboarding.db")
            # Should chmod main db, -wal, and -shm
            self.assertGreaterEqual(mock_chmod.call_count, 1)
            mock_chmod.assert_any_call("/fake/path/onboarding.db", 0o600)
            mock_chmod.assert_any_call("/fake/path/onboarding.db-wal", 0o600)
            mock_chmod.assert_any_call("/fake/path/onboarding.db-shm", 0o600)

    async def test_attendance_event_choice_view_oversized_rejection(self):
        att = MagicMock(spec=discord.Attachment)
        att.filename = "huge_attendance.png"
        att.size = 15 * 1024 * 1024  # 15 MB
        att.read = AsyncMock()

        view = AttendanceEventChoiceView(None, MagicMock(), [att])

        interaction = MagicMock(spec=discord.Interaction)
        interaction.channel_id = 12345
        interaction.response = MagicMock()
        interaction.response.edit_message = AsyncMock()
        interaction.edit_original_response = AsyncMock()
        interaction.message = None

        with patch("cogs.attendance.is_officer", return_value=True):
            await view.process_event(interaction, "Siege")

        # Zero-allocation defense: read must NEVER be called
        att.read.assert_not_called()
        interaction.edit_original_response.assert_called_once()
        args, kwargs = interaction.edit_original_response.call_args
        content = kwargs.get("content") or (args[0] if args else "")
        self.assertIn("exceeds the 10MB limit", content)
        self.assertIn("15.0MB", content)

    async def test_attendance_scan_slash_command_oversized_rejection(self):
        bot = MagicMock()
        cog = AttendanceCog(bot)

        att = MagicMock(spec=discord.Attachment)
        att.filename = "huge_scan.png"
        att.size = 12 * 1024 * 1024  # 12 MB
        att.read = AsyncMock()

        interaction = MagicMock(spec=discord.Interaction)
        interaction.channel_id = 12345
        interaction.response = MagicMock()
        interaction.response.defer = AsyncMock()
        interaction.followup = MagicMock()
        interaction.followup.send = AsyncMock()

        with patch("cogs.attendance.is_officer", return_value=True), \
             patch("services.discord_utils.enforce_bot_channel", AsyncMock(return_value=True)):
            await cog.screenshot_cmd.callback(cog, interaction, screenshot1=att, event="Siege", event_date="2026-11-08")

        # Zero-allocation defense: read must NEVER be called
        att.read.assert_not_called()
        interaction.followup.send.assert_called_once()
        args, kwargs = interaction.followup.send.call_args
        self.assertIn("exceeds the 10MB limit", args[0])
        self.assertIn("12.0MB", args[0])
        self.assertTrue(kwargs.get("ephemeral"))

    async def test_profile_command_oversized_rejection(self):
        bot = MagicMock()
        cog = ProfileCog(bot)

        att = MagicMock(spec=discord.Attachment)
        att.filename = "huge_profile.png"
        att.content_type = "image/png"
        att.size = 20 * 1024 * 1024  # 20 MB
        att.read = AsyncMock()

        interaction = MagicMock(spec=discord.Interaction)
        interaction.user = MagicMock()
        interaction.user.id = 123
        interaction.guild = MagicMock()
        interaction.guild_id = 999
        interaction.response = MagicMock()
        interaction.response.defer = AsyncMock()
        interaction.edit_original_response = AsyncMock()

        with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
             patch("cogs.profile.is_officer", return_value=True):
            await cog.profile_command.callback(cog, interaction, image1=att)

        att.read.assert_not_called()
        self.assertEqual(interaction.edit_original_response.call_count, 2)
        last_kwargs = interaction.edit_original_response.call_args_list[-1][1]
        self.assertIn("exceeds the 10MB limit", last_kwargs["content"])
        self.assertIn("20.0MB", last_kwargs["content"])

    async def test_handle_dm_stat_upload_oversized_rejection(self):
        bot = MagicMock()
        guild = MagicMock()
        member = MagicMock()
        member.id = 12345
        guild.get_member.return_value = member
        bot.get_guild.return_value = guild

        cog = ProfileCog(bot)
        cog._active_scans = set()
        cog.check_scan_quota_and_cooldown = MagicMock(return_value=(True, ""))

        message = MagicMock(spec=discord.Message)
        message.author = member
        message.channel = MagicMock(spec=discord.DMChannel)
        message.channel.send = AsyncMock()

        att = MagicMock(spec=discord.Attachment)
        att.filename = "huge_dm.png"
        att.size = 25 * 1024 * 1024  # 25 MB
        att.read = AsyncMock()

        with patch("cogs.profile.is_officer", return_value=False):
            await cog.handle_dm_stat_upload(message, [att])

        att.read.assert_not_called()
        message.channel.send.assert_called_once()
        args = message.channel.send.call_args[0]
        self.assertIn("exceeds the 10MB limit", args[0])
        self.assertIn("25.0MB", args[0])

    async def test_handle_stat_check_upload_oversized_rejection(self):
        bot = MagicMock()
        cog = ProfileCog(bot)
        cog._active_scans = set()
        cog.check_scan_quota_and_cooldown = MagicMock(return_value=(True, ""))
        cog._auto_delete_prompt = AsyncMock()

        author = MagicMock()
        author.id = 12345
        author.name = "PlayerOne"

        channel = MagicMock()
        channel.send = AsyncMock()

        message = MagicMock()
        message.id = 555
        message.author = author
        message.channel = channel
        message.delete = AsyncMock()

        att = MagicMock(spec=discord.Attachment)
        att.filename = "huge_public.png"
        att.size = 14 * 1024 * 1024  # 14 MB
        att.read = AsyncMock()

        with patch("cogs.profile.is_officer", return_value=False):
            await cog.handle_stat_check_upload(message, [att])

        att.read.assert_not_called()
        channel.send.assert_called_once()
        args = channel.send.call_args[0]
        self.assertIn("exceeds the 10MB limit", args[0])
        self.assertIn("14.0MB", args[0])
