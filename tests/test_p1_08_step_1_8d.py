"""
Unit tests for TASK-P1-08 Step 1.8D — Raid-Helper Parsing, Embed Pagination & Message Cleanup.
Covers findings:
- B07-F16: Complete Raid-Helper setup flow & Auto-Map Everything sequence
- B07-F17: parse_raid_helper_embed 'Not Attending' before 'Attending', mention resolution, underscore preservation
- B07-F18: Embed limits (1024 field, 4000 description, 25 fields for lineup) & persistence decoupling
- B07-F19: cleanup_past_loa_messages retains tracking records on Discord API failures
"""

import asyncio
import re
import pytest
import discord
from unittest.mock import AsyncMock, MagicMock, patch

import cogs.attendance as attendance_cog
from cogs.attendance import (
    parse_raid_helper_embed,
    format_embed_member_list,
    InteractiveAttendanceView,
    MemberHistoryLookupModal,
    build_lineup_embed,
    AttendanceSetupView,
    AutoMapRoleSelectView,
    AutoMapCategorySelectView,
)
import database
import db.attendance as attendance_db


@pytest.fixture
def anyio_backend():
    return "asyncio"


# ---------------------------------------------------------------------------
# B07-F17: parse_raid_helper_embed tests
# ---------------------------------------------------------------------------

def test_b07_f17_not_attending_classified_as_declined():
    """B07-F17: 'Not Attending' / 'Absent' section must be classified as declined, NOT accepted."""
    embed = discord.Embed(
        title="⚔️ Guild League Raid-Helper",
        description="Host: LeaderTito\nEvent Date: August 15 2026 20:00"
    )
    embed.add_field(name="Attending (3)", value="1. PlayerOne\n2. PlayerTwo\n3. PlayerThree", inline=False)
    embed.add_field(name="Not Attending (2)", value="1. AbsentGuy\n2. SlackerGuy", inline=False)
    embed.add_field(name="Tentative (1)", value="1. MaybeGuy", inline=False)

    parsed = parse_raid_helper_embed(embed)
    assert "PlayerOne" in parsed["accepted"]
    assert "PlayerTwo" in parsed["accepted"]
    assert "PlayerThree" in parsed["accepted"]
    assert "AbsentGuy" in parsed["declined"]
    assert "SlackerGuy" in parsed["declined"]
    assert "AbsentGuy" not in parsed["accepted"]
    assert "SlackerGuy" not in parsed["accepted"]
    assert "MaybeGuy" in parsed["maybe"]


def test_b07_f17_internal_underscores_preserved_in_igns():
    """B07-F17: Internal underscores in IGNs (e.g. Shadow_Hunter) must be preserved while markdown formatting is stripped."""
    embed = discord.Embed(title="Raid", description="Host: Tito")
    # Test internal underscore, bold with internal underscore, and leading/trailing underscores
    embed.add_field(
        name="Accepted (4)",
        value="1. **Shadow_Hunter**\n2. *Iron_Man*\n3. __Elite_Sniper__\n4. `_Solo_Leveler_`",
        inline=False
    )
    embed.add_field(
        name="Declined (1)",
        value="1. **Dark_Knight_99**",
        inline=False
    )

    parsed = parse_raid_helper_embed(embed)
    assert "Shadow_Hunter" in parsed["accepted"]
    assert "Iron_Man" in parsed["accepted"]
    assert "Elite_Sniper" in parsed["accepted"]
    assert "Solo_Leveler" in parsed["accepted"]
    assert "Dark_Knight_99" in parsed["declined"]


def test_b07_f17_mention_resolution_with_guild_and_db_fallback():
    """B07-F17: Mentions (<@123>) must resolve to display names via guild or fallback to registered IGN."""
    mock_guild = MagicMock(spec=discord.Guild)
    mock_member = MagicMock(spec=discord.Member)
    mock_member.display_name = "GuildNickname"
    mock_guild.get_member.side_effect = lambda uid: mock_member if uid == 111111 else None

    embed = discord.Embed(title="Raid", description="Host: Tito")
    embed.add_field(name="Accepted (2)", value="1. <@111111>\n2. <@222222>", inline=False)

    # User 222222 is in database ign_map
    with patch("database.get_member_ign_map", return_value={"222222": {"ign": "DbMappedIGN"}}):
        parsed = parse_raid_helper_embed(embed, guild=mock_guild)

    assert "GuildNickname" in parsed["accepted"]
    assert "DbMappedIGN" in parsed["accepted"]


