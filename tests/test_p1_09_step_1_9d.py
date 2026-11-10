import pytest
from unittest.mock import AsyncMock, MagicMock, patch
import discord
from cogs.profile import (
    resolve_stat_value,
    resolve_hybrid_modifier,
    build_scanned_profile_data,
    build_profile_embed,
    normalize_enhancement_input,
    StatEditModal,
    GearEditModal,
    ProfileCog,
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def mock_sheets_defaults():
    with patch("services.sheets.get_sheet_mapping_members", return_value={}), \
         patch("services.sheets.get_full_sheet_member_db", return_value={}), \
         patch("services.sheets.get_sheet_roster_divisions", return_value={"success": True, "divisions": {}}), \
         patch("services.sheets.update_sheet_member_stats", return_value=True):
        yield


# =========================================================================
# B08-F13: Hybrid Stat Parsing & Unobserved Modifier Preservation
# =========================================================================

def test_b08_f13_hybrid_unobserved_modifiers_preserved():
    """B08-F13: Hybrid partial scans preserve existing saved typed modifiers."""
    result = {
        "success": True,
        "class": "Creator",
        "hp": 75000,
        "base_atk": 3200,
        "pdmg_bonus": 28.5,
        "patk_percent": 15.0,
        # Magic fields unobserved (None / missing)
    }
    existing = {
        "class": "Creator",
        "hp": 70000,
        "base_matk": 1800,
        "mdmg_bonus": 19.2,
        "matk_percent": 10.5,
    }
    profile = build_scanned_profile_data(result, existing=existing)

    assert profile["base_atk"] == 3200
    assert profile["base_matk"] == 1800
    assert profile["pdmg_bonus"] == 28.5
    assert profile["mdmg_bonus"] == 19.2  # Preserved from existing!
    assert profile["patk_percent"] == 15.0
    assert profile["matk_percent"] == 10.5  # Preserved from existing!


def test_b08_f13_explicit_zero_vs_missing_in_hybrid():
    """Mandatory Correction 1 & 3: Explicit zero in OCR takes precedence over existing value."""
    result = {
        "success": True,
        "class": "Creator",
        "hp": 75000,
        "base_atk": 3200,
        "base_matk": 0,  # Explicit 0
        "pdmg_bonus": 28.5,
        "mdmg_bonus": 0.0,  # Explicit 0.0
    }
    existing = {
        "base_matk": 2200,
        "mdmg_bonus": 25.0,
    }
    profile = build_scanned_profile_data(result, existing=existing)

    assert profile["base_matk"] == 0
    assert profile["mdmg_bonus"] == 0.0


# =========================================================================
# B08-F14: StatEditModal Single-Sided Hybrid Magic Defaults & Submissions
# =========================================================================

@pytest.mark.anyio
async def test_b08_f14_stat_edit_modal_single_sided_magic_hybrid():
    """B08-F14: StatEditModal formats single-sided magic hybrid as '0 / 2500' and parses without physical conversion."""
    current_profile = {
        "class": "Creator",
        "hp": 80000,
        "base_atk": 0,
        "base_matk": 2500,
        "p_def": 500,
        "m_def": 400,
        "pdmg_bonus": 0.0,
        "mdmg_bonus": 35.0,
        "patk_percent": 0.0,
        "matk_percent": 18.0,
        "demi_human_dmg": 10.0,
    }
    modal = StatEditModal(user_id=123, guild_id=456, current_profile=current_profile)

    # Defaults must preserve positional notation
    assert modal.atk_input.default == "0 / 2500"
    assert modal.bonus_input.default == "0.00% / 35.00%"
    assert modal.pct_input.default == "0.00% / 18.00%"

    # Simulate submission with these defaults
    interaction = MagicMock(spec=discord.Interaction)
    interaction.user = MagicMock()
    interaction.user.id = 123
    interaction.user.display_name = "CreatorTest"
    interaction.message = MagicMock()
    interaction.response = MagicMock()
    interaction.response.is_done.return_value = False
    interaction.response.edit_message = AsyncMock()
    interaction.followup = MagicMock()
    interaction.followup.send = AsyncMock()

    with patch("database.save_member_profile") as mock_save, \
         patch("database.get_member_activity", return_value={"rank": "Member"}):
        mock_save.return_value = True
        await modal.on_submit(interaction)

        assert mock_save.called
        saved_profile = mock_save.call_args[0][2]
        assert saved_profile["base_atk"] == 0
        assert saved_profile["base_matk"] == 2500
        assert saved_profile["pdmg_bonus"] == 0.0
        assert saved_profile["mdmg_bonus"] == 35.0
        assert saved_profile["demi_human_dmg"] == 10.0  # Preserved PvP stat!


@pytest.mark.anyio
async def test_b08_f14_stat_edit_modal_slash_only_input_parsing():
    """B08-F14: Submitting '/ 2800' parses as 0 ATK and 2800 MATK."""
    current_profile = {"class": "Creator"}
    modal = StatEditModal(user_id=123, guild_id=456, current_profile=current_profile)
    modal.atk_input._value = "/ 2800"
    modal.bonus_input._value = "/ 32.50"
    modal.pct_input._value = "/ 15.00"

    interaction = MagicMock(spec=discord.Interaction)
    interaction.user.id = 123
    interaction.user.display_name = "Test"
    interaction.message = None
    interaction.response.is_done.return_value = False
    interaction.response.send_message = AsyncMock()

    with patch("database.save_member_profile") as mock_save, \
         patch("database.get_member_activity", return_value={"rank": "Member"}):
        mock_save.return_value = True
        await modal.on_submit(interaction)

        saved = mock_save.call_args[0][2]
        assert saved["base_atk"] == 0
        assert saved["base_matk"] == 2800
        assert saved["pdmg_bonus"] == 0.0
        assert saved["mdmg_bonus"] == 32.50
        assert saved["patk_percent"] == 0.0
        assert saved["matk_percent"] == 15.0


# =========================================================================
# B08-F15: Strict Enhancement Parsing
# =========================================================================

def test_b08_f15_normalize_enhancement_input_delimiters():
    """B08-F15: Single space, slash, and comma delimiters are correctly supported."""
    assert normalize_enhancement_input("50 50 51", expected_count=3) == "50 / 50 / 51"
    assert normalize_enhancement_input("50/50/51", expected_count=3) == "50 / 50 / 51"
    assert normalize_enhancement_input("50, 50, 51", expected_count=3) == "50 / 50 / 51"


def test_b08_f15_normalize_enhancement_input_prefixes_and_idempotency():
    """B08-F15: Allowed prefixes ('+', 'Lv.') are stripped, and output is idempotent."""
    assert normalize_enhancement_input("+50 / +50 / +51", expected_count=3) == "50 / 50 / 51"
    assert normalize_enhancement_input("Lv.50, Lv.50, Lv.51", expected_count=3) == "50 / 50 / 51"
    assert normalize_enhancement_input("50 / 50 / 51", expected_count=3) == "50 / 50 / 51"
    assert normalize_enhancement_input("60", expected_count=2) == "60 / 60"
    assert normalize_enhancement_input("60", expected_count=1) == "60"


def test_b08_f15_normalize_enhancement_input_rejections():
    """B08-F15 & Mandatory Correction 2: Rejects negatives, malformed tokens, out-of-range, and ambiguous lengths."""
    assert normalize_enhancement_input("-5", expected_count=1) == ""
    assert normalize_enhancement_input("50abc", expected_count=1) == ""
    assert normalize_enhancement_input("250", expected_count=1) == ""  # > 200 bound
    assert normalize_enhancement_input("50 50", expected_count=3) == ""  # Ambiguous (2 when 3 expected)
    assert normalize_enhancement_input("none", expected_count=1) == ""


# =========================================================================
# B08-F16: Title Precedence in OCR Scans
# =========================================================================

def test_b08_f16_title_precedence_in_scanned_profile():
    """B08-F16: OCR result['title'] takes precedence over sheet_data and existing profile."""
    result = {"title": "Pathfinder III"}
    sheet_data = {"title": "Explorer I"}
    existing = {"title": "Ragnarok Member"}

    with patch("services.sheets.sanitize_title", side_effect=lambda t: t if t else ""):
        profile = build_scanned_profile_data(result, sheet_data=sheet_data, existing=existing)
        assert profile["title"] == "Pathfinder III"

        # When OCR has no title, falls back to sheet_data
        profile_fallback = build_scanned_profile_data({}, sheet_data=sheet_data, existing=existing)
        assert profile_fallback["title"] == "Explorer I"


# =========================================================================
# B08-F17: 9 Secondary PvP Fields Included and Preserved Across Channels
# =========================================================================

def test_b08_f17_all_pvp_fields_included_and_preserve_existing():
    """B08-F17: All nine secondary PvP fields are persisted and unobserved fields preserve existing."""
    result = {
        "demi_human_dmg": 18.5,
        "medium_dmg": 14.0,
        "pdmg_reduction": 9.5,
        # Other 6 fields unobserved
    }
    existing = {
        "reduction_druid": 6.5,
        "reduction_merchant": 7.0,
        "reduction_mage": 5.5,
        "mdmg_reduction": 8.0,
        "medium_reduction": 11.0,
        "demi_human_reduction": 12.5,
    }
    profile = build_scanned_profile_data(result, existing=existing)

    assert profile["demi_human_dmg"] == 18.5
    assert profile["medium_dmg"] == 14.0
    assert profile["pdmg_reduction"] == 9.5
    assert profile["reduction_druid"] == 6.5
    assert profile["reduction_merchant"] == 7.0
    assert profile["reduction_mage"] == 5.5
    assert profile["mdmg_reduction"] == 8.0
    assert profile["medium_reduction"] == 11.0
    assert profile["demi_human_reduction"] == 12.5


# =========================================================================
# B08-F18: Embed Precedence, Legitimate Zero & Modal Cache Updates
# =========================================================================

def test_b08_f18_embed_precedence_and_legitimate_zero():
    """B08-F18 & Mandatory Correction 1: Authoritative profile_data takes precedence over stale Sheets, preserving 0."""
    target = MagicMock(spec=discord.User)
    target.id = 123
    target.display_name = "PlayerOne"
    target.avatar = None

    profile_data = {
        "ign": "PlayerOne",
        "class": "High Wizard",
        "hp": 65000,
        "base_atk": 0,  # Legitimate 0
        "base_matk": 3200,
        "gear_rating": 48000,
        "pdmg_bonus": 0.0,
        "mdmg_bonus": 40.0,
    }
    stale_sheet = {
        "class": "Lord Knight",
        "hp": 99999,
        "base_atk": 4500,
        "base_matk": 1000,
        "gear_rating": 75000,
    }

    with patch("database.get_member_activity", return_value={"rank": "Sergeant"}), \
         patch("services.sheets.sanitize_title", return_value="Explorer I"):
        embed = build_profile_embed(target, 456, profile_data, stale_sheet)

        # Title uses High Wizard, not Lord Knight
        assert "High Wizard" in embed.title
        # Gear rating uses 48,000, not 75,000
        assert "48,000" in embed.description
        # HP in fields uses 65,000, not 99,999
        hp_field = [f for f in embed.fields if "Vitality" in f.name][0]
        assert "65,000" in hp_field.value
        assert "99,999" not in hp_field.value
        # Offense in fields uses 3,200 MATK
        offense_field = [f for f in embed.fields if "Offense" in f.name][0]
        assert "3,200" in offense_field.value
        assert "4,500" not in offense_field.value


@pytest.mark.anyio
async def test_b08_f18_gear_modal_updates_parent_view_and_sheet_cache():
    """B08-F18: GearEditModal submission updates parent_view.profile_data and sheet_data cache."""
    current_profile = {"gear_rating": 40000, "enhancement_weapon": "50"}
    sheet_data = {"gear_rating": 40000, "enhancement_weapon": "50"}
    parent_view = MagicMock()
    parent_view.profile_data = dict(current_profile)
    parent_view.sheet_data = dict(sheet_data)

    target_user = MagicMock(spec=discord.User)
    target_user.id = 123
    target_user.display_name = "Player"

    modal = GearEditModal(
        user_id=123,
        guild_id=456,
        current_profile=current_profile,
        target_user=target_user,
        sheet_data=sheet_data,
        parent_view=parent_view,
    )
    modal.gear_input._value = "48000"
    modal.wep_input._value = "60"
    modal.acce_input._value = "60/60"
    modal.arm_input._value = "50/50/51"

    interaction = MagicMock(spec=discord.Interaction)
    interaction.user = target_user
    interaction.message = MagicMock()
    interaction.response.edit_message = AsyncMock()
    interaction.followup.send = AsyncMock()

    with patch("database.save_member_profile") as mock_save, \
         patch("database.get_member_activity", return_value={"rank": "Member"}):
        mock_save.return_value = True
        await modal.on_submit(interaction)

        assert modal.sheet_data["gear_rating"] == 48000
        assert modal.current_profile["gear_rating"] == 48000
        assert parent_view.profile_data["gear_rating"] == 48000
        assert parent_view.sheet_data["gear_rating"] == 48000


# =========================================================================
# B08-F19: DM /profile Scan Preserves Validated guild_id
# =========================================================================

@pytest.mark.anyio
async def test_b08_f19_profile_command_preserves_validated_guild_id_in_dm():
    """B08-F19: /profile slash scan in DM retains validated fallback guild_id, not 0."""
    cog = ProfileCog(MagicMock())
    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = None
    interaction.guild_id = None
    interaction.user.id = 12345
    interaction.user.display_name = "DMUser"
    interaction.response.defer = AsyncMock()
    interaction.edit_original_response = AsyncMock()

    guild_mock = MagicMock()
    guild_mock.id = 1313387745241989181
    member_mock = MagicMock()
    member_mock.id = 12345
    guild_mock.get_member.return_value = member_mock
    cog.bot.get_guild.return_value = guild_mock

    attachment = MagicMock(spec=discord.Attachment)
    attachment.read = AsyncMock(return_value=b"fake_image_bytes")

    with patch("services.discord_utils.enforce_bot_channel", return_value=True), \
         patch("services.ai_vision.compute_image_hash", return_value="hash123"), \
         patch("database.check_image_hash_exists", return_value=False), \
         patch("database.get_member_profile", return_value={}), \
         patch("database.get_member_by_user_id", return_value={}), \
         patch("services.ai_vision.analyze_character_screenshots", return_value={"success": True, "hp": 50000}), \
         patch("database.save_member_profile", return_value=True) as mock_save, \
         patch("database.record_image_hash"), \
         patch("database.record_scan_metric"):

        await cog.profile_command.callback(cog, interaction, image1=attachment)

        assert mock_save.called
        # First arg user_id, second arg guild_id
        passed_guild_id = mock_save.call_args[0][1]
        assert passed_guild_id == 1313387745241989181
        assert passed_guild_id != 0


# =========================================================================
# B08-F20: Persistence Before Metric & Hash Recording
# =========================================================================

@pytest.mark.anyio
async def test_b08_f20_stat_check_persistence_failure_allows_retry_without_hash():
    """B08-F20: If database.save_member_profile returns False, hashes and success metrics are NOT recorded."""
    cog = ProfileCog(MagicMock())
    message = MagicMock(spec=discord.Message)
    message.author.id = 555
    message.guild.id = 999
    message.channel.name = "stat-check"
    message.channel.send = AsyncMock()

    attachment = MagicMock(spec=discord.Attachment)
    attachment.filename = "stats.png"
    attachment.read = AsyncMock(return_value=b"image_bytes")
    message.attachments = [attachment]

    with patch("services.ai_vision.compute_image_hash", return_value="hash_test"), \
         patch("database.check_image_hash_exists", return_value=False), \
         patch("services.ai_vision.analyze_character_screenshots", return_value={"success": True, "hp": 50000}), \
         patch("database.save_member_profile", return_value=False) as mock_save, \
         patch("database.record_image_hash") as mock_record_hash, \
         patch("database.record_scan_metric") as mock_record_metric:

        await cog.handle_stat_check_upload(message, [attachment])

        assert mock_save.called
        # Image hash must NOT be recorded on persistence failure
        assert not mock_record_hash.called
        # Cooldown must NOT be updated
        assert 555 not in cog._scan_cooldowns
        # Failed metric recorded
        mock_record_metric.assert_called_with(555, tokens=0, is_duplicate=False, status="failed")


@pytest.mark.anyio
async def test_b08_f20_stat_check_metric_failure_after_save_does_not_crash():
    """B08-F20 & Mandatory Correction 5: Partial failure during metric recording post-save does not fail scan response."""
    cog = ProfileCog(MagicMock())
    message = MagicMock(spec=discord.Message)
    message.author.id = 777
    message.guild.id = 999
    message.channel.name = "stat-check"
    prompt_msg = MagicMock()
    prompt_msg.edit = AsyncMock()
    message.channel.send = AsyncMock(return_value=prompt_msg)

    attachment = MagicMock(spec=discord.Attachment)
    attachment.filename = "stats.png"
    attachment.read = AsyncMock(return_value=b"image_bytes")
    message.attachments = [attachment]

    with patch("services.ai_vision.compute_image_hash", return_value="hash_ok"), \
         patch("database.check_image_hash_exists", return_value=False), \
         patch("services.ai_vision.analyze_character_screenshots", return_value={"success": True, "hp": 60000}), \
         patch("database.save_member_profile", return_value=True), \
         patch("database.record_image_hash"), \
         patch("database.record_scan_metric", side_effect=RuntimeError("Metric service error")):

        await cog.handle_stat_check_upload(message, [attachment])

        # Even though metric recording raised, the user was shown the success view!
        assert prompt_msg.edit.called
        edit_content = prompt_msg.edit.call_args[1].get("content") or prompt_msg.edit.call_args[0][0]
        assert "Character Profile Scanned & Updated" in edit_content


# =========================================================================
# Additional Coverage: Pure Magic/Physical and DM Guild Isolation
# =========================================================================

def test_pure_magic_and_pure_physical_class_stats():
    """Verify pure magic zeroes physical attack/bonuses, and pure physical zeroes magic attack/bonuses."""
    # Pure Magic (High Wizard)
    mag_result = {
        "class": "High Wizard",
        "hp": 50000,
        "base_atk": 2000,  # Should be zeroed out
        "base_matk": 3500,
        "dmg_bonus": 38.0,
        "atk_matk_percent": 15.0,
    }
    mag_prof = build_scanned_profile_data(mag_result)
    assert mag_prof["base_atk"] == 0
    assert mag_prof["base_matk"] == 3500
    assert mag_prof["pdmg_bonus"] == 0.0
    assert mag_prof["mdmg_bonus"] == 38.0
    assert mag_prof["patk_percent"] == 0.0
    assert mag_prof["matk_percent"] == 15.0

    # Pure Physical (Sniper)
    phys_result = {
        "class": "Sniper",
        "hp": 90000,
        "base_atk": 4200,
        "base_matk": 1500,  # Should be zeroed out
        "dmg_bonus": 32.0,
        "atk_matk_percent": 12.0,
    }
    phys_prof = build_scanned_profile_data(phys_result)
    assert phys_prof["base_atk"] == 4200
    assert phys_prof["base_matk"] == 0
    assert phys_prof["pdmg_bonus"] == 32.0
    assert phys_prof["mdmg_bonus"] == 0.0
    assert phys_prof["patk_percent"] == 12.0
    assert phys_prof["matk_percent"] == 0.0


@pytest.mark.anyio
async def test_dm_profile_command_rejects_non_guild_member():
    """Verify DM /profile scan rejects users who are not active members of the guild."""
    cog = ProfileCog(MagicMock())
    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = None
    interaction.guild_id = None
    interaction.user.id = 99999
    interaction.response.send_message = AsyncMock()

    guild_mock = MagicMock()
    guild_mock.get_member.return_value = None
    guild_mock.fetch_member = AsyncMock(return_value=None)
    cog.bot.get_guild.return_value = guild_mock

    attachment = MagicMock(spec=discord.Attachment)

    with patch("services.discord_utils.enforce_bot_channel", return_value=True):
        await cog.profile_command.callback(cog, interaction, image1=attachment)

        assert interaction.response.send_message.called
        msg = interaction.response.send_message.call_args[0][0]
        assert "Access Denied" in msg
