import pytest
import asyncio
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
import discord
from discord.ext import commands

import database
from cogs.guild_auction import LiveAuctionControlView, GuildAuction, is_auction_manager
from services.discord_utils import COMMANDER_ROLE_ID

TEST_MSG_IDS = [888111222333, 777111001, 777111002, 666111222, 555111222, 99990001]


@pytest.fixture(autouse=True)
def clean_test_rows():
    database.init_auction_tables()
    placeholders = ",".join("?" for _ in TEST_MSG_IDS)
    database.execute_query(f"DELETE FROM auction_requests WHERE message_id IN ({placeholders})", tuple(TEST_MSG_IDS), commit=True)
    yield
    database.execute_query(f"DELETE FROM auction_requests WHERE message_id IN ({placeholders})", tuple(TEST_MSG_IDS), commit=True)


def test_live_auction_dropdown_items():
    msg_id = 888111222333
    units = [
        {
            "request_id": f"{msg_id}-1-1",
            "message_id": msg_id,
            "user_id": 1001,
            "ign": "CardMaster",
            "team": "Elite",
            "category": "Card",
            "item": "Test Dracula Card Live",
            "canonical_item": "Test Dracula Card Live",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": f"https://discord.com/1/{msg_id}",
            "sheet_synced": 0,
        },
        {
            "request_id": f"{msg_id}-2-1",
            "message_id": msg_id,
            "user_id": 1002,
            "ign": "BowHunter",
            "team": "Sub",
            "category": "Gear",
            "item": "Test Royal Cold Heart Live",
            "canonical_item": "Test Royal Cold Heart Live",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": f"https://discord.com/1/{msg_id}",
            "sheet_synced": 0,
        },
    ]
    database.save_auction_request_units(units)

    # Test all categories
    all_items = database.get_active_auction_items_dropdown(category="All")
    item_names = [it["item"] for it in all_items]
    assert "Test Dracula Card Live" in item_names
    assert "Test Royal Cold Heart Live" in item_names

    # Test Card filter
    card_items = database.get_active_auction_items_dropdown(category="Card")
    assert any(it["item"] == "Test Dracula Card Live" for it in card_items)
    assert not any(it["item"] == "Test Royal Cold Heart Live" for it in card_items)

    # Test Gear filter
    gear_items = database.get_active_auction_items_dropdown(category="Gear")
    assert any(it["item"] == "Test Royal Cold Heart Live" for it in gear_items)
    assert not any(it["item"] == "Test Dracula Card Live" for it in gear_items)


