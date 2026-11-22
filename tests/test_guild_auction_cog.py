import pytest
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone
import discord

import config
import database
from cogs.guild_auction import GuildAuction, AuctionQueueView


@pytest.fixture
def auction_cog():
    bot = MagicMock()
    bot.loop = MagicMock()
    bot.user = MagicMock()
    bot.wait_until_ready = AsyncMock()
    with patch("discord.ext.tasks.Loop.start"):
        cog = GuildAuction(bot)
    return cog


def test_build_sticky_embed(auction_cog):
    embed = auction_cog.build_sticky_embed()
    assert "LUNARIS GUILD AUCTION REQUESTS" in embed.title
    assert "Category: Card" in embed.description
    assert "Category: Gear\nItem: Royal Cold Heart" in embed.description
    assert "Allowed Categories" in embed.description
    assert embed.color.value == 0xD4AF37


def test_ensure_sticky_with_queue_view(auction_cog):
    async def _test():
        channel = MagicMock()

        async def empty_history(*args, **kwargs):
            if False:
                yield None

        channel.history = empty_history
        channel.send = AsyncMock()
        new_msg = MagicMock()
        new_msg.id = 888999
        channel.send.return_value = new_msg

        with patch("database.set_setting") as mock_set:
            await auction_cog.ensure_sticky(channel)
            channel.send.assert_called_once()
            call_kwargs = channel.send.call_args[1]
            assert "embed" in call_kwargs
            assert "content" not in call_kwargs
            assert "view" in call_kwargs
            assert isinstance(call_kwargs["view"], AuctionQueueView)
            mock_set.assert_called_with("guild_auction_sticky_msg_id", "888999")

    asyncio.run(_test())


def test_auction_queue_view_callbacks():
    async def _test():
        view = AuctionQueueView()
        interaction = MagicMock()
        interaction.user.id = 123456789
        interaction.user.display_name = "Jujubee"
        interaction.channel_id = 1556068360784191588
        interaction.response = MagicMock()
        interaction.response.send_message = AsyncMock()
        interaction.response.edit_message = AsyncMock()

        fake_queue = {
            "Lvl 90 Royal Orleans Necklace": [
                {"ign": "Jujubee", "qty": 1, "first_requested": "2026-10-04 10:00:00"},
                {"ign": "Hongs", "qty": 1, "first_requested": "2026-10-04 10:05:00"},
            ]
        }

        with patch("database.get_pending_bidding_queue", return_value=fake_queue):
            with patch("cogs.guild_auction.UserEphemeralManager.register", new_callable=AsyncMock) as mock_register:
                # 1. Test launching panel from sticky button
                await view._launch_ephemeral_panel(interaction, "Gear")

                interaction.response.send_message.assert_called_once()
                call_kwargs = interaction.response.send_message.call_args[1]
                assert call_kwargs.get("ephemeral") is True
                embed = call_kwargs.get("embed")
                assert embed is not None
                assert "Lvl 90 Royal Orleans Necklace" in embed.description
                assert "Jujubee" in embed.description
                assert "Hongs" in embed.description
                # Verify strictly NO Elite or Sub tags
                assert "[Elite]" not in embed.description
                assert "[Sub]" not in embed.description
                mock_register.assert_called_once()

                # 2. Test panel view in-place tab switching
                panel_view = call_kwargs.get("view")
                assert panel_view is not None
                await panel_view.switch_tab(interaction, "Card")
                interaction.response.edit_message.assert_called_once()
                edit_kwargs = interaction.response.edit_message.call_args[1]
                assert "Card Bidding Queue" in edit_kwargs["embed"].title

                # 3. Test panel view switching to My Bids
                with patch("database.get_user_active_bids", return_value=[]):
                    await panel_view.switch_tab(interaction, "My Bids")
                    assert interaction.response.edit_message.call_count == 2
                    edit_kwargs2 = interaction.response.edit_message.call_args[1]
                    assert "My Guild Auction Bids" in edit_kwargs2["embed"].title

    asyncio.run(_test())


