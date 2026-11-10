import unittest
from unittest.mock import MagicMock, AsyncMock, patch
import discord
from services.discord_utils import enforce_bot_channel
from cogs.profile import ProfileCog

class TestPMProfile(unittest.IsolatedAsyncioTestCase):

    async def test_enforce_bot_channel_in_dm_allowed(self):
        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild = None
        interaction.response = MagicMock()
        interaction.response.send_message = AsyncMock()

        res = await enforce_bot_channel(interaction, allow_dm=True)
        self.assertTrue(res)
        interaction.response.send_message.assert_not_called()

    async def test_enforce_bot_channel_in_dm_blocked(self):
        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild = None
        interaction.response = MagicMock()
        interaction.response.send_message = AsyncMock()

        res = await enforce_bot_channel(interaction, allow_dm=False)
        self.assertFalse(res)
        interaction.response.send_message.assert_called_once()
        args, kwargs = interaction.response.send_message.call_args
        self.assertIn("inside the Discord server", args[0])

    async def test_handle_dm_stat_upload_non_guild_member(self):
        bot = MagicMock()
        bot.get_guild.return_value = None  # User not in guild

        cog = ProfileCog(bot)
        message = MagicMock(spec=discord.Message)
        message.author = MagicMock(spec=discord.User)
        message.author.id = 99999
        message.channel = MagicMock(spec=discord.DMChannel)
        message.channel.send = AsyncMock()

        att = MagicMock(spec=discord.Attachment)
        att.size = 100000

        await cog.handle_dm_stat_upload(message, [att])
        message.channel.send.assert_called_once()
        args = message.channel.send.call_args[0]
        self.assertIn("Access Denied", args[0])

    async def test_handle_dm_stat_upload_unlinked_character_guard(self):
        bot = MagicMock()
        guild = MagicMock()
        member = MagicMock()
        member.id = 12345
        member.display_name = "UnknownPlayer"
        guild.get_member.return_value = member
        bot.get_guild.return_value = guild

        cog = ProfileCog(bot)
        cog._active_scans = set()
        cog._scan_cooldowns = {}

        message = MagicMock(spec=discord.Message)
        message.author = member
        message.channel = MagicMock(spec=discord.DMChannel)
        status_msg = MagicMock()
        status_msg.edit = AsyncMock()
        message.channel.send = AsyncMock(return_value=status_msg)

        att = MagicMock(spec=discord.Attachment)
        att.size = 100000
        att.read = AsyncMock(return_value=b"fake_image_bytes")

        # Mock sheets returning no matching character in DB
        with patch("database.execute_query", return_value={"cnt": 0}), \
             patch("services.sheets.get_full_sheet_member_db", return_value={}), \
             patch("services.sheets.get_sheet_mapping_members", return_value={}), \
             patch("services.sheets.get_sheet_roster_divisions", return_value={"success": True, "divisions": {}}), \
             patch("services.sheets.update_sheet_member_stats") as mock_update_sheet:

            await cog.handle_dm_stat_upload(message, [att])

            # Verified: Refuses to write to sheet if unlinked!
            mock_update_sheet.assert_not_called()
            status_msg.edit.assert_called_once()
            edit_args = status_msg.edit.call_args[1]
            self.assertIn("Character Not Linked to Master Roster", edit_args["content"])

    async def test_handle_dm_profile_view_verified_member(self):
        bot = MagicMock()
        guild = MagicMock()
        member = MagicMock()
        member.id = 12345
        member.display_name = "Koreanimport"
        guild.get_member.return_value = member
        guild.id = 1313387745241989181
        bot.get_guild.return_value = guild

        cog = ProfileCog(bot)
        message = MagicMock(spec=discord.Message)
        message.author = member
        message.channel = MagicMock(spec=discord.DMChannel)
        message.channel.send = AsyncMock()

        with patch("database.get_member_profile", return_value={"ign": "Koreanimport", "gear_rating": 64346}), \
             patch("database.get_member_by_user_id", return_value=None), \
             patch("database.get_member_ign_map", return_value={"12345": {"ign": "Koreanimport"}}), \
             patch("services.sheets.get_full_sheet_member_db", return_value={"koreanimport": {"class": "Paladin"}}), \
             patch("services.sheets.get_sheet_mapping_members", return_value={}), \
             patch("services.sheets.get_sheet_roster_divisions", return_value={"success": True, "divisions": {}}):

            await cog.handle_dm_profile_view(message)
            message.channel.send.assert_called_once()
            call_kwargs = message.channel.send.call_args[1]
            self.assertIn("embed", call_kwargs)
            self.assertIn("view", call_kwargs)

    async def test_global_guild_interaction_check_dm_profile_allowed(self):
        from bot import global_guild_interaction_check, bot
        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild_id = None
        interaction.command = MagicMock()
        interaction.command.name = "profile"
        interaction.user = MagicMock()
        interaction.user.id = 12345
        interaction.response = MagicMock()
        interaction.response.is_done.return_value = False

        mock_guild = MagicMock()
        mock_guild.get_member.return_value = MagicMock()
        with patch.object(bot, "get_guild", return_value=mock_guild):
            res = await global_guild_interaction_check(interaction)
            self.assertTrue(res)

    async def test_global_guild_interaction_check_dm_profile_denied_for_non_member(self):
        from bot import global_guild_interaction_check, bot
        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild_id = None
        interaction.command = MagicMock()
        interaction.command.name = "profile"
        interaction.user = MagicMock()
        interaction.user.id = 99999
        interaction.response = MagicMock()
        interaction.response.is_done.return_value = False
        interaction.response.send_message = AsyncMock()

        mock_guild = MagicMock()
        mock_guild.get_member.return_value = None
        mock_guild.fetch_member = AsyncMock(side_effect=discord.NotFound(MagicMock(), "User not found"))
        with patch.object(bot, "get_guild", return_value=mock_guild):
            res = await global_guild_interaction_check(interaction)
            self.assertFalse(res)
            interaction.response.send_message.assert_called_once()
            self.assertIn("active member of the **LUNARIS** Discord server", interaction.response.send_message.call_args[0][0])

    async def test_global_guild_interaction_check_dm_other_command_denied(self):
        from bot import global_guild_interaction_check
        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild_id = None
        interaction.command = MagicMock()
        interaction.command.name = "attendance"
        interaction.response = MagicMock()
        interaction.response.is_done.return_value = False
        interaction.response.send_message = AsyncMock()

        res = await global_guild_interaction_check(interaction)
        self.assertFalse(res)
        interaction.response.send_message.assert_called_once()
        self.assertIn("can only be used inside the **LUNARIS** Discord server", interaction.response.send_message.call_args[0][0])

    async def test_global_guild_interaction_check_unauthorized_guild_denied(self):
        from bot import global_guild_interaction_check
        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild_id = 999999999999  # unauthorized foreign server
        interaction.response = MagicMock()
        interaction.response.is_done.return_value = False
        interaction.response.send_message = AsyncMock()

        res = await global_guild_interaction_check(interaction)
        self.assertFalse(res)
        interaction.response.send_message.assert_called_once()
        self.assertIn("restricted exclusively to the LUNARIS Discord server", interaction.response.send_message.call_args[0][0])

    async def test_global_guild_interaction_check_authorized_guild_allowed(self):
        import config
        from bot import global_guild_interaction_check
        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild_id = getattr(config, "GUILD_ID", 1313387745241989181)
        interaction.response = MagicMock()

        res = await global_guild_interaction_check(interaction)
        self.assertTrue(res)

    def test_build_profile_embed_renders_combat_ratings(self):
        from cogs.profile import build_profile_embed
        mock_user = MagicMock(spec=discord.User)
        mock_user.id = 123456
        mock_user.display_name = "TestPlayer"
        mock_user.display_avatar = None
        mock_user.avatar = None

        profile_data = {
            "ign": "TestPlayer",
            "class": "Lord Knight",
            "hp": 150000,
            "base_atk": 4500,
            "p_def": 600,
            "m_def": 400,
            "gear_rating": 55000,
            "aggressive": 504,
            "defensive": 620
        }

        embed = build_profile_embed(mock_user, 1313387745241989181, profile_data)
        field_names = [f.name for f in embed.fields]
        self.assertIn("⚔️ Combat Ratings", field_names)
        combat_field = next(f for f in embed.fields if f.name == "⚔️ Combat Ratings")
        self.assertIn("504", combat_field.value)
        self.assertIn("620", combat_field.value)

if __name__ == "__main__":
    import tests.conftest
    unittest.main()
