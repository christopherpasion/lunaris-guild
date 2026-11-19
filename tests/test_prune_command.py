import os

os.environ["LUNARIS_TEST_MODE"] = "true"
os.environ["ENVIRONMENT"] = "test"

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import discord

import cogs.profile as profile_cog


def _make_author(user_id: int, name: str = "User", is_bot: bool = False):
    author = MagicMock(spec=discord.Member)
    author.id = user_id
    author.name = name
    author.display_name = name
    author.bot = is_bot
    author.mention = f"<@{user_id}>"
    author.__str__ = lambda self: name
    return author


def _make_message(
    msg_id: int,
    content: str = "hello",
    author=None,
    days_ago: int = 1,
    pinned: bool = False,
    attachments=None,
    embeds=None,
    components=None,
):
    msg = MagicMock(spec=discord.Message)
    msg.id = msg_id
    msg.content = content
    msg.author = author or _make_author(111111111111111111, "MemberA")
    msg.created_at = datetime.now(timezone.utc) - timedelta(days=days_ago)
    msg.pinned = pinned
    msg.attachments = attachments or []
    msg.embeds = embeds or []
    msg.components = components or []
    msg.delete = AsyncMock()
    return msg


class _AsyncHistory:
    def __init__(self, messages, limit=None):
        self._messages = messages[:limit] if limit is not None else list(messages)
        self._idx = 0

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._idx >= len(self._messages):
            raise StopAsyncIteration
        item = self._messages[self._idx]
        self._idx += 1
        return item