def test_resolve_member_identity_unmapped(auction_cog):
    member = MagicMock(spec=discord.Member)
    member.id = 999999999
    with patch("database.get_member_by_user_id", return_value=None):
        ign, team = auction_cog._resolve_member_identity(member)
        assert ign is None
        assert team == ""


def test_resolve_member_identity_mapped(auction_cog):
    member = MagicMock(spec=discord.Member)
    member.id = 123456789
    role_elite = MagicMock()
    role_elite.id = config.ELITE_ROLE_ID
    member.roles = [role_elite]

    with patch("database.get_member_by_user_id", return_value={"ign": "SuperSniper", "user_id": 123456789}):
        ign, team = auction_cog._resolve_member_identity(member)
        assert ign == "SuperSniper"
        assert team == ""


def test_process_auction_message_unmapped(auction_cog):
    async def _test():
        msg = MagicMock(spec=discord.Message)
        msg.author = MagicMock(spec=discord.Member)
        msg.author.id = 111222333
        msg.author.mention = "<@111222333>"
        msg.author.bot = False
        msg.content = "Category: Card\nItem: Orc Hero Card\nQty: 1"
        msg.channel = MagicMock()
        msg.channel.send = AsyncMock()
        msg.add_reaction = AsyncMock()

        with patch.object(auction_cog, "_resolve_member_identity", return_value=(None, "")):
            with patch.object(auction_cog, "trigger_sticky"):
                await auction_cog._process_auction_message(msg)

        msg.add_reaction.assert_called_with("❌")
        msg.channel.send.assert_called_once()
        assert "not yet linked to an approved IGN" in msg.channel.send.call_args[0][0]

    asyncio.run(_test())


def test_process_auction_message_invalid_format(auction_cog):
    async def _test():
        msg = MagicMock(spec=discord.Message)
        msg.author = MagicMock(spec=discord.Member)
        msg.author.id = 123456789
        msg.author.mention = "<@123456789>"
        msg.author.bot = False
        msg.content = "Lv 90 Royal Rogue Treasure / Royal Cold Heart"
        msg.channel = MagicMock()
        msg.channel.send = AsyncMock()
        msg.add_reaction = AsyncMock()

        with patch.object(auction_cog, "_resolve_member_identity", return_value=("SuperSniper", "Elite")):
            with patch.object(auction_cog, "trigger_sticky"):
                await auction_cog._process_auction_message(msg)

        msg.add_reaction.assert_called_with("❌")
        msg.channel.send.assert_called_once()
        assert "Invalid auction format" in msg.channel.send.call_args[0][0]
        # Verify push notification pings are suppressed
        allowed_mentions = msg.channel.send.call_args[1].get("allowed_mentions")
        assert allowed_mentions is not None
        assert allowed_mentions.users is False

    asyncio.run(_test())


def test_process_auction_message_catchup_silent(auction_cog):
    """Verify that during catchup, invalid/unmapped/excessive messages are completely silent (no send, no reactions)."""
    async def _test():
        msg = MagicMock(spec=discord.Message)
        msg.author = MagicMock(spec=discord.Member)
        msg.author.id = 123456789
        msg.author.bot = False
        msg.content = "Just random old chatter from hours ago"
        msg.channel = MagicMock()
        msg.channel.send = AsyncMock()
        msg.add_reaction = AsyncMock()

        # 1. Invalid format during catchup
        with patch.object(auction_cog, "_resolve_member_identity", return_value=("SuperSniper", "")):
            await auction_cog._process_auction_message(msg, is_catchup=True)

        msg.channel.send.assert_not_called()
        msg.add_reaction.assert_not_called()

        # 2. Unmapped user during catchup
        with patch.object(auction_cog, "_resolve_member_identity", return_value=(None, "")):
            await auction_cog._process_auction_message(msg, is_catchup=True)

        msg.channel.send.assert_not_called()
        msg.add_reaction.assert_not_called()

        # 3. Abuse guard during catchup
        msg.content = "Category: Card\nItem: Orc Hero Card\nQty: 5"
        with patch.object(auction_cog, "_resolve_member_identity", return_value=("SuperSniper", "")):
            with patch("database.get_pending_units_count", return_value=18):
                await auction_cog._process_auction_message(msg, is_catchup=True)

        msg.channel.send.assert_not_called()
        msg.add_reaction.assert_not_called()

    asyncio.run(_test())


