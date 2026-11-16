import asyncio
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
import discord

import config
import database


@pytest.fixture
def isolated_ui_db(tmp_path, monkeypatch):
    import db

    db_file = tmp_path / "test_step_1_4d_events_ui.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    db.initialize_all_databases(raise_on_error=True)
    return db_file


@pytest.fixture
def auction_cog():
    import sys
    import cogs
    import cogs.guild_auction as ga_mod

    setattr(cogs, "guild_auction", ga_mod)
    sys.modules["cogs.guild_auction"] = ga_mod

    bot = MagicMock()
    bot.loop = MagicMock()
    bot.user = MagicMock()
    bot.wait_until_ready = AsyncMock()
    with patch("discord.ext.tasks.Loop.start"):
        cog = ga_mod.GuildAuction(bot)
    return cog


def test_b10_f07_and_f08_catch_up_scan_multi_page_recovery_watermark_and_offline_deletes(isolated_ui_db, auction_cog):
    """
    B10-F07 & B10-F08:
    - _catch_up_scan honors guild_auction_last_active_ts beyond 30 minutes (e.g. 3 hours offline).
    - Paginates across >50 messages without dropping messages 51+.
    - Reconciles pending Discord-originated bids whose messages were deleted during downtime.
    - Does not jump guild_auction_last_active_ts to now_utc if a message fails processing mid-scan.
    """
    now_utc = datetime.now(timezone.utc)
    three_hours_ago = now_utc - timedelta(hours=3)
    database.set_setting("guild_auction_last_active_ts", three_hours_ago.isoformat())

    # Seed a pending bid whose message (99001) was posted 2 hours ago and deleted while bot was offline
    deleted_msg_time = (now_utc - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
    database.save_auction_request_units([
        {
            "request_id": "99001-1-1",
            "message_id": 99001,
            "user_id": 501,
            "ign": "OfflineDeleter",
            "category": "Card",
            "item": "Ghostring Card",
            "canonical_item": "Ghostring Card",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/99001",
            "created_at": deleted_msg_time,
            "updated_at": deleted_msg_time,
            "sheet_synced": 1,
        }
    ])

    # Build 60 missed messages posted between 2.5h and 1h ago
    missed_messages = []
    for idx in range(60):
        m = MagicMock(spec=discord.Message)
        m.id = 80000 + idx
        m.created_at = three_hours_ago + timedelta(minutes=idx + 1)
        m.author = MagicMock(spec=discord.Member)
        m.author.id = 700 + idx
        m.author.bot = False
        m.content = "Category: Card\nItem: Phreeoni Card\nQty: 1"
        missed_messages.append(m)

    channel = MagicMock(spec=discord.TextChannel)

    def _history(limit=100, after=None, oldest_first=True):
        after_dt = after.created_at if hasattr(after, "created_at") else after
        matching = [m for m in missed_messages if after_dt is None or m.created_at > after_dt]
        page = matching[:limit]

        async def _gen():
            for item in page:
                yield item

        return _gen()

    channel.history = MagicMock(side_effect=_history)

    async def _fetch_msg(mid):
        if int(mid) == 99001:
            resp = MagicMock()
            resp.status = 404
            resp.reason = "Not Found"
            raise discord.NotFound(resp, "Unknown Message")
        m = MagicMock(spec=discord.Message)
        m.id = mid
        return m

    channel.fetch_message = AsyncMock(side_effect=_fetch_msg)

    processed_ids = []

    async def _mock_process(msg, is_catchup=False):
        assert is_catchup is True
        processed_ids.append(msg.id)

    async def _run_success():
        with patch.object(auction_cog, "_process_auction_message", side_effect=_mock_process):
            with patch("cogs.guild_auction.cancel_auction_requests_in_supabase") as mock_sb_cancel:
                await auction_cog._catch_up_scan(channel, page_size=25, max_pages=10)
                return mock_sb_cancel

    asyncio.run(_run_success())

    # All 60 messages across 3 pages (25 + 25 + 10) were recovered!
    assert len(processed_ids) == 60
    assert processed_ids[0] == 80000
    assert processed_ids[-1] == 80059

    # Offline-deleted message 99001 was reconciled and cancelled in SQLite
    rec_99001 = database.get_auction_request_by_id("99001-1-1")
    assert "Cancelled" in rec_99001["status"]
    assert rec_99001["sheet_synced"] == 0

    # Now test partial failure: if message #3 raises an exception, watermark stops at message #2
    database.set_setting("guild_auction_last_active_ts", three_hours_ago.isoformat())

    async def _failing_process(msg, is_catchup=False):
        if msg.id == 80002:
            raise RuntimeError("Simulated DB failure on message 80002")

    async def _run_partial_failure():
        with patch.object(auction_cog, "_process_auction_message", side_effect=_failing_process):
            await auction_cog._catch_up_scan(channel, page_size=25, max_pages=10)

    asyncio.run(_run_partial_failure())
    saved_watermark = database.get_setting("guild_auction_last_active_ts", "")
    assert saved_watermark == missed_messages[1].created_at.isoformat()


def test_b10_f08_on_raw_bulk_message_delete_cancels_purged_bids_and_preserves_awarded(isolated_ui_db, auction_cog):
    """
    B10-F08:
    - on_raw_bulk_message_delete cancels all pending units for purged messages in the auction channel,
      preserves already-Awarded units, recreates sticky if sticky message was purged, and ignores other channels.
    """
    database.set_setting("guild_auction_sticky_msg_id", "95000")
    database.save_auction_request_units([
        {
            "request_id": "91001-1-1",
            "message_id": 91001,
            "user_id": 601,
            "ign": "PurgeVictimA",
            "category": "Card",
            "item": "Deviling Card",
            "canonical_item": "Deviling Card",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "",
            "created_at": "2026-10-17 10:00:00",
            "sheet_synced": 1,
        },
        {
            "request_id": "91002-1-1",
            "message_id": 91002,
            "user_id": 602,
            "ign": "PurgeVictimB",
            "category": "Gear",
            "item": "Lvl 90 Royal Bow",
            "canonical_item": "Lvl 90 Royal Bow",
            "unit_label": "1/2",
            "qty_total": 2,
            "status": "Awarded",
            "message_link": "",
            "created_at": "2026-10-17 10:01:00",
            "sheet_synced": 1,
        },
        {
            "request_id": "91002-1-2",
            "message_id": 91002,
            "user_id": 602,
            "ign": "PurgeVictimB",
            "category": "Gear",
            "item": "Lvl 90 Royal Bow",
            "canonical_item": "Lvl 90 Royal Bow",
            "unit_label": "2/2",
            "qty_total": 2,
            "status": "Pending",
            "message_link": "",
            "created_at": "2026-10-17 10:01:00",
            "sheet_synced": 1,
        },
    ])

    target_ch_id = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
    mock_channel = MagicMock()
    auction_cog.bot.get_channel.return_value = mock_channel

    # 1. Unrelated channel bulk delete is ignored
    other_payload = MagicMock(spec=discord.RawBulkMessageDeleteEvent)
    other_payload.channel_id = 111111111
    other_payload.message_ids = {91001, 91002, 95000}
    asyncio.run(auction_cog.on_raw_bulk_message_delete(other_payload))
    assert database.get_auction_request_by_id("91001-1-1")["status"] == "Pending"

    # 2. Auction channel bulk delete cancels Pending units, preserves Awarded, and triggers sticky recreation
    payload = MagicMock(spec=discord.RawBulkMessageDeleteEvent)
    payload.channel_id = target_ch_id
    payload.message_ids = {91001, 91002, 95000}

    with patch("cogs.guild_auction.cancel_auction_requests_in_supabase") as mock_sb_cancel:
        with patch.object(auction_cog, "trigger_sticky") as mock_sticky:
            asyncio.run(auction_cog.on_raw_bulk_message_delete(payload))
            mock_sticky.assert_called_once_with(mock_channel, delay=2.0)
            assert mock_sb_cancel.call_count == 2

    assert database.get_setting("guild_auction_sticky_msg_id", "") == ""
    assert "Cancelled" in database.get_auction_request_by_id("91001-1-1")["status"]
    assert database.get_auction_request_by_id("91002-1-1")["status"] == "Awarded"
    assert "Cancelled" in database.get_auction_request_by_id("91002-1-2")["status"]


def test_b10_f10_post_send_award_announcement_dedup_and_failure_retry(isolated_ui_db, auction_cog):
    """
    B10-F10:
    - Failed announce_channel.send does NOT mark the award as announced, allowing fallback _notify_awarded_unit
      or retry to deliver the announcement.
    - Once announce_channel.send succeeds, mark_award_announced is recorded and duplicate _notify_awarded_unit
      calls are suppressed.
    """
    import cogs.guild_auction as ga_mod

    async def _test():
        req_id = "88001-1-1"
        view = ga_mod.LiveAuctionControlView(event_name="Guild League (GL)", cog=auction_cog)

        failing_channel = MagicMock()
        failing_channel.send = AsyncMock(side_effect=RuntimeError("Discord 503 Unavailable"))
        auction_cog.bot.get_channel.return_value = failing_channel

        # 1. Live announcement send fails -> req_id must NOT be marked announced
        await view._dispatch_award_announcement(
            item_name="Ghostring Card",
            category="Card",
            unit_label="1/1",
            winner_uid=777,
            winner_ign="LuckyWinner",
            officer_uid=999,
            fallback_channel=failing_channel,
            req_id=req_id,
        )
        assert auction_cog.is_award_announced(req_id) is False

        # 2. Fallback _notify_awarded_unit now succeeds and marks req_id as announced
        working_channel = MagicMock()
        working_channel.send = AsyncMock()
        auction_cog.bot.get_channel.return_value = working_channel

        unit = {
            "request_id": req_id,
            "user_id": 777,
            "ign": "LuckyWinner",
            "canonical_item": "Ghostring Card",
            "category": "Card",
            "status": "Awarded",
        }
        with patch("cogs.guild_auction.update_auction_request_status_in_supabase"):
            await auction_cog._notify_awarded_unit(unit)
            assert working_channel.send.call_count == 1
            assert auction_cog.is_award_announced(req_id) is True

            # 3. Duplicate _notify_awarded_unit call is suppressed
            await auction_cog._notify_awarded_unit(unit)
            assert working_channel.send.call_count == 1

    asyncio.run(_test())


def test_b10_f11_and_f12_live_control_view_pagination_long_item_names_and_embed_caps(isolated_ui_db, auction_cog):
    """
    B10-F11 & B10-F12:
    - LiveAuctionControlView paginates >25 active drops across pages (<=25 options per Select)
      and allows navigating to page 2 to select and award item #30.
    - Item names >100 characters use a deterministic <=100-char option value and resolve back
      to the full canonical item name for queue lookup and awarding.
    - Stale/invalid selections and unauthorized users are handled safely.
    - Embed descriptions for large session histories and /my_bids never exceed 4096 characters.
    """
    import cogs.guild_auction as ga_mod

    long_item_name = (
        "Lvl 105 Supreme Awakened Celestial Archangel Sovereign Halberd of Eternal Starlight and Destruction +15"
    )
    assert len(long_item_name) > 100

    # Seed 30 distinct items in SQLite (29 standard items + 1 >100-char item at the end)
    units_to_seed = []
    for idx in range(29):
        item_label = f"Card Drop #{idx:02d}"
        units_to_seed.append({
            "request_id": f"600{idx:02d}-1-1",
            "message_id": 60000 + idx,
            "user_id": 800 + idx,
            "ign": f"Bidder{idx:02d}",
            "category": "Card",
            "item": item_label,
            "canonical_item": item_label,
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": f"https://discord.com/channels/1/2/{60000 + idx}",
            "created_at": f"2026-10-18 10:{idx:02d}:00",
            "updated_at": f"2026-10-18 10:{idx:02d}:00",
            "sheet_synced": 1,
        })
    units_to_seed.append({
        "request_id": "69999-1-1",
        "message_id": 69999,
        "user_id": 899,
        "ign": "LongItemWinner",
        "category": "Gear",
        "item": long_item_name,
        "canonical_item": long_item_name,
        "unit_label": "1/1",
        "qty_total": 1,
        "status": "Pending",
        "message_link": "https://discord.com/channels/1/2/69999",
        "created_at": "2026-10-18 11:00:00",
        "updated_at": "2026-10-18 11:00:00",
        "sheet_synced": 1,
    })
    database.save_auction_request_units(units_to_seed)

    async def _test():
        view = ga_mod.LiveAuctionControlView(event_name="Guild League (GL)", cog=auction_cog, selected_category="All")

        # Page 1 has 25 options (Discord max)
        dropdowns = [c for c in view.children if isinstance(c, discord.ui.Select)]
        assert len(dropdowns) == 1
        assert len(dropdowns[0].options) == 25

        # Navigate to Page 2 (index 1) where the remaining 5 items (including long_item_name) live
        interaction = MagicMock()
        interaction.user.id = 9001
        interaction.channel = MagicMock()
        interaction.channel.send = AsyncMock()
        interaction.response = MagicMock()
        interaction.response.edit_message = AsyncMock()
        interaction.response.send_message = AsyncMock()
        interaction.followup = MagicMock()
        interaction.followup.send = AsyncMock()

        await view.page_callback(interaction, 1)
        assert view.item_page == 1
        dropdown_p2 = [c for c in view.children if isinstance(c, discord.ui.Select)][0]
        assert len(dropdown_p2.options) == 5

        # Find the option for long_item_name: its value must be <= 100 chars
        long_opt = [opt for opt in dropdown_p2.options if opt.label == long_item_name[:100]][0]
        assert len(long_opt.value) <= 100
        assert long_opt.value.startswith("itemhash::")

        # Selecting long_opt resolves view.selected_item to the FULL >100-char canonical name
        with patch.object(discord.ui.Select, "values", new=[long_opt.value]):
            await view.select_callback(interaction, dropdown_p2)
        assert view.selected_item == long_item_name

        # Awarding the >100-char item succeeds and marks 69999-1-1 as Awarded!
        with patch("cogs.guild_auction.update_auction_request_status_in_supabase"):
            await view.award_callback(interaction)
            await asyncio.sleep(0)

        awarded_row = database.get_auction_request_by_id("69999-1-1")
        assert awarded_row["status"] == "Awarded"

        # Re-selecting the now-awarded (stale) item refreshes the view gracefully
        with patch.object(discord.ui.Select, "values", new=[long_opt.value]):
            await view.select_callback(interaction, dropdown_p2)
        assert view.selected_item != long_item_name

        # Selecting an invalid unmapped key returns an ephemeral error
        with patch.object(discord.ui.Select, "values", new=["itemhash::999::deadbeef"]):
            await view.select_callback(interaction, dropdown_p2)
        interaction.response.send_message.assert_called_with("❌ Invalid or unrecognized item selection.", ephemeral=True)

        # Authorization check rejects non-officers
        unauth_interaction = MagicMock()
        unauth_interaction.user = MagicMock()
        unauth_interaction.user.roles = []
        unauth_interaction.response = MagicMock()
        unauth_interaction.response.send_message = AsyncMock()
        with patch("cogs.guild_auction.is_officer", return_value=False):
            allowed = await view.interaction_check(unauth_interaction)
        assert allowed is False
        unauth_interaction.response.send_message.assert_called_once()

        # Large session history (80 entries) stays strictly <= 4000 characters
        for idx in range(80):
            view.session_awarded_history.append({
                "item": f"Very Long Legendary Equipment Name For Session History Stress Test #{idx:02d}",
                "winner_ign": f"WinnerPilot{idx:02d}",
                "winner_uid": 10000 + idx,
                "unit_label": "1/2",
                "timestamp": "09:30 PM",
                "event": "Guild League (GL)",
            })
        embed = view.build_live_session_embed()
        assert len(embed.description) <= 4000
        assert "earlier award(s) omitted" in embed.description

    asyncio.run(_test())


def test_b10_f11_and_f12_my_bids_embed_cap_and_cancel_select_long_item(isolated_ui_db, auction_cog):
    """
    Verifies build_my_bids_embed caps description <= 4000 chars and AuctionCancelSelect
    handles >100-char item names, >25 bids pagination, and user ownership checks.
    """
    import cogs.guild_auction as ga_mod

    long_item = (
        "Lvl 105 Supreme Awakened Imperial Dragonscale Greatsword of Cataclysmic Obliteration and Eternal Glory +15"
    )
    assert len(long_item) > 100

    many_bids = []
    for idx in range(28):
        item_name = long_item if idx == 0 else f"High Tier Relic of the Ancient Guardians #{idx:02d} With Extra Long Label"
        many_bids.append({
            "request_id": f"500{idx:02d}-1-1",
            "message_id": 50000 + idx,
            "user_id": 4242,
            "ign": "MyBidsTester",
            "category": "Relic",
            "item": item_name,
            "canonical_item": item_name,
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": f"https://discord.com/channels/123456789012345678/987654321098765432/{50000 + idx}",
            "created_at": f"2026-10-18 12:{idx:02d}:00",
            "updated_at": f"2026-10-18 12:{idx:02d}:00",
            "sheet_synced": 1,
        })
    database.save_auction_request_units(many_bids)

    async def _test():
        embed, bids = ga_mod.build_my_bids_embed(4242, "MyBidsTester")
        assert len(bids) == 28
        assert len(embed.description) <= 4000

        panel_view = ga_mod.AuctionEphemeralPanelView(user_id=4242, cog=auction_cog, active_tab="My Bids")
        panel_view.attach_my_bids_controls(bids)
        cancel_select = [c for c in panel_view.children if isinstance(c, ga_mod.AuctionCancelSelect)][0]
        assert len(cancel_select.options) == 25
        assert all(len(opt.value) <= 100 for opt in cancel_select.options)

        # Unauthorized user cannot use another member's cancel dropdown
        wrong_user_interaction = MagicMock()
        wrong_user_interaction.user.id = 9999
        wrong_user_interaction.response.send_message = AsyncMock()
        with patch.object(discord.ui.Select, "values", new=[cancel_select.options[0].value]):
            await cancel_select.callback(wrong_user_interaction)
        wrong_user_interaction.response.send_message.assert_called_once()
        assert database.get_auction_request_by_id("50000-1-1")["status"] == "Pending"

        # Authorized owner cancels the >100-char item bid via hashed option value
        owner_interaction = MagicMock()
        owner_interaction.user.id = 4242
        owner_interaction.user.display_name = "MyBidsTester"
        owner_interaction.response.edit_message = AsyncMock()
        with patch("cogs.guild_auction.cancel_single_auction_item_in_supabase"):
            with patch.object(discord.ui.Select, "values", new=[cancel_select.options[0].value]):
                await cancel_select.callback(owner_interaction)

        assert "Cancelled" in database.get_auction_request_by_id("50000-1-1")["status"]
        owner_interaction.response.edit_message.assert_called_once()

    asyncio.run(_test())


def test_my_bids_and_cancel_fallback_when_sqlite_user_id_is_zero(isolated_ui_db, auction_cog):
    """
    Regression test: When SQLite auction_requests has user_id=0 (e.g. after rehydration or web bid),
    build_my_bids_embed and AuctionCancelSelect.callback resolve and pass the member's IGN so
    their active bids are still visible and cancellable.
    """
    import cogs.guild_auction as ga_mod

    database.save_auction_request_units([{
        "request_id": "1558355543364468737-1-1",
        "message_id": 1558355543364468737,
        "user_id": 0,
        "ign": "上帝Joshii",
        "category": "Gear",
        "item": "Lvl 90 Royal Orleans Necklace",
        "canonical_item": "Lvl 90 Royal Orleans Necklace",
        "unit_label": "1/1",
        "qty_total": 1,
        "status": "Pending",
        "message_link": "https://discord.com/channels/1/2/1558355543364468737",
        "created_at": "2026-10-24 14:53:25",
        "updated_at": "2026-11-10 07:30:59",
        "sheet_synced": 1,
    }])

    async def _test():
        embed, bids = ga_mod.build_my_bids_embed(410062059779129365, "- Joshii", ign="上帝Joshii")
        assert len(bids) == 1
        assert bids[0]["display_item"] == "Lvl 90 Royal Orleans Necklace"
        assert "Lvl 90 Royal Orleans Necklace" in embed.description

        panel_view = ga_mod.AuctionEphemeralPanelView(
            user_id=410062059779129365,
            cog=auction_cog,
            active_tab="My Bids",
        )
        panel_view.attach_my_bids_controls(bids)
        cancel_select = [c for c in panel_view.children if isinstance(c, ga_mod.AuctionCancelSelect)][0]

        owner_interaction = MagicMock()
        owner_interaction.user.id = 410062059779129365
        owner_interaction.user.display_name = "- Joshii"
        owner_interaction.response.edit_message = AsyncMock()

        with patch("cogs.guild_auction.resolve_interaction_ign", return_value="上帝Joshii"), \
             patch("cogs.guild_auction.cancel_single_auction_item_in_supabase"), \
             patch.object(discord.ui.Select, "values", new=[cancel_select.options[0].value]):
            await cancel_select.callback(owner_interaction)

        assert database.get_auction_request_by_id("1558355543364468737-1-1")["status"] == "Cancelled"
        owner_interaction.response.edit_message.assert_called_once()

    asyncio.run(_test())