# ---------------------------------------------------------------------------
# B07-F18: Embed limits and persistence decoupling
# ---------------------------------------------------------------------------

def test_b07_f18_format_embed_member_list_bounds():
    """B07-F18: Member list formatting must remain <= 1024 chars even with 120 members."""
    many_members = {f"Member_With_Long_IGN_{i:03d}" for i in range(120)}
    formatted = format_embed_member_list(many_members, max_len=1000)
    assert len(formatted) <= 1024
    assert "...and" in formatted
    assert "more" in formatted


@pytest.mark.anyio
async def test_b07_f18_interactive_view_get_embed_bounds():
    """B07-F18: InteractiveAttendanceView.get_embed fields must not exceed 1024 chars."""
    view = InteractiveAttendanceView(
        event_title="Massive WOE Event",
        host_mention="@Commander",
        sheet_tab="Elite",
    )
    for i in range(100):
        view.yes_members.add(f"AttendingSoldier_{i:03d}")
    for i in range(50):
        view.maybe_members.add(f"MaybeSoldier_{i:03d}")
    for i in range(50):
        view.no_members.add(f"AbsentSoldier_{i:03d}")

    embed = view.get_embed()
    for field in embed.fields:
        assert len(field.value) <= 1024, f"Field '{field.name}' value exceeded 1024 chars: {len(field.value)}"


@pytest.mark.anyio
async def test_b07_f18_signup_persistence_decoupled_from_edit_error():
    """B07-F18: Signup persistence must proceed even if interaction.response.edit_message fails."""
    view = InteractiveAttendanceView(
        event_title="Test Event",
        host_mention="@Host",
        sheet_tab="Elite",
        event_key="evt_test_persistence",
        event_date_utc7="2099-01-01",
    )
    mock_inter = AsyncMock(spec=discord.Interaction)
    mock_inter.response = AsyncMock()
    mock_inter.response.is_done = MagicMock(return_value=False)
    mock_inter.user.id = 99999
    # Simulate Discord API error on edit_message
    mock_inter.response.edit_message.side_effect = discord.HTTPException(
        MagicMock(status=400, reason="Bad Request"), "Simulated 400"
    )

    with patch.object(attendance_cog, "resolve_verified_member_ign", return_value="TestWarrior"), \
         patch.object(view, "_sync_member_to_sheet", new_callable=AsyncMock) as mock_sync:
        await view._handle_signup_interaction(mock_inter, True)
        assert len(view._pending_sync_tasks) == 1
        # Await pending task
        await asyncio.gather(*view._pending_sync_tasks)
        mock_sync.assert_awaited_once()


@pytest.mark.anyio
async def test_b07_f18_member_history_modal_bounds_description():
    """B07-F18: MemberHistoryLookupModal must bound description <= 4000 chars when many logs exist."""
    modal = MemberHistoryLookupModal()
    modal.member_input._value = "VeteranPlayer"

    # Simulate 120 event logs from sheets service
    fake_logs = [{"event": f"Event_War_Session_{i:03d}", "attended": (i % 2 == 0)} for i in range(120)]
    fake_res = {
        "success": True,
        "member_name": "VeteranPlayer",
        "tab_name": "Elite",
        "rate_pct": 85.0,
        "attended_count": 60,
        "total_events": 120,
        "absent_count": 60,
        "column_logs": fake_logs,
    }

    mock_inter = AsyncMock(spec=discord.Interaction)
    mock_inter.response = AsyncMock()
    mock_inter.followup = AsyncMock()
    with patch.object(attendance_cog.sheets_service, "get_member_multi_column_history", return_value=fake_res), \
         patch("database.get_member_ign_map", return_value={}):
        await modal.on_submit(mock_inter)

    mock_inter.followup.send.assert_awaited_once()
    sent_embed = mock_inter.followup.send.call_args[1]["embed"]
    assert len(sent_embed.description) <= 4000
    assert "...and" in sent_embed.description
    assert "truncated for length" in sent_embed.description


@pytest.mark.anyio
async def test_b07_f18_build_lineup_embed_caps_at_25_fields():
    """B07-F18: build_lineup_embed must cap party cards to <= 25 fields maximum."""
    fake_parties = [
        {
            "group": f"Squad_{i:02d}",
            "members": [{"ign": f"Player_{i}_{j}", "is_leader": (j == 0), "class_icon": "⚔️"} for j in range(5)]
        }
        for i in range(32)
    ]
    with patch("services.sheets.get_structured_party_layout_async", new_callable=AsyncMock, return_value={"success": True, "parties": fake_parties}):
        embed = await build_lineup_embed("Elite")

    assert len(embed.fields) <= 25
    assert "Remaining Parties" in embed.fields[-1].name or len(embed.fields) == 25