def test_process_auction_message_abuse_guard(auction_cog):
    async def _test():
        msg = MagicMock(spec=discord.Message)
        msg.author = MagicMock(spec=discord.Member)
        msg.author.id = 123456789
        msg.author.mention = "<@123456789>"
        msg.author.bot = False
        msg.content = "Category: Card\nItem: Orc Hero Card\nQty: 5"
        msg.channel = MagicMock()
        msg.channel.send = AsyncMock()
        msg.add_reaction = AsyncMock()

        with patch.object(auction_cog, "_resolve_member_identity", return_value=("SuperSniper", "Elite")):
            with patch("database.get_pending_units_count", return_value=18):
                with patch.object(auction_cog, "trigger_sticky"):
                    await auction_cog._process_auction_message(msg)

        msg.add_reaction.assert_called_with("⚠️")
        msg.channel.send.assert_called_once()
        assert "exceeds the limit of 20" in msg.channel.send.call_args[0][0]

    asyncio.run(_test())


def test_process_auction_message_valid(auction_cog):
    async def _test():
        msg = MagicMock(spec=discord.Message)
        msg.id = 555666777
        msg.jump_url = "https://discord.com/channels/1/2/555666777"
        msg.created_at = datetime(2026, 10, 4, 10, 0, 0, tzinfo=timezone.utc)
        msg.author = MagicMock(spec=discord.Member)
        msg.author.id = 123456789
        msg.author.bot = False
        msg.content = "Category: Card\nItem: Orc Hero Card\nQty: 2"
        msg.channel = MagicMock()
        msg.add_reaction = AsyncMock()
        msg.remove_reaction = AsyncMock()

        with patch.object(auction_cog, "_resolve_member_identity", return_value=("SuperSniper", "Elite")):
            with patch("database.get_pending_units_count", return_value=0):
                with patch("database.save_auction_request_units") as mock_save:
                    with patch.object(auction_cog, "sync_to_sheets", new_callable=AsyncMock):
                        with patch.object(auction_cog, "trigger_sticky"):
                            await auction_cog._process_auction_message(msg)

        msg.add_reaction.assert_called_with("✅")
        mock_save.assert_called_once()
        units = mock_save.call_args[0][0]
        assert len(units) == 2
        assert units[0]["request_id"] == "555666777-1-1"
        assert units[0]["unit_label"] == "1/2"
        assert units[0]["team"] == "Elite"
        assert units[0]["ign"] == "SuperSniper"
        assert units[1]["request_id"] == "555666777-1-2"
        assert units[1]["unit_label"] == "2/2"

    asyncio.run(_test())


@pytest.mark.anyio
async def test_on_raw_message_edit_blocks_modifications(auction_cog):
    payload = MagicMock(spec=discord.RawMessageUpdateEvent)
    payload.channel_id = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
    payload.message_id = 999888777

    channel = MagicMock()
    channel.send = AsyncMock()
    message = MagicMock(spec=discord.Message)
    message.id = 999888777
    message.author = MagicMock(spec=discord.Member)
    message.author.bot = False
    message.author.mention = "<@12345>"
    message.add_reaction = AsyncMock()
    channel.fetch_message = AsyncMock(return_value=message)
    auction_cog.bot.get_channel = MagicMock(return_value=channel)

    with patch("database.get_setting", return_value=""):
        with patch("database.replace_auction_requests_for_message") as mock_replace:
            with patch("database.save_auction_request_units") as mock_save:
                await auction_cog.on_raw_message_edit(payload)

    message.add_reaction.assert_called_once_with("⚠️")
    channel.send.assert_called_once()
    sent_text = channel.send.call_args[0][0]
    assert "Bid message edits are disabled. Please submit a new bid or cancel." in sent_text
    assert channel.send.call_args[1].get("delete_after") == 20
    mock_replace.assert_not_called()
    mock_save.assert_not_called()