class TestPruneCommand(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mock_bot = MagicMock()
        self.mock_bot.user = _make_author(1556140913510711296, "LUNARIS Bot", is_bot=True)
        self.cog = profile_cog.ProfileCog(self.mock_bot)

        self.officer = _make_author(233825012019232768, "meowi", is_bot=False)
        self.non_officer = _make_author(999888777666555444, "RegularMember", is_bot=False)

        self.guild = MagicMock(spec=discord.Guild)
        self.guild.id = 1313387745241989181
        self.guild.me = _make_author(1556140913510711296, "LUNARIS Bot", is_bot=True)

        self.channel = MagicMock(spec=discord.TextChannel)
        self.channel.id = 1562141810204082348
        self.channel.name = "general"
        self.channel.mention = "<#1562141810204082348>"
        perms = SimpleNamespace(manage_messages=True, read_message_history=True)
        self.channel.permissions_for = MagicMock(return_value=perms)
        self.channel.delete_messages = AsyncMock()

    def _build_interaction(self, user=None):
        inter = MagicMock(spec=discord.Interaction)
        inter.user = user or self.officer
        inter.guild = self.guild
        inter.guild_id = self.guild.id
        inter.channel = self.channel
        inter.channel_id = self.channel.id
        inter.response.is_done.return_value = False
        inter.response.defer = AsyncMock()
        inter.response.send_message = AsyncMock()
        inter.response.edit_message = AsyncMock()
        inter.edit_original_response = AsyncMock()
        inter.followup.send = AsyncMock()
        return inter

    async def test_non_officer_rejected_and_logged(self):
        inter = self._build_interaction(user=self.non_officer)
        self.channel.history = MagicMock()

        with patch("cogs.profile.is_officer", return_value=False), \
             patch("database.log_security_event") as mock_audit:
            await self.cog.prune_command.callback(self.cog, inter, amount=50)

        inter.response.send_message.assert_awaited_once()
        msg_sent = inter.response.send_message.call_args[0][0]
        self.assertIn("Access Denied", msg_sent)
        self.assertTrue(inter.response.send_message.call_args[1]["ephemeral"])
        self.channel.history.assert_not_called()
        mock_audit.assert_called_once()
        self.assertEqual(mock_audit.call_args[0][0], "PRUNE_UNAUTHORIZED")

    async def test_prune_100_hybrid_bulk_and_legacy_deletes_and_logs(self):
        inter = self._build_interaction()
        recent_1 = _make_message(9005, "new msg 1", days_ago=1)
        recent_2 = _make_message(9004, "new msg 2", days_ago=5)
        legacy_1 = _make_message(9003, "old msg", days_ago=20)
        messages = [recent_1, recent_2, legacy_1]
        self.channel.history = MagicMock(side_effect=lambda limit=250: _AsyncHistory(messages, limit))

        with patch("cogs.profile.is_officer", return_value=True), \
             patch("database.get_setting", return_value=""), \
             patch("database.get_open_attendance_signup_panels", return_value=[]), \
             patch("database.log_security_event") as mock_audit, \
             patch("asyncio.sleep", new_callable=AsyncMock):
            await self.cog.prune_command.callback(self.cog, inter, amount=100)

        inter.response.defer.assert_awaited_once_with(ephemeral=True)
        self.channel.delete_messages.assert_awaited_once_with([recent_1, recent_2])
        legacy_1.delete.assert_awaited_once()
        mock_audit.assert_called_once()
        self.assertEqual(mock_audit.call_args[0][0], "CHANNEL_PRUNE")
        self.assertIn("deleted=3 (bulk=2, legacy=1)", mock_audit.call_args[1]["details"])

        embed = inter.followup.send.call_args[1]["embed"]
        self.assertEqual(embed.title, "🧹 Channel Prune Complete")
        self.assertTrue(inter.followup.send.call_args[1]["ephemeral"])

    async def test_protects_pinned_and_lunaris_sticky_desks_even_with_include_pinned(self):
        inter = self._build_interaction()
        bot_author = _make_author(1556140913510711296, "LUNARIS Bot", is_bot=True)
        human_author = _make_author(444555666777888999, "ChatUser", is_bot=False)

        sticky_id_msg = _make_message(9105, "", author=bot_author)
        welcome_embed = discord.Embed(title="🌙 WELCOME TO LUNARIS GUILD")
        welcome_desk_msg = _make_message(9104, "", author=bot_author, pinned=True, embeds=[welcome_embed])

        review_embed = discord.Embed(title="Application #3 — LUNARIS (RONW)")
        approve_btn = SimpleNamespace(custom_id="lunaris_btn_approve", disabled=False)
        action_row = SimpleNamespace(children=[approve_btn])
        active_review_msg = _make_message(9103, "", author=bot_author, embeds=[review_embed], components=[action_row])

        pinned_human_msg = _make_message(9102, "important notice", author=human_author, pinned=True)
        normal_msg = _make_message(9101, "random chat", author=human_author, pinned=False)

        all_msgs = [sticky_id_msg, welcome_desk_msg, active_review_msg, pinned_human_msg, normal_msg]
        self.channel.history = MagicMock(side_effect=lambda limit=250: _AsyncHistory(all_msgs, limit))

        def fake_get_setting(key, default=""):
            if key == f"sticky_tutorial_msg_{self.channel.id}":
                return "9105"
            return default

        with patch("cogs.profile.is_officer", return_value=True), \
             patch("database.get_setting", side_effect=fake_get_setting), \
             patch("database.get_open_attendance_signup_panels", return_value=[]), \
             patch("database.log_security_event"):
            # Run 1: include_pinned=False -> only normal_msg deleted; pinned_human_msg + 3 desks skipped
            await self.cog.prune_command.callback(self.cog, inter, amount=100, include_pinned=False)

            normal_msg.delete.assert_awaited_once()
            pinned_human_msg.delete.assert_not_called()
            sticky_id_msg.delete.assert_not_called()
            welcome_desk_msg.delete.assert_not_called()
            active_review_msg.delete.assert_not_called()

            # Reset mocks and Run 2: include_pinned=True -> pinned_human_msg deleted, but 3 LUNARIS desks STILL preserved
            self.channel.history = MagicMock(side_effect=lambda limit=250: _AsyncHistory(all_msgs[:-1], limit))
            await self.cog.prune_command.callback(self.cog, inter, amount=100, include_pinned=True)
            pinned_human_msg.delete.assert_awaited_once()
            sticky_id_msg.delete.assert_not_called()
            welcome_desk_msg.delete.assert_not_called()
            active_review_msg.delete.assert_not_called()

    async def test_filters_user_contains_target_type_and_until_message_link(self):
        inter = self._build_interaction()
        alice = _make_author(222222222222222222, "Alice", is_bot=False)
        bob = _make_author(333333333333333333, "Bob", is_bot=False)
        other_bot = _make_author(444444444444444444, "HelperBot", is_bot=True)

        m_until_target = 123456789012345670
        link_str = f"https://discord.com/channels/{self.guild.id}/{self.channel.id}/{m_until_target}"

        m1 = _make_message(123456789012345690, "check this link https://example.com promo", author=alice)
        m2 = _make_message(123456789012345685, "plain chat promo", author=alice)
        m3 = _make_message(123456789012345680, "bot promo https://example.com", author=other_bot)
        m4 = _make_message(123456789012345675, "check this link https://example.com promo", author=bob)
        m_boundary = _make_message(123456789012345670, "check this link https://example.com promo", author=alice)
        m_older = _make_message(123456789012345660, "check this link https://example.com promo", author=alice)

        feed = [m1, m2, m3, m4, m_boundary, m_older]
        self.channel.history = MagicMock(side_effect=lambda limit=250: _AsyncHistory(feed, limit))

        with patch("cogs.profile.is_officer", return_value=True), \
             patch("database.get_setting", return_value=""), \
             patch("database.get_open_attendance_signup_panels", return_value=[]), \
             patch("database.log_security_event"):
            await self.cog.prune_command.callback(
                self.cog,
                inter,
                amount=50,
                user=alice,
                contains="PROMO",
                target_type="Links Only",
                until_message_id=link_str,
            )

        # Only m1 matches user=alice + contains="PROMO" + Links Only + newer than until_message_id
        m1.delete.assert_awaited_once()
        m2.delete.assert_not_called()
        m3.delete.assert_not_called()
        m4.delete.assert_not_called()
        m_boundary.delete.assert_not_called()
        m_older.delete.assert_not_called()

    async def test_bot_and_attachment_filters(self):
        bot_other = _make_author(555555555555555555, "OtherBot", is_bot=True)
        human = _make_author(666666666666666666, "Human", is_bot=False)

        bot_msg = _make_message(100, "beep", author=bot_other)
        human_img_msg = _make_message(101, "screenshot", author=human, attachments=[MagicMock()])
        human_txt_msg = _make_message(102, "text", author=human)

        self.assertTrue(profile_cog._message_matches_prune_filters(bot_msg, None, None, "Bots Only"))
        self.assertFalse(profile_cog._message_matches_prune_filters(human_txt_msg, None, None, "Bots Only"))
        self.assertTrue(profile_cog._message_matches_prune_filters(human_txt_msg, None, None, "Humans Only"))
        self.assertFalse(profile_cog._message_matches_prune_filters(bot_msg, None, None, "Humans Only"))
        self.assertTrue(profile_cog._message_matches_prune_filters(human_img_msg, None, None, "Images & Attachments"))
        self.assertFalse(profile_cog._message_matches_prune_filters(human_txt_msg, None, None, "Images & Attachments"))

    async def test_amount_over_100_prompts_confirmation_and_executes_or_cancels(self):
        inter = self._build_interaction()
        m1 = _make_message(9502, "msg 1")
        m2 = _make_message(9501, "msg 2")
        self.channel.history = MagicMock(side_effect=lambda limit=1250: _AsyncHistory([m1, m2], limit))

        with patch("cogs.profile.is_officer", return_value=True), \
             patch("database.get_setting", return_value=""), \
             patch("database.get_open_attendance_signup_panels", return_value=[]), \
             patch("database.log_security_event") as mock_audit:
            await self.cog.prune_command.callback(self.cog, inter, amount=250)

            # Prompt sent ephemerally without deleting yet
            self.channel.delete_messages.assert_not_called()
            inter.response.send_message.assert_awaited_once()
            view = inter.response.send_message.call_args[1]["view"]
            self.assertIsInstance(view, profile_cog.PruneConfirmationView)
            self.assertEqual(view.confirm_btn.label, "Confirm Prune (250)")

            # Different officer blocked
            other_inter = self._build_interaction(user=self.non_officer)
            allowed = await view.interaction_check(other_inter)
            self.assertFalse(allowed)
            self.assertIn("Action Reserved", other_inter.response.send_message.call_args[0][0])

            # Confirm executes prune
            confirm_inter = self._build_interaction(user=self.officer)
            await view.confirm_btn.callback(confirm_inter)
            self.channel.delete_messages.assert_awaited_once_with([m1, m2])
            self.assertTrue(view.is_finished())
            mock_audit.assert_called_once()

            # Cancel deletes zero messages
            self.channel.delete_messages.reset_mock()
            cancel_view = profile_cog.PruneConfirmationView(officer_id=self.officer.id, amount=250)
            cancel_inter = self._build_interaction(user=self.officer)
            await cancel_view.cancel_btn.callback(cancel_inter)
            self.channel.delete_messages.assert_not_called()
            self.assertTrue(cancel_view.is_finished())
            self.assertIn("Prune cancelled", cancel_inter.response.edit_message.call_args[1]["content"])


if __name__ == "__main__":
    unittest.main()
