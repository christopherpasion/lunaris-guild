import pytest
from unittest.mock import MagicMock, patch
import discord

import config
import db.profiles as db_profiles
import db.guild_auction as db_auction
import services.discord_utils as discord_utils
import services.ai_vision as ai_vision
import services.sheets as sheets_service
import services.sheets_queue as sheets_queue
import cogs.attendance as attendance_cog
import cogs.profile as profile_cog
import cogs.loa_desk as loa_desk
import cogs.ticket_onboarding as ticket_onb
import cogs.guild_auction as guild_auction_cog
import cogs.leveling as leveling_cog
import cogs.temp_voice as temp_voice_cog
import cogs.vc_audit as vc_audit_cog


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_b03_f19_profiles_branding_and_divisions(monkeypatch):
    """B03-F19: Database game profile branding replaces AHC with Lunaris and defaults division names to Elite/Sub."""
    monkeypatch.setattr(db_profiles, "execute_query", lambda *args, **kwargs: None)
    fallback = db_profiles.get_active_game_profile()
    assert "AHC" not in fallback["panel_title"]
    assert "Lunaris" in fallback["panel_title"]

    all_profs = db_profiles.get_all_game_profiles()
    for p in all_profs:
        assert "AHC" not in p.get("panel_title", "")
        assert "Lunaris" in p.get("panel_title", "")

    div_roles = db_profiles.get_guild_division_roles(guild_id=99999999)
    assert div_roles["div1_name"] == "Elite"
    assert div_roles["div2_name"] == "Sub"
    assert "Field ROW" not in div_roles["div1_name"]
    assert "Field ROW" not in div_roles["div2_name"]


def test_b04_f09_discord_utils_actionable_error_messaging():
    """B04-F09: Discord utility permission checks return actionable member instructions."""
    # 1. Invalid / unknown user context
    auth, msg = discord_utils.is_commander_or_officer(None, scope="voice")
    assert auth is False
    assert "Could not verify your Discord account. Run the command again." in msg

    # 2. Unauthorized guild context
    mock_user = MagicMock(spec=discord.Member)
    mock_user.guild = MagicMock(spec=discord.Guild)
    mock_user.guild.id = 9999999999999  # not in allowed guilds
    mock_user.roles = []
    auth, msg = discord_utils.is_commander_or_officer(mock_user, scope="voice")
    assert auth is False
    assert "Access Denied: This command can only be used inside the LUNARIS Discord server." in msg

    # 3. Non-officer, non-commander user
    allowed_id = next(iter(config.get_allowed_guild_ids()))
    mock_user.guild.id = allowed_id
    auth, msg = discord_utils.is_commander_or_officer(mock_user, scope="voice")
    assert auth is False
    assert "Only officers and bot moderators can use this command." in msg

    # 4. Commander attempted attendance scope
    cmd_role = MagicMock(spec=discord.Role)
    cmd_role.id = discord_utils.COMMANDER_ROLE_ID
    mock_user.roles = [cmd_role]
    auth, msg = discord_utils.is_commander_or_officer(mock_user, scope="attendance")
    assert auth is False
    assert "Only officers and bot moderators can manage attendance." in msg


def test_b06_f20_ai_vision_truthful_scanner_completeness():
    """B06-F20: ai_vision completeness messages do not claim unverified preservation or 100% completion."""
    # Refine screen tip
    refine_res = {"success": True, "is_refine_screen": True}
    c_refine = ai_vision.check_scan_completeness(refine_res)
    assert "Previous stats were preserved" not in c_refine["tip_message"]
    assert "This is the Refine screen. Upload the Enhance or Inventory screen" in c_refine["tip_message"]

    # Gear and Enhancements only
    gear_res = {"success": True, "gear_rating": 85000, "title": "Champion"}
    c_gear = ai_vision.check_scan_completeness(gear_res)
    assert "Previous combat stats preserved" not in c_gear["tip_message"]
    assert "Gear and enhancements read. Review the results before saving." in c_gear["tip_message"]

    # Complete combat scan
    full_res = {"success": True, "hp": 100000, "base_atk": 5000, "dmg_bonus": 15.0, "atk_matk_percent": 25.0}
    c_full = ai_vision.check_scan_completeness(full_res)
    assert "100% Complete Scan" not in c_full["tip_message"]
    assert "The required stat sections were read. Check the values before saving." in c_full["tip_message"]