@pytest.mark.anyio
async def test_on_raw_message_edit_ignores_other_channels(auction_cog):
    payload = MagicMock(spec=discord.RawMessageUpdateEvent)
    payload.channel_id = 123456789  # different channel
    payload.message_id = 999888777

    channel = MagicMock()
    auction_cog.bot.get_channel = MagicMock(return_value=channel)

    await auction_cog.on_raw_message_edit(payload)
    channel.fetch_message.assert_not_called()



def test_on_message_portal_award_bot_embed_triggers_sticky_and_fast_ingest(auction_cog):
    """Web Portal award/request embeds (author.bot=True) must move sticky down and reconcile SQLite."""
    async def _test():
        target_ch_id = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
        channel = MagicMock()
        channel.id = target_ch_id

        portal_embed = discord.Embed(
            title="🎉 Auction Loot Awarded!",
            description="**1 unit of Blade of Oblivion: Sage** was awarded through the guild portal.",
        )
        portal_embed.set_footer(text="LUNARIS Guild Auction • Item Distribution Ledger")

        msg = MagicMock(spec=discord.Message)
        msg.id = 777000111
        msg.channel = channel
        msg.author = MagicMock()
        msg.author.bot = True
        msg.content = ""
        msg.embeds = [portal_embed]
        msg.components = []

        with patch("database.get_setting", return_value="111000"):
            with patch.object(auction_cog, "trigger_sticky") as mock_trigger:
                with patch.object(auction_cog, "_reconcile_portal_auction_event", new_callable=AsyncMock) as mock_reconcile:
                    await auction_cog.on_message(msg)
                    await asyncio.sleep(0)

        mock_trigger.assert_called_once_with(channel, delay=3.5)
        mock_reconcile.assert_awaited_once()

    asyncio.run(_test())


def test_on_message_ignores_own_sticky_even_before_id_persisted(auction_cog):
    """Sticky message itself must NEVER trigger another sticky repost (prevents infinite loop)."""
    async def _test():
        target_ch_id = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
        channel = MagicMock()
        channel.id = target_ch_id

        sticky_embed = auction_cog.build_sticky_embed()
        msg = MagicMock(spec=discord.Message)
        msg.id = 999888111  # Not yet stored in guild_auction_sticky_msg_id!
        msg.channel = channel
        msg.author = MagicMock()
        msg.author.bot = True
        msg.content = ""
        msg.embeds = [sticky_embed]
        msg.components = []

        # Also test transient edit warning notice
        warn_msg = MagicMock(spec=discord.Message)
        warn_msg.id = 999888222
        warn_msg.channel = channel
        warn_msg.author = MagicMock()
        warn_msg.author.bot = True
        warn_msg.content = "⚠️ <@123> **Bid message edits are disabled. Please submit a new bid or cancel.**"
        warn_msg.embeds = []
        warn_msg.components = []

        with patch("database.get_setting", return_value="111000"):
            with patch.object(auction_cog, "trigger_sticky") as mock_trigger:
                await auction_cog.on_message(msg)
                await auction_cog.on_message(warn_msg)

        mock_trigger.assert_not_called()

    asyncio.run(_test())