def test_fair_share_queue_rotation():
    """
    Verifies that when Member A has multiple units requested (e.g. Unit 1/2 and Unit 2/2)
    and Member B has 1 unit requested after Member A's initial submission:
    Awarding Unit 1 to Member A rotates Member A's remaining unit (2/2) behind Member B.
    B10-F05: Uses UTC-relative timestamps to prevent clock skew / timezone drift.
    """
    msg_a = 777111001
    msg_b = 777111002
    user_a = 2001
    user_b = 2002
    item_name = "Test Unique Bow 99"

    now_utc = datetime.now(timezone.utc)
    t0 = (now_utc - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
    t0_plus = (now_utc - timedelta(minutes=9, seconds=59)).strftime("%Y-%m-%d %H:%M:%S")
    t1 = (now_utc - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")

    try:
        # Member A requests 2 units of item_name at T0
        database.execute_query(
            """
            INSERT INTO auction_requests 
            (request_id, message_id, user_id, ign, team, category, item, canonical_item, unit_label, qty_total, status, message_link, created_at, updated_at, sheet_synced)
            VALUES 
            (?, ?, ?, ?, 'Elite', 'Gear', ?, ?, '1/2', 2, 'Pending', '', ?, ?, 0),
            (?, ?, ?, ?, 'Elite', 'Gear', ?, ?, '2/2', 2, 'Pending', '', ?, ?, 0)
            """,
            (f"{msg_a}-1-1", msg_a, user_a, "MemberA", item_name, item_name, t0, t0,
             f"{msg_a}-1-2", msg_a, user_a, "MemberA", item_name, item_name, t0_plus, t0_plus),
            commit=True
        )

        # Member B requests 1 unit at T1 (after Member A)
        database.execute_query(
            """
            INSERT INTO auction_requests 
            (request_id, message_id, user_id, ign, team, category, item, canonical_item, unit_label, qty_total, status, message_link, created_at, updated_at, sheet_synced)
            VALUES 
            (?, ?, ?, ?, 'Sub', 'Gear', ?, ?, '1/1', 1, 'Pending', '', ?, ?, 0)
            """,
            (f"{msg_b}-1-1", msg_b, user_b, "MemberB", item_name, item_name, t1, t1),
            commit=True
        )

        # Initial line check: Member A is #1 with unit 1/2
        q_initial = database.get_item_bidders_live_queue(item_name)
        assert len(q_initial) == 3
        assert q_initial[0]["user_id"] == user_a
        assert q_initial[0]["unit_label"] == "1/2"

        # Officer awards Unit 1 to Member A
        awarded = database.award_auction_unit_direct(f"{msg_a}-1-1", event_source="Guild League (GL)", officer_id=9999)
        assert awarded is not None
        assert awarded["status"] == "Awarded"

        # Queue re-check: Member B must now be #1 in line! Member A's remaining unit 2/2 is rotated to #2!
        q_after = database.get_item_bidders_live_queue(item_name)
        assert len(q_after) == 2
        assert q_after[0]["user_id"] == user_b
        assert q_after[0]["ign"] == "MemberB"
        assert q_after[1]["user_id"] == user_a
        assert q_after[1]["unit_label"] == "2/2"
    finally:
        database.execute_query("DELETE FROM auction_requests WHERE message_id IN (?, ?)", (msg_a, msg_b), commit=True)


def test_pass_auction_unit_direct():
    """
    Tests that Pass/Skip moves a bidder to the back of the queue by updating created_at to NOW().
    B10-F05: Uses UTC-relative timestamps to prevent clock skew / timezone drift.
    """
    msg_id = 666111222
    item_name = "Test Ghostring Card Live"
    now_utc = datetime.now(timezone.utc)
    t0 = (now_utc - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
    t1 = (now_utc - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")

    try:
        database.execute_query(
            """
            INSERT INTO auction_requests 
            (request_id, message_id, user_id, ign, team, category, item, canonical_item, unit_label, qty_total, status, message_link, created_at, updated_at, sheet_synced)
            VALUES 
            (?, ?, 3001, 'BidderOne', 'Elite', 'Card', ?, ?, '1/1', 1, 'Pending', '', ?, ?, 0),
            (?, ?, 3002, 'BidderTwo', 'Elite', 'Card', ?, ?, '1/1', 1, 'Pending', '', ?, ?, 0)
            """,
            (f"{msg_id}-1-1", msg_id, item_name, item_name, t0, t0,
             f"{msg_id}-2-1", msg_id, item_name, item_name, t1, t1),
            commit=True
        )

        q = database.get_item_bidders_live_queue(item_name)
        assert q[0]["ign"] == "BidderOne"

        # Pass on BidderOne
        passed = database.pass_auction_unit_direct(f"{msg_id}-1-1")
        assert passed is not None

        # BidderTwo is now #1!
        q_after = database.get_item_bidders_live_queue(item_name)
        assert q_after[0]["ign"] == "BidderTwo"
        assert q_after[1]["ign"] == "BidderOne"
    finally:
        database.execute_query("DELETE FROM auction_requests WHERE message_id = ?", (msg_id,), commit=True)


def test_is_auction_manager_permissions():
    # Regular member
    reg_member = MagicMock()
    reg_role = MagicMock()
    reg_role.id = 111111111
    reg_member.roles = [reg_role]
    with patch("cogs.guild_auction.is_officer", return_value=False):
        assert is_auction_manager(reg_member) is False

    # Commander role (1556295126979190886)
    cmd_member = MagicMock()
    cmd_role = MagicMock()
    cmd_role.id = COMMANDER_ROLE_ID
    cmd_member.roles = [cmd_role]
    with patch("cogs.guild_auction.is_officer", return_value=False):
        assert is_auction_manager(cmd_member) is True

    # Full Officer
    officer_member = MagicMock()
    with patch("cogs.guild_auction.is_officer", return_value=True):
        assert is_auction_manager(officer_member) is True


def test_live_auction_control_view_embed_and_history():
    async def _test():
        msg_id = 555111222
        item_name = "Test Luminous Aegis Live"
        database.execute_query(
            """
            INSERT INTO auction_requests 
            (request_id, message_id, user_id, ign, team, category, item, canonical_item, unit_label, qty_total, status, message_link, created_at, updated_at, sheet_synced)
            VALUES 
            (?, ?, 4001, 'TopBidder', 'Elite', 'Relic', ?, ?, '1/1', 1, 'Pending', '', '2026-10-08 08:00:00', '2026-10-08 08:00:00', 0)
            """,
            (f"{msg_id}-1-1", msg_id, item_name, item_name),
            commit=True
        )

        view = LiveAuctionControlView(
            event_name="Mirror World",
            selected_category="Relic",
            selected_item=item_name
        )
        assert view.selected_item == item_name

        embed = view.build_live_session_embed()
        # Check title and content
        assert "Live Auction Session • Mirror World" in embed.title
        assert "TopBidder" in embed.description
        assert item_name in embed.description
        # Strict brand requirement: NO mentioning google sheet!
        assert "Google Sheet" not in embed.description
        assert "google sheet" not in embed.description.lower()
        assert "LUNARIS Guild Auction • Automated Ledger" in embed.footer.text

        # Simulate award
        interaction = AsyncMock()
        interaction.user.id = 9999
        interaction.channel = AsyncMock()

        await view.award_callback(interaction)

        # Awarded history at the bottom of the embed
        embed_after = view.build_live_session_embed()
        assert "### 📜 Awarded This Session" in embed_after.description
        assert "TopBidder" in embed_after.description
        assert len(view.session_awarded_history) == 1
        assert view.session_awarded_history[0]["item"] == item_name

    asyncio.run(_test())


def test_auction_command_tree_registration():
    async def _run():
        intents = discord.Intents.default()
        bot = commands.Bot(command_prefix="!", intents=intents)
        await bot.load_extension("cogs.guild_auction")

        commands_by_name = {cmd.name: cmd for cmd in bot.tree.get_commands()}
        assert "auction" in commands_by_name
        auction_cmd = commands_by_name["auction"]
        assert isinstance(auction_cmd, discord.app_commands.Group)
        sub_names = {s.name for s in auction_cmd.commands}
        assert "live" in sub_names

    asyncio.run(_run())