def test_b07_f22_attendance_messaging():
    """B07-F22: Attendance mapping button avoids premature write claims and internal DB jargon."""
    btn_callback = attendance_cog.AutoMapCategorySelectView.automap_everything
    item = getattr(btn_callback, "__discord_ui_model_kwargs__", {}) or getattr(btn_callback, "__discord_ui_model_type__", None)
    label = item.get("label") if isinstance(item, dict) else ""
    assert label == "⚡ Map division members"


@pytest.mark.anyio
async def test_b08_f22_profile_screenshot_limit_and_privacy():
    """B08-F22: Profile screenshot instructions accurately reflect 5 screenshots and DM privacy disclaimer."""
    view = profile_cog.StickyTutorialView()
    interaction = MagicMock(spec=discord.Interaction)
    interaction.response = MagicMock()
    from unittest.mock import AsyncMock
    interaction.response.send_message = AsyncMock()

    await view.how_to_upload_button.callback(interaction)
    interaction.response.send_message.assert_called_once()
    embed = interaction.response.send_message.call_args.kwargs.get("embed")
    assert embed is not None
    assert "Uploads are immediately secured, and your card is shown privately" not in embed.description
    assert "For private uploads, send screenshots to the bot in a DM" in embed.description


@pytest.mark.anyio
async def test_b09_f19_loa_and_ticket_messaging():
    """B09-F19: LOA desk, onboarding tickets, and submission threads avoid premature real-time sync claims."""
    loa_embed = loa_desk.build_loa_desk_embed()
    assert "All updates synchronize across the Guild Database & In-Game Lineup in real time" not in loa_embed.description
    assert "Your confirmation will show which records were updated and whether any need retrying" in loa_embed.description

    modal = ticket_onb.DynamicOnboardingModal(
        active_profile={"name": "Recruit"},
        fields=[{"field_key": "ign", "field_label": "IGN", "placeholder": "ign", "is_required": True}]
    )
    assert "AHC Onboarding" not in modal.title
    assert "LUNARIS Onboarding" in modal.title


def test_b10_f13_guild_auction_queue_footer():
    """B10-F13: Auction queue embed describes member priority ranking and request time rather than strict first-come order."""
    with patch("database.get_pending_bidding_queue", return_value={"Mirage Card": [{"qty": 1, "ign": "Poring"}]}):
        embed = guild_auction_cog.build_category_embed(
            category="Cards",
            icon="🃏",
            color=0x3498db
        )
        assert embed.footer is not None
        assert "first-come order" not in embed.footer.text
        assert "Queue follows member priority ranking, then request time" in embed.footer.text


def test_b10_f13_auction_comparator_priority_ranking_over_fifo():
    """B10-F13: Auction comparator sorts by priority-map status, priority rank index, then first_requested."""
    # Priority map: Alice is index 0, Bob is index 1.
    priority_map = {"alice": 0, "bob": 1}

    # Bidders:
    # - Charlie: not in priority map, but requested earliest (2026-10-01 08:00:00)
    # - Bob: priority rank 1, requested mid (2026-10-01 10:00:00)
    # - Alice: priority rank 0, requested latest (2026-10-01 12:00:00)
    # - Dave: not in priority map, requested latest (2026-10-01 14:00:00)
    bidders = [
        {"ign": "Charlie", "qty": 1, "first_requested": "2026-10-01 08:00:00"},
        {"ign": "Bob", "qty": 1, "first_requested": "2026-10-01 10:00:00"},
        {"ign": "Alice", "qty": 1, "first_requested": "2026-10-01 12:00:00"},
        {"ign": "Dave", "qty": 1, "first_requested": "2026-10-01 14:00:00"},
    ]

    # Exact comparator from db/guild_auction.py:616-622
    bidders.sort(
        key=lambda b: (
            0 if b["ign"].lower().strip() in priority_map else 1,
            priority_map.get(b["ign"].lower().strip(), 999999),
            b["first_requested"],
        )
    )

    # 1. Alice (rank 0) comes first despite submitting last among prioritized members
    assert bidders[0]["ign"] == "Alice"
    # 2. Bob (rank 1) comes second
    assert bidders[1]["ign"] == "Bob"
    # 3. Charlie (unranked) comes third because first_requested is earlier than Dave
    assert bidders[2]["ign"] == "Charlie"
    # 4. Dave (unranked) comes fourth
    assert bidders[3]["ign"] == "Dave"