# ---------------------------------------------------------------------------
# B07-F19: cleanup_past_loa_messages failure handling
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_b07_f19_cleanup_retains_records_on_forbidden_or_http_error():
    """B07-F19: Expired LOA records must be retained in DB if Discord delete fails with Forbidden or HTTPException."""
    bot = MagicMock()
    cog = attendance_cog.AttendanceCog(bot)

    expired_items = [
        {"message_id": "1001", "channel_id": "9001"},
        {"message_id": "1002", "channel_id": "9001"},
        {"message_id": "1003", "channel_id": "9001"},
    ]

    mock_channel = AsyncMock()
    bot.get_channel.return_value = mock_channel

    mock_msg_success = AsyncMock()
    mock_msg_forbidden = AsyncMock()
    mock_msg_forbidden.delete.side_effect = discord.Forbidden(MagicMock(status=403), "Missing Permissions")

    async def fetch_message_side_effect(mid):
        if mid == 1001:
            return mock_msg_success
        elif mid == 1002:
            return mock_msg_forbidden
        elif mid == 1003:
            raise discord.NotFound(MagicMock(status=404), "Message Not Found")

    mock_channel.fetch_message.side_effect = fetch_message_side_effect

    deleted_db_ids = []
    with patch("database.get_expired_loa_bot_messages", return_value=expired_items), \
         patch("database.delete_loa_bot_message", side_effect=lambda mid: deleted_db_ids.append(str(mid))):
        await cog.cleanup_past_loa_messages()

    # 1001 (success) and 1003 (NotFound) must be pruned from DB
    assert "1001" in deleted_db_ids
    assert "1003" in deleted_db_ids
    # 1002 (Forbidden) must be RETAINED in DB for future retry
    assert "1002" not in deleted_db_ids


# ---------------------------------------------------------------------------
# B07-F16: Raid-Helper Setup & Auto-Map Everything sequence
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_b07_f16_launch_panel_raid_helper_scan():
    """B07-F16: AttendanceSetupView.launch_panel must scan channel history for Raid-Helper post."""
    view = AttendanceSetupView(channel_id=123456)
    view.selected_event = "RAID_HELPER"

    mock_chan = MagicMock()
    mock_chan.name = "general"
    mock_chan.mention = "#general"
    mock_rh_msg = MagicMock()
    mock_rh_msg.author.name = "Raid-Helper"
    mock_rh_embed = discord.Embed(
        title="⚔️ Raid-Helper Guild League",
        description="Host: LeaderTito\nEvent Date: August 20 2026"
    )
    mock_rh_embed.add_field(name="Attending (2)", value="1. SoldierA\n2. SoldierB", inline=False)
    mock_rh_msg.embeds = [mock_rh_embed]

    async def fake_history(limit=50):
        yield mock_rh_msg

    mock_chan.history = fake_history

    mock_inter = AsyncMock(spec=discord.Interaction)
    mock_inter.response = AsyncMock()
    mock_inter.guild.get_channel.return_value = mock_chan
    mock_inter.channel = mock_chan

    await view.launch_panel.callback(mock_inter)

    mock_inter.response.edit_message.assert_awaited_once_with(
        content="⏳ **Scanning channel for latest Raid-Helper embed...**", embed=None, view=None
    )
    mock_inter.edit_original_response.assert_awaited_once()
    called_embed = mock_inter.edit_original_response.call_args[1]["embed"]
    assert "RAID-HELPER POST FOUND" in called_embed.title
    assert "SoldierA" in called_embed.fields[0].value


@pytest.mark.anyio
async def test_b07_f16_automap_everything_wires_both_workflows():
    """B07-F16: AutoMapCategorySelectView.automap_everything sets sync_classes=True on AutoMapRoleSelectView."""
    cog = MagicMock()
    category_view = AutoMapCategorySelectView(cog)

    mock_inter = AsyncMock(spec=discord.Interaction)
    mock_inter.response = AsyncMock()
    await category_view.automap_everything.callback(mock_inter)

    mock_inter.response.edit_message.assert_awaited_once()
    opened_view = mock_inter.response.edit_message.call_args[1]["view"]
    assert isinstance(opened_view, AutoMapRoleSelectView)
    assert opened_view.sync_classes is True