def test_ensure_sticky_send_first_silent_and_suppresses_self_delete_event(auction_cog):
    """ensure_sticky sends silent sticky first, deletes tracked old ID, and suppresses self-delete loop."""
    async def _test():
        target_ch_id = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
        auction_cog.bot.user.id = 555000

        call_order = []

        latest_portal_msg = MagicMock()
        latest_portal_msg.id = 2002
        latest_portal_msg.author = MagicMock()
        latest_portal_msg.author.id = 555000
        latest_portal_msg.embeds = [discord.Embed(title="🎉 Auction Loot Awarded!")]
        latest_portal_msg.components = []

        channel = MagicMock()
        channel.id = target_ch_id

        async def fake_history(limit=40):
            yield latest_portal_msg

        channel.history = fake_history

        partial_old = MagicMock()
        async def _del_old():
            call_order.append("delete_old")
        partial_old.delete = _del_old
        channel.get_partial_message = MagicMock(return_value=partial_old)

        new_msg = MagicMock()
        new_msg.id = 3003
        async def _send_new(*args, **kwargs):
            call_order.append(("send_new", kwargs.get("silent")))
            return new_msg
        channel.send = AsyncMock(side_effect=_send_new)

        with patch("database.get_setting", return_value="1001"):
            with patch("database.set_setting") as mock_set:
                await auction_cog.ensure_sticky(channel)

        assert call_order == [("send_new", True), "delete_old"]
        mock_set.assert_called_with("guild_auction_sticky_msg_id", "3003")

        # Simulate Discord Gateway delivering MESSAGE_DELETE for old sticky 1001
        del_payload = MagicMock(spec=discord.RawMessageDeleteEvent)
        del_payload.channel_id = target_ch_id
        del_payload.message_id = 1001
        with patch.object(auction_cog, "trigger_sticky") as mock_retrigger:
            await auction_cog.on_raw_message_delete(del_payload)
            mock_retrigger.assert_not_called()

    asyncio.run(_test())


def test_auction_queue_view_uses_single_icon_free_website_link_button():
    """AuctionQueueView displays a single icon-free link button to /auction."""
    async def _test():
        with patch("config.WEB_URL", "https://www.lunaris-guild.online"):
            view = AuctionQueueView()
            assert len(view.children) == 1
            btn = view.children[0]
            assert isinstance(btn, discord.ui.Button)
            assert btn.style == discord.ButtonStyle.link
            assert btn.label == "Open Guild Auction Website"
            assert btn.url == "https://www.lunaris-guild.online/auction"
            assert btn.emoji is None

    asyncio.run(_test())


def test_ensure_sticky_upgrades_legacy_4_button_sticky_in_place(auction_cog):
    """ensure_sticky edits an existing legacy 4-button sticky in-place to the 1-button /auction link view."""
    async def _test():
        legacy_buttons = [
            MagicMock(custom_id=f"auction_queue_btn_{c}", url=None, emoji="🎴", label=c)
            for c in ("card", "gear", "relic", "my_bids")
        ]
        legacy_row = MagicMock(children=legacy_buttons)

        legacy_sticky = MagicMock()
        legacy_sticky.id = 5050
        legacy_sticky.author = MagicMock(id=auction_cog.bot.user.id, bot=True)
        legacy_sticky.embeds = [discord.Embed(title="🎴 LUNARIS GUILD AUCTION REQUESTS")]
        legacy_sticky.components = [legacy_row]
        legacy_sticky.edit = AsyncMock()

        channel = MagicMock()
        channel.id = 1556068360784191588
        channel.send = AsyncMock()

        async def fake_history(limit=1):
            yield legacy_sticky

        channel.history = fake_history

        with patch("config.WEB_URL", "https://www.lunaris-guild.online"), \
             patch("database.get_setting", return_value="5050"), \
             patch("database.set_setting") as mock_set:
            await auction_cog.ensure_sticky(channel)

        channel.send.assert_not_called()
        legacy_sticky.edit.assert_awaited_once()
        edit_kwargs = legacy_sticky.edit.call_args[1]
        assert isinstance(edit_kwargs["view"], AuctionQueueView)
        assert len(edit_kwargs["view"].children) == 1
        assert edit_kwargs["view"].children[0].url == "https://www.lunaris-guild.online/auction"
        assert edit_kwargs["view"].children[0].emoji is None
        mock_set.assert_called_with("guild_auction_sticky_msg_id", "5050")

    asyncio.run(_test())