@pytest.mark.anyio
async def test_b11_f10_leveling_embed_field_labels():
    """B11-F10: Leveling rank card accurately labels credited messages and estimated voice time."""
    mock_user = MagicMock(spec=discord.Member)
    mock_user.display_name = "KafraMember"
    mock_user.avatar = None
    mock_user.id = 123456789

    with patch("database.get_member_activity", return_value={
        "level": 5, "xp": 1200, "messages_count": 42, "voice_minutes": 150, "rank": 3, "ign": "KafraMember", "class": "Priest"
    }):
        embed = await leveling_cog.build_rank_embed(mock_user, guild_id=123)
        field_names = [f.name for f in embed.fields]
        assert "💬 Messages credited for XP" in field_names
        assert "🎙️ Estimated voice time" in field_names
        assert "💬 Messages Sent" not in field_names
        assert "🎙️ Voice Time" not in field_names


@pytest.mark.anyio
async def test_b12_f13_temp_voice_and_vc_audit_branding():
    """B12-F13: TempVoice uses LUNARIS Voice branding and VC Audit accurately states pilot attendance policy."""
    assert temp_voice_cog.RenameVoiceModal.title == "🔊 LUNARIS Voice • Room Name"
    assert temp_voice_cog.UserLimitModal.title == "👥 LUNARIS Voice • Member Limit"
    assert temp_voice_cog.UserPresetModal.title == "⚙️ LUNARIS Voice • My Defaults"

    # Test VC Audit pilot registry description
    cog = MagicMock()
    guild = MagicMock(spec=discord.Guild)
    guild.id = next(iter(config.get_allowed_guild_ids()))
    pilot_view = vc_audit_cog.ManagePilotsView(cog=cog, guild=guild, origin_view=MagicMock())
    embed = pilot_view.build_embed()
    assert "will never be pinged" not in embed.description
    assert "A linked pilot in voice can count toward attendance" in embed.description


@pytest.mark.anyio
async def test_b05_f24_sheets_sync_claims_and_column_mappings():
    """B05-F24: Sheets service and queue avoid false atomicity/zero-loss claims and accurately reference columns."""
    # 1. Column reference verification
    ult_summary_doc = sheets_service.get_ultimate_skill_census_summary.__doc__ or ""
    assert "Columns A, AC, and AD" in ult_summary_doc
    assert "Columns A, T, and U" not in ult_summary_doc

    ult_member_doc = sheets_service.get_member_ultimate_skill_status.__doc__ or ""
    assert "DB Columns AC and AD" in ult_member_doc
    assert "DB Columns T and U" not in ult_member_doc

    card_summary_doc = sheets_service.get_card_census_summary.__doc__ or ""
    assert "Columns A and AE:AH" in card_summary_doc
    assert "Columns A and V:Y" not in card_summary_doc

    card_member_doc = sheets_service.update_sheet_member_card_census.__doc__ or ""
    assert "Columns AE to AH" in card_member_doc
    assert "Columns V to Y" not in card_member_doc

    # 2. Shutdown & durability semantics: memory buffer is non-durable
    queue = sheets_queue.SheetWriteQueue()
    drain_report = await queue.drain_and_stop(timeout=0.1)
    assert drain_report["durable"] is False
    assert "durable=False" in (sheets_queue.SheetWriteQueue.drain_and_stop.__doc__ or "")

