"""
tests/test_profile_screenshot_upload_fix.py

Comprehensive tests verifying the end-to-end /profile screenshot upload flow
and all 9 required operational release gate scenarios:
1. Single valid stat screenshot
2. Multiple stat screenshots
3. Refinement-only screenshot
4. Mixed combat and refinement screenshots
5. Valid recorded zero values
6. Duplicate screenshot submission
7. OCR failure
8. Database persistence failure
9. Successful database save followed by Discord response failure
"""

import time
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
import discord

from cogs.profile import (
    ProfileCog,
    build_scanned_profile_data,
    build_profile_embed,
    render_stat_bar,
    StatEditModal,
    GearEditModal,
    BuildEditModal,
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def mock_bot():
    bot = MagicMock()
    return bot


@pytest.fixture
def cog(mock_bot):
    c = ProfileCog(mock_bot)
    c._active_scans = set()
    c._scan_cooldowns = {}
    return c


def create_mock_interaction(user_id=12345678, user_name="TestHero", guild_id=1313387745241989181):
    interaction = MagicMock(spec=discord.Interaction)
    interaction.user = MagicMock(spec=discord.Member)
    interaction.user.id = user_id
    interaction.user.name = user_name
    interaction.user.display_name = user_name
    interaction.user.mention = f"<@{user_id}>"
    interaction.guild_id = guild_id
    interaction.guild = MagicMock()
    interaction.channel_id = 987654
    interaction.channel = MagicMock()
    interaction.response = MagicMock()
    interaction.response.defer = AsyncMock()
    interaction.response.send_message = AsyncMock()
    interaction.edit_original_response = AsyncMock()
    return interaction


def create_mock_attachment(filename="stat_panel.png", content_bytes=b"sample_image_bytes"):
    att = MagicMock(spec=discord.Attachment)
    att.filename = filename
    att.content_type = "image/png"
    att.read = AsyncMock(return_value=content_bytes)
    return att


# =========================================================================
# Scenario 1: Single Valid Stat Screenshot
# =========================================================================

@pytest.mark.anyio
async def test_scenario_1_single_valid_stat_screenshot(cog):
    """1. Single valid stat screenshot: updates stats, saves DB, sends updated profile card."""
    interaction = create_mock_interaction()
    att1 = create_mock_attachment("stats.png", b"stat_bytes_1")

    ocr_result = {
        "success": True,
        "class": "Lord Knight",
        "hp": 85000,
        "base_atk": 4200,
        "base_matk": 0,
        "def": 1200,
        "mdef": 800,
        "dmg_bonus": 15.5,
        "atk_matk_percent": 12.0,
        "gear_rating": 48000,
        "is_refine_screen": False,
    }

    with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
         patch("cogs.profile.is_officer", return_value=False), \
         patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)), \
         patch("services.sheets.get_full_sheet_member_db", return_value={}), \
         patch("services.sheets.get_sheet_mapping_members", return_value={}), \
         patch("services.sheets.get_sheet_roster_divisions", return_value={}), \
         patch("services.sheets.update_sheet_member_stats", return_value=True), \
         patch("services.ai_vision.compute_image_hash", return_value="hash_single_1"), \
         patch("services.ai_vision.analyze_character_screenshots", return_value=ocr_result), \
         patch("database.check_image_hash_exists", return_value=False), \
         patch("database.get_member_profile", return_value={"ign": "TestHero", "hp": 50000}), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile", return_value=True) as mock_save, \
         patch("database.record_image_hash") as mock_record_hash, \
         patch("database.record_scan_metric") as mock_metric:

        await cog.profile_command.callback(
            cog,
            interaction=interaction,
            member=None,
            image1=att1
        )

        # 1. No NameError raised
        # 2. Database save called with updated stats
        mock_save.assert_called_once()
        saved_data = mock_save.call_args[0][2]
        assert saved_data["hp"] == 85000
        assert saved_data["base_atk"] == 4200
        assert saved_data["gear_rating"] == 48000

        # 3. Hash recorded
        mock_record_hash.assert_called_once_with(interaction.user.id, "hash_single_1")
        mock_metric.assert_called_once_with(interaction.user.id, tokens=500, is_duplicate=False, status="success")

        # 4. Success message delivered
        interaction.edit_original_response.assert_awaited()
        call_kwargs = interaction.edit_original_response.call_args[1]
        assert "Character Profile Updated!" in call_kwargs["content"] or "Stat Scan Tip" in call_kwargs["content"]
        assert call_kwargs["embed"] is not None


# =========================================================================
# Additional Coverage: Equipment Screenshot with Refinement Badges Is Accepted
# =========================================================================

@pytest.mark.anyio
async def test_equipment_screenshot_with_refinements_and_enhancements_is_accepted(cog):
    """Equipment screenshot showing refinement badges (+15) AND enhancement levels is NOT rejected."""
    interaction = create_mock_interaction()
    att1 = create_mock_attachment("gear_inventory.png", b"gear_inventory_bytes")

    existing_profile = {
        "ign": "TestHero",
        "class": "Lord Knight",
        "hp": 95000,
        "base_atk": 4400,
        "gear_rating": 49000,
        "enhancement_weapon": "+10",
    }

    # Model detected refinement values (is_refine_screen: True), but also extracted enhancement & gear rating
    ocr_result = {
        "success": True,
        "class": "Lord Knight",
        "gear_rating": 54000,
        "title": "Explorer I",
        "enhancement_weapon": "+15",
        "enhancement_armor": "+12",
        "is_refine_screen": True,  # Refinement values observed on screen
        "hp": 0,  # No combat panel on inventory screen
        "base_atk": 0,
        "base_matk": 0,
        "def": 0,
        "mdef": 0,
        "dmg_bonus": 0.0,
        "atk_matk_percent": 0.0,
    }

    with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
         patch("cogs.profile.is_officer", return_value=False), \
         patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)), \
         patch("services.sheets.get_full_sheet_member_db", return_value={}), \
         patch("services.sheets.get_sheet_mapping_members", return_value={}), \
         patch("services.sheets.get_sheet_roster_divisions", return_value={}), \
         patch("services.sheets.update_sheet_member_stats", return_value=True), \
         patch("services.ai_vision.compute_image_hash", return_value="hash_gear_refine"), \
         patch("services.ai_vision.analyze_character_screenshots", return_value=ocr_result), \
         patch("database.check_image_hash_exists", return_value=False), \
         patch("database.get_member_profile", return_value=existing_profile), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile", return_value=True) as mock_save, \
         patch("database.record_image_hash"), \
         patch("database.record_scan_metric"):

        await cog.profile_command.callback(
            cog,
            interaction=interaction,
            member=None,
            image1=att1
        )

        # Must NOT be rejected as "Wrong Screen Detected"
        mock_save.assert_called_once()
        saved = mock_save.call_args[0][2]

        # Enhancements & gear rating updated
        assert saved["enhancement_weapon"] == "+15"
        assert saved["enhancement_armor"] == "+12"
        assert saved["gear_rating"] == 54000
        assert saved["title"] == "Explorer I"

        # Combat stats preserved from existing
        assert saved["hp"] == 95000
        assert saved["base_atk"] == 4400

        call_kwargs = interaction.edit_original_response.call_args[1]
        assert "Wrong Screen Detected" not in call_kwargs["content"]
        assert "Stat Scan Tip" in call_kwargs["content"] or "Character Profile Updated!" in call_kwargs["content"]


        assert call_kwargs["embed"] is not None


# =========================================================================
# Scenario 2: Multiple Stat Screenshots
# =========================================================================

@pytest.mark.anyio
async def test_scenario_2_multiple_stat_screenshots(cog):
    """2. Multiple stat screenshots: aggregates both, reads concurrently, and persists."""
    interaction = create_mock_interaction()
    att1 = create_mock_attachment("stats.png", b"stat_bytes_1")
    att2 = create_mock_attachment("gear.png", b"gear_bytes_2")

    ocr_result = {
        "success": True,
        "class": "Sniper",
        "hp": 72000,
        "base_atk": 4600,
        "base_matk": 0,
        "def": 950,
        "mdef": 650,
        "dmg_bonus": 24.0,
        "atk_matk_percent": 18.5,
        "gear_rating": 52000,
        "title": "Explorer I",
        "is_refine_screen": False,
    }

    with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
         patch("cogs.profile.is_officer", return_value=False), \
         patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)), \
         patch("services.sheets.get_full_sheet_member_db", return_value={}), \
         patch("services.sheets.get_sheet_mapping_members", return_value={}), \
         patch("services.sheets.get_sheet_roster_divisions", return_value={}), \
         patch("services.sheets.update_sheet_member_stats", return_value=True), \
         patch("services.ai_vision.compute_image_hash", side_effect=lambda b: f"hash_{len(b)}"), \
         patch("services.ai_vision.analyze_character_screenshots", return_value=ocr_result) as mock_vision, \
         patch("database.check_image_hash_exists", return_value=False), \
         patch("database.get_member_profile", return_value={"ign": "TestHero"}), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile", return_value=True) as mock_save, \
         patch("database.record_image_hash") as mock_record_hash, \
         patch("database.record_scan_metric"):

        await cog.profile_command.callback(
            cog,
            interaction=interaction,
            member=None,
            image1=att1,
            image2=att2
        )

        # Vision called with both images
        mock_vision.assert_called_once()
        images_passed = mock_vision.call_args[0][0]
        assert len(images_passed) == 2

        # Saved with all fields
        mock_save.assert_called_once()
        saved_data = mock_save.call_args[0][2]
        assert saved_data["hp"] == 72000
        assert saved_data["base_atk"] == 4600
        assert saved_data["title"] == "Explorer I"
        assert saved_data["gear_rating"] == 52000

        # Both hashes recorded
        assert mock_record_hash.call_count == 2

        call_kwargs = interaction.edit_original_response.call_args[1]
        assert "Character Profile Updated!" in call_kwargs["content"] or "Stat Scan Tip" in call_kwargs["content"]
        assert call_kwargs["embed"] is not None


# =========================================================================
# Additional Coverage: Equipment Screenshot with Refinement Badges Is Accepted
# =========================================================================

@pytest.mark.anyio
async def test_equipment_screenshot_with_refinements_and_enhancements_is_accepted(cog):
    """Equipment screenshot showing refinement badges (+15) AND enhancement levels is NOT rejected."""
    interaction = create_mock_interaction()
    att1 = create_mock_attachment("gear_inventory.png", b"gear_inventory_bytes")

    existing_profile = {
        "ign": "TestHero",
        "class": "Lord Knight",
        "hp": 95000,
        "base_atk": 4400,
        "gear_rating": 49000,
        "enhancement_weapon": "+10",
    }

    # Model detected refinement values (is_refine_screen: True), but also extracted enhancement & gear rating
    ocr_result = {
        "success": True,
        "class": "Lord Knight",
        "gear_rating": 54000,
        "title": "Explorer I",
        "enhancement_weapon": "+15",
        "enhancement_armor": "+12",
        "is_refine_screen": True,  # Refinement values observed on screen
        "hp": 0,  # No combat panel on inventory screen
        "base_atk": 0,
        "base_matk": 0,
        "def": 0,
        "mdef": 0,
        "dmg_bonus": 0.0,
        "atk_matk_percent": 0.0,
    }

    with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
         patch("cogs.profile.is_officer", return_value=False), \
         patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)), \
         patch("services.sheets.get_full_sheet_member_db", return_value={}), \
         patch("services.sheets.get_sheet_mapping_members", return_value={}), \
         patch("services.sheets.get_sheet_roster_divisions", return_value={}), \
         patch("services.sheets.update_sheet_member_stats", return_value=True), \
         patch("services.ai_vision.compute_image_hash", return_value="hash_gear_refine"), \
         patch("services.ai_vision.analyze_character_screenshots", return_value=ocr_result), \
         patch("database.check_image_hash_exists", return_value=False), \
         patch("database.get_member_profile", return_value=existing_profile), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile", return_value=True) as mock_save, \
         patch("database.record_image_hash"), \
         patch("database.record_scan_metric"):

        await cog.profile_command.callback(
            cog,
            interaction=interaction,
            member=None,
            image1=att1
        )

        # Must NOT be rejected as "Wrong Screen Detected"
        mock_save.assert_called_once()
        saved = mock_save.call_args[0][2]

        # Enhancements & gear rating updated
        assert saved["enhancement_weapon"] == "+15"
        assert saved["enhancement_armor"] == "+12"
        assert saved["gear_rating"] == 54000
        assert saved["title"] == "Explorer I"

        # Combat stats preserved from existing
        assert saved["hp"] == 95000
        assert saved["base_atk"] == 4400

        call_kwargs = interaction.edit_original_response.call_args[1]
        assert "Wrong Screen Detected" not in call_kwargs["content"]
        assert "Stat Scan Tip" in call_kwargs["content"] or "Character Profile Updated!" in call_kwargs["content"]


# =========================================================================
# Scenario 3: Refinement-Only Screenshot
# =========================================================================

@pytest.mark.anyio
async def test_scenario_3_refinement_only_screenshot_preserves_profile(cog):
    """3. Refinement-only screenshot: preserves existing profile without saving 0 stats."""
    interaction = create_mock_interaction()
    att1 = create_mock_attachment("refine_anvil.png", b"refine_screen_bytes")

    existing_profile = {
        "ign": "TestHero",
        "class": "Lord Knight",
        "hp": 75000,
        "base_atk": 3800,
        "gear_rating": 45000,
        "enhancement_weapon": "+12"
    }

    ocr_result = {
        "success": True,
        "is_refine_screen": True,
        "hp": 0,
        "base_atk": 0,
        "base_matk": 0,
        "def": 0,
        "mdef": 0,
        "dmg_bonus": 0.0,
        "atk_matk_percent": 0.0,
    }

    with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
         patch("cogs.profile.is_officer", return_value=False), \
         patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)), \
         patch("services.sheets.get_full_sheet_member_db", return_value={}), \
         patch("services.sheets.get_sheet_mapping_members", return_value={}), \
         patch("services.sheets.get_sheet_roster_divisions", return_value={}), \
         patch("services.ai_vision.compute_image_hash", return_value="hash_refine"), \
         patch("services.ai_vision.analyze_character_screenshots", return_value=ocr_result), \
         patch("database.check_image_hash_exists", return_value=False), \
         patch("database.get_member_profile", return_value=existing_profile), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile") as mock_save, \
         patch("database.record_image_hash") as mock_record_hash, \
         patch("database.record_scan_metric") as mock_metric:

        await cog.profile_command.callback(
            cog,
            interaction=interaction,
            member=None,
            image1=att1
        )

        # Database profile MUST NOT be overwritten
        mock_save.assert_not_called()

        # Hash recorded with wrong_screen status to prevent repeat spam
        mock_record_hash.assert_called_once_with(interaction.user.id, "hash_refine")
        mock_metric.assert_called_once_with(interaction.user.id, tokens=500, is_duplicate=False, status="wrong_screen")

        # User warned about Refine vs Enhance screen
        call_kwargs = interaction.edit_original_response.call_args[1]
        assert "Wrong Screen Detected" in call_kwargs["content"]
        assert "Refine" in call_kwargs["content"]
        assert "Enhance" in call_kwargs["content"]
        assert "Your existing profile was preserved without changes." in call_kwargs["content"]


# =========================================================================
# Scenario 4: Mixed Combat and Refinement Screenshots
# =========================================================================

@pytest.mark.anyio
async def test_scenario_4_mixed_combat_and_refinement_screenshots(cog):
    """4. Mixed combat & refine: updates combat stats, preserves existing enhancements, skips refine."""
    interaction = create_mock_interaction()
    att1 = create_mock_attachment("stats.png", b"stat_bytes")
    att2 = create_mock_attachment("refine.png", b"refine_bytes")

    existing_profile = {
        "ign": "TestHero",
        "class": "Lord Knight",
        "hp": 60000,
        "base_atk": 3000,
        "enhancement_weapon": "+14",
        "enhancement_armor": "+10",
    }

    ocr_result = {
        "success": True,
        "class": "Lord Knight",
        "hp": 80000,
        "base_atk": 4000,
        "base_matk": 0,
        "def": 1100,
        "mdef": 700,
        "dmg_bonus": 18.0,
        "atk_matk_percent": 14.0,
        "gear_rating": 47000,
        "is_refine_screen": True,  # User also included a refine screen
    }

    with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
         patch("cogs.profile.is_officer", return_value=False), \
         patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)), \
         patch("services.sheets.get_full_sheet_member_db", return_value={}), \
         patch("services.sheets.get_sheet_mapping_members", return_value={}), \
         patch("services.sheets.get_sheet_roster_divisions", return_value={}), \
         patch("services.sheets.update_sheet_member_stats", return_value=True), \
         patch("services.ai_vision.compute_image_hash", side_effect=lambda b: f"hash_{len(b)}"), \
         patch("services.ai_vision.analyze_character_screenshots", return_value=ocr_result), \
         patch("database.check_image_hash_exists", return_value=False), \
         patch("database.get_member_profile", return_value=existing_profile), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile", return_value=True) as mock_save, \
         patch("database.record_image_hash"), \
         patch("database.record_scan_metric"):

        await cog.profile_command.callback(
            cog,
            interaction=interaction,
            member=None,
            image1=att1,
            image2=att2
        )

        mock_save.assert_called_once()
        saved_data = mock_save.call_args[0][2]
        # Combat stats updated
        assert saved_data["hp"] == 80000
        assert saved_data["base_atk"] == 4000
        # Enhancements preserved from existing because refine screen was skipped
        assert saved_data["enhancement_weapon"] == "+14"
        assert saved_data["enhancement_armor"] == "+10"

        call_kwargs = interaction.edit_original_response.call_args[1]
        assert "Refine Screen Skipped" in call_kwargs["content"]
        assert "Combat stats were updated" in call_kwargs["content"]


# =========================================================================
# Scenario 5: Valid Recorded Zero Values
# =========================================================================

@pytest.mark.anyio
async def test_scenario_5_valid_recorded_zero_values(cog):
    """5. Legitimate numeric zero values: pure magic class base_atk=0 and pdmg=0.0 are preserved."""
    interaction = create_mock_interaction()
    att1 = create_mock_attachment("magic_stats.png", b"magic_stat_bytes")

    ocr_result = {
        "success": True,
        "class": "High Wizard",
        "hp": 65000,
        "base_atk": 0,
        "base_matk": 14000,
        "def": 800,
        "mdef": 1100,
        "dmg_bonus": 22.0,
        "pdmg_bonus": 0.0,
        "mdmg_bonus": 22.0,
        "patk_percent": 0.0,
        "matk_percent": 15.0,
        "atk_matk_percent": 15.0,
        "gear_rating": 49000,
        "is_refine_screen": False,
    }

    with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
         patch("cogs.profile.is_officer", return_value=False), \
         patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)), \
         patch("services.sheets.get_full_sheet_member_db", return_value={}), \
         patch("services.sheets.get_sheet_mapping_members", return_value={}), \
         patch("services.sheets.get_sheet_roster_divisions", return_value={}), \
         patch("services.sheets.update_sheet_member_stats", return_value=True), \
         patch("services.ai_vision.compute_image_hash", return_value="hash_magic_1"), \
         patch("services.ai_vision.analyze_character_screenshots", return_value=ocr_result), \
         patch("database.check_image_hash_exists", return_value=False), \
         patch("database.get_member_profile", return_value={"ign": "TestHero", "class": "High Wizard"}), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile", return_value=True) as mock_save, \
         patch("database.record_image_hash"), \
         patch("database.record_scan_metric"):

        await cog.profile_command.callback(
            cog,
            interaction=interaction,
            member=None,
            image1=att1
        )

        mock_save.assert_called_once()
        saved = mock_save.call_args[0][2]
        assert saved["base_atk"] == 0
        assert saved["base_matk"] == 14000
        assert saved["pdmg_bonus"] == 0.0
        assert saved["mdmg_bonus"] == 22.0
        assert saved["patk_percent"] == 0.0
        assert saved["matk_percent"] == 15.0

        call_kwargs = interaction.edit_original_response.call_args[1]
        assert "Character Profile Updated!" in call_kwargs["content"] or "Stat Scan Tip" in call_kwargs["content"]
        assert call_kwargs["embed"] is not None


# =========================================================================
# Additional Coverage: Equipment Screenshot with Refinement Badges Is Accepted
# =========================================================================

@pytest.mark.anyio
async def test_equipment_screenshot_with_refinements_and_enhancements_is_accepted(cog):
    """Equipment screenshot showing refinement badges (+15) AND enhancement levels is NOT rejected."""
    interaction = create_mock_interaction()
    att1 = create_mock_attachment("gear_inventory.png", b"gear_inventory_bytes")

    existing_profile = {
        "ign": "TestHero",
        "class": "Lord Knight",
        "hp": 95000,
        "base_atk": 4400,
        "gear_rating": 49000,
        "enhancement_weapon": "+10",
    }

    # Model detected refinement values (is_refine_screen: True), but also extracted enhancement & gear rating
    ocr_result = {
        "success": True,
        "class": "Lord Knight",
        "gear_rating": 54000,
        "title": "Explorer I",
        "enhancement_weapon": "+15",
        "enhancement_armor": "+12",
        "is_refine_screen": True,  # Refinement values observed on screen
        "hp": 0,  # No combat panel on inventory screen
        "base_atk": 0,
        "base_matk": 0,
        "def": 0,
        "mdef": 0,
        "dmg_bonus": 0.0,
        "atk_matk_percent": 0.0,
    }

    with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
         patch("cogs.profile.is_officer", return_value=False), \
         patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)), \
         patch("services.sheets.get_full_sheet_member_db", return_value={}), \
         patch("services.sheets.get_sheet_mapping_members", return_value={}), \
         patch("services.sheets.get_sheet_roster_divisions", return_value={}), \
         patch("services.sheets.update_sheet_member_stats", return_value=True), \
         patch("services.ai_vision.compute_image_hash", return_value="hash_gear_refine"), \
         patch("services.ai_vision.analyze_character_screenshots", return_value=ocr_result), \
         patch("database.check_image_hash_exists", return_value=False), \
         patch("database.get_member_profile", return_value=existing_profile), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile", return_value=True) as mock_save, \
         patch("database.record_image_hash"), \
         patch("database.record_scan_metric"):

        await cog.profile_command.callback(
            cog,
            interaction=interaction,
            member=None,
            image1=att1
        )

        # Must NOT be rejected as "Wrong Screen Detected"
        mock_save.assert_called_once()
        saved = mock_save.call_args[0][2]

        # Enhancements & gear rating updated
        assert saved["enhancement_weapon"] == "+15"
        assert saved["enhancement_armor"] == "+12"
        assert saved["gear_rating"] == 54000
        assert saved["title"] == "Explorer I"

        # Combat stats preserved from existing
        assert saved["hp"] == 95000
        assert saved["base_atk"] == 4400

        call_kwargs = interaction.edit_original_response.call_args[1]
        assert "Wrong Screen Detected" not in call_kwargs["content"]
        assert "Stat Scan Tip" in call_kwargs["content"] or "Character Profile Updated!" in call_kwargs["content"]


# =========================================================================
# Scenario 6: Duplicate Screenshot Submission
# =========================================================================

@pytest.mark.anyio
async def test_scenario_6_duplicate_screenshot_submission(cog):
    """6. Duplicate submission: detects existing hash, displays current saved profile without saving again."""
    interaction = create_mock_interaction()
    att1 = create_mock_attachment("stats.png", b"exact_same_bytes")

    existing_saved_profile = {
        "ign": "TestHero",
        "class": "Lord Knight",
        "hp": 85000,
        "base_atk": 4200,
        "gear_rating": 48000
    }

    with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
         patch("cogs.profile.is_officer", return_value=False), \
         patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)), \
         patch("services.sheets.get_full_sheet_member_db", return_value={}), \
         patch("services.sheets.normalize_ign_string", return_value="testhero"), \
         patch("services.ai_vision.compute_image_hash", return_value="hash_dup_1"), \
         patch("services.ai_vision.analyze_character_screenshots") as mock_vision, \
         patch("database.check_image_hash_exists", return_value=True), \
         patch("database.get_member_profile", return_value=existing_saved_profile), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile") as mock_save, \
         patch("database.record_scan_metric") as mock_metric:

        await cog.profile_command.callback(
            cog,
            interaction=interaction,
            member=None,
            image1=att1
        )

        # Vision OCR and database save must NOT be triggered
        mock_vision.assert_not_called()
        mock_save.assert_not_called()

        # Recorded duplicate metric with 0 tokens
        mock_metric.assert_called_once_with(interaction.user.id, tokens=0, is_duplicate=True)

        call_kwargs = interaction.edit_original_response.call_args[1]
        assert "Screenshot Already Scanned" in call_kwargs["content"]
        assert "stats are current" in call_kwargs["content"]
        assert call_kwargs["embed"] is not None


# =========================================================================
# Scenario 7: OCR Failure
# =========================================================================

@pytest.mark.anyio
async def test_scenario_7_ocr_failure(cog):
    """7. OCR failure: surfaces clear error message and provides Edit Stats view without DB writes."""
    interaction = create_mock_interaction()
    att1 = create_mock_attachment("blurry.png", b"blurry_bytes")

    ocr_failure = {
        "success": False,
        "error": "Could not extract combat stats from the uploaded image. Please ensure numbers and headers are clear."
    }

    with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
         patch("cogs.profile.is_officer", return_value=False), \
         patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)), \
         patch("services.sheets.get_full_sheet_member_db", return_value={}), \
         patch("services.sheets.get_sheet_mapping_members", return_value={}), \
         patch("services.sheets.get_sheet_roster_divisions", return_value={}), \
         patch("services.ai_vision.compute_image_hash", return_value="hash_fail_1"), \
         patch("services.ai_vision.analyze_character_screenshots", return_value=ocr_failure), \
         patch("database.check_image_hash_exists", return_value=False), \
         patch("database.get_member_profile", return_value={"ign": "TestHero"}), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile") as mock_save, \
         patch("database.record_image_hash") as mock_record_hash, \
         patch("database.record_scan_metric") as mock_metric:

        await cog.profile_command.callback(
            cog,
            interaction=interaction,
            member=None,
            image1=att1
        )

        mock_save.assert_not_called()
        mock_record_hash.assert_not_called()
        mock_metric.assert_called_once_with(interaction.user.id, tokens=0, is_duplicate=False, status="failed")

        call_kwargs = interaction.edit_original_response.call_args[1]
        assert "Could not read character screenshot" in call_kwargs["content"]
        assert "Edit Stats" in call_kwargs["content"]


# =========================================================================
# Scenario 8: Database Persistence Failure
# =========================================================================

@pytest.mark.anyio
async def test_scenario_8_database_persistence_failure(cog):
    """8. Database persistence failure: reports failure, does not record hash, allows retry."""
    interaction = create_mock_interaction()
    att1 = create_mock_attachment("stats.png", b"stat_bytes")

    ocr_result = {
        "success": True,
        "class": "Lord Knight",
        "hp": 85000,
        "base_atk": 4200,
        "base_matk": 0,
        "gear_rating": 48000,
        "is_refine_screen": False,
    }

    with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
         patch("cogs.profile.is_officer", return_value=False), \
         patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)), \
         patch("services.sheets.get_full_sheet_member_db", return_value={}), \
         patch("services.sheets.get_sheet_mapping_members", return_value={}), \
         patch("services.sheets.get_sheet_roster_divisions", return_value={}), \
         patch("services.ai_vision.compute_image_hash", return_value="hash_fail_db"), \
         patch("services.ai_vision.analyze_character_screenshots", return_value=ocr_result), \
         patch("database.check_image_hash_exists", return_value=False), \
         patch("database.get_member_profile", return_value={"ign": "TestHero"}), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile", return_value=False), \
         patch("database.record_image_hash") as mock_record_hash, \
         patch("database.record_scan_metric") as mock_metric:

        await cog.profile_command.callback(
            cog,
            interaction=interaction,
            member=None,
            image1=att1
        )

        # Hash must NOT be recorded on DB failure so user can retry
        mock_record_hash.assert_not_called()
        mock_metric.assert_called_once_with(interaction.user.id, tokens=0, is_duplicate=False, status="failed")

        call_kwargs = interaction.edit_original_response.call_args[1]
        assert "Profile Save Failed" in call_kwargs["content"]


# =========================================================================
# Scenario 9: Successful DB Save Followed by Discord Response Exception
# =========================================================================

@pytest.mark.anyio
async def test_scenario_9_successful_save_followed_by_response_exception(cog):
    """9. Successful save followed by Discord exception: never tells user upload failed when DB succeeded."""
    interaction = create_mock_interaction()
    att1 = create_mock_attachment("stats.png", b"stat_bytes")

    ocr_result = {
        "success": True,
        "class": "Lord Knight",
        "hp": 85000,
        "base_atk": 4200,
        "base_matk": 0,
        "gear_rating": 48000,
        "is_refine_screen": False,
    }

    # Simulate an error in check_scan_completeness or ProfileView registration
    with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
         patch("cogs.profile.is_officer", return_value=False), \
         patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)), \
         patch("services.sheets.get_full_sheet_member_db", return_value={}), \
         patch("services.sheets.get_sheet_mapping_members", return_value={}), \
         patch("services.sheets.get_sheet_roster_divisions", return_value={}), \
         patch("services.sheets.update_sheet_member_stats", return_value=True), \
         patch("services.ai_vision.compute_image_hash", return_value="hash_save_ok"), \
         patch("services.ai_vision.analyze_character_screenshots", return_value=ocr_result), \
         patch("services.ai_vision.check_scan_completeness", side_effect=RuntimeError("Simulated completeness failure")), \
         patch("database.check_image_hash_exists", return_value=False), \
         patch("database.get_member_profile", return_value={"ign": "TestHero", "hp": 50000}), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile", return_value=True), \
         patch("database.record_image_hash"), \
         patch("database.record_scan_metric"):

        await cog.profile_command.callback(
            cog,
            interaction=interaction,
            member=None,
            image1=att1
        )

        # Caught by except block
        call_kwargs = interaction.edit_original_response.call_args[1]
        content = call_kwargs["content"]

        # MUST NOT claim "Could not process character screenshot" or "scan failed"
        assert "Could not process character screenshot" not in content
        # Must acknowledge that profile stats were saved
        assert "Character Profile Updated!" in content
        assert "stats were successfully saved to the database" in content


# =========================================================================
# Additional Coverage: Enhancement-Only Screenshot Preserves Combat Stats
# =========================================================================

def test_enhancement_only_screenshot_preserves_combat_stats():
    """Enhancement-only screenshot: updates enhancements and gear, preserves existing HP & ATK without zeroing."""
    ocr_result = {
        "success": True,
        "is_refine_screen": False,
        "enhancement_weapon": "+15",
        "enhancement_accessories": "+12",
        "enhancement_armor": "+10",
        "gear_rating": 53000,
        "hp": 0,  # Unobserved in enhancement screen
        "base_atk": 0,
        "base_matk": 0,
        "def": 0,
        "mdef": 0,
        "dmg_bonus": 0.0,
        "atk_matk_percent": 0.0,
    }

    existing = {
        "ign": "TestHero",
        "class": "Lord Knight",
        "hp": 95000,
        "base_atk": 4400,
        "p_def": 1300,
        "m_def": 900,
        "dmg_bonus": 20.0,
        "atk_matk_percent": 15.0,
        "gear_rating": 49000,
        "enhancement_weapon": "+10",
    }

    profile = build_scanned_profile_data(ocr_result, existing=existing)

    # Combat stats must be preserved from existing
    assert profile["hp"] == 95000
    assert profile["base_atk"] == 4400
    assert profile["p_def"] == 1300
    assert profile["m_def"] == 900
    assert profile["dmg_bonus"] == 20.0
    assert profile["atk_matk_percent"] == 15.0

    # Enhancement and gear must be updated
    assert profile["enhancement_weapon"] == "+15"
    assert profile["enhancement_accessories"] == "+12"
    assert profile["enhancement_armor"] == "+10"
    assert profile["gear_rating"] == 53000


# =========================================================================
# Additional Coverage: Incomplete Previous Scan Allows Retry
# =========================================================================

@pytest.mark.anyio
async def test_incomplete_previous_scan_allows_retry_when_profile_empty(cog):
    """When a hash exists but existing profile has 0 stats, scanner allows re-scan rather than rejecting."""
    interaction = create_mock_interaction()
    att1 = create_mock_attachment("stats.png", b"stat_bytes")

    # Profile in DB has no valid stats (failed previous save or empty)
    empty_profile = {
        "ign": "TestHero",
        "hp": 0,
        "base_atk": 0,
        "base_matk": 0,
        "gear_rating": 0,
        "enhancement_weapon": ""
    }

    ocr_result = {
        "success": True,
        "class": "Lord Knight",
        "hp": 85000,
        "base_atk": 4200,
        "base_matk": 0,
        "gear_rating": 48000,
        "is_refine_screen": False,
    }

    with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
         patch("cogs.profile.is_officer", return_value=False), \
         patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)), \
         patch("services.sheets.get_full_sheet_member_db", return_value={}), \
         patch("services.sheets.get_sheet_mapping_members", return_value={}), \
         patch("services.sheets.get_sheet_roster_divisions", return_value={}), \
         patch("services.sheets.update_sheet_member_stats", return_value=True), \
         patch("services.ai_vision.compute_image_hash", return_value="hash_existing_but_empty"), \
         patch("services.ai_vision.analyze_character_screenshots", return_value=ocr_result) as mock_vision, \
         patch("database.check_image_hash_exists", return_value=True), \
         patch("database.get_member_profile", return_value=empty_profile), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile", return_value=True) as mock_save, \
         patch("database.record_image_hash"), \
         patch("database.record_scan_metric"):

        await cog.profile_command.callback(
            cog,
            interaction=interaction,
            member=None,
            image1=att1
        )

        # Vision OCR was called and profile saved because previous record was empty
        mock_vision.assert_called_once()
        mock_save.assert_called_once()

        call_kwargs = interaction.edit_original_response.call_args[1]
        assert "Character Profile Updated!" in call_kwargs["content"] or "Stat Scan Tip" in call_kwargs["content"]
        assert call_kwargs["embed"] is not None


# =========================================================================
# Additional Coverage: Equipment Screenshot with Refinement Badges Is Accepted
# =========================================================================

@pytest.mark.anyio
async def test_equipment_screenshot_with_refinements_and_enhancements_is_accepted(cog):
    """Equipment screenshot showing refinement badges (+15) AND enhancement levels is NOT rejected."""
    interaction = create_mock_interaction()
    att1 = create_mock_attachment("gear_inventory.png", b"gear_inventory_bytes")

    existing_profile = {
        "ign": "TestHero",
        "class": "Lord Knight",
        "hp": 95000,
        "base_atk": 4400,
        "gear_rating": 49000,
        "enhancement_weapon": "+10",
    }

    # Model detected refinement values (is_refine_screen: True), but also extracted enhancement & gear rating
    ocr_result = {
        "success": True,
        "class": "Lord Knight",
        "gear_rating": 54000,
        "title": "Explorer I",
        "enhancement_weapon": "+15",
        "enhancement_armor": "+12",
        "is_refine_screen": True,  # Refinement values observed on screen
        "hp": 0,  # No combat panel on inventory screen
        "base_atk": 0,
        "base_matk": 0,
        "def": 0,
        "mdef": 0,
        "dmg_bonus": 0.0,
        "atk_matk_percent": 0.0,
    }

    with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
         patch("cogs.profile.is_officer", return_value=False), \
         patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)), \
         patch("services.sheets.get_full_sheet_member_db", return_value={}), \
         patch("services.sheets.get_sheet_mapping_members", return_value={}), \
         patch("services.sheets.get_sheet_roster_divisions", return_value={}), \
         patch("services.sheets.update_sheet_member_stats", return_value=True), \
         patch("services.ai_vision.compute_image_hash", return_value="hash_gear_refine"), \
         patch("services.ai_vision.analyze_character_screenshots", return_value=ocr_result), \
         patch("database.check_image_hash_exists", return_value=False), \
         patch("database.get_member_profile", return_value=existing_profile), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile", return_value=True) as mock_save, \
         patch("database.record_image_hash"), \
         patch("database.record_scan_metric"):

        await cog.profile_command.callback(
            cog,
            interaction=interaction,
            member=None,
            image1=att1
        )

        # Must NOT be rejected as "Wrong Screen Detected"
        mock_save.assert_called_once()
        saved = mock_save.call_args[0][2]

        # Enhancements & gear rating updated
        assert saved["enhancement_weapon"] == "+15"
        assert saved["enhancement_armor"] == "+12"
        assert saved["gear_rating"] == 54000
        assert saved["title"] == "Explorer I"

        # Combat stats preserved from existing
        assert saved["hp"] == 95000
        assert saved["base_atk"] == 4400

        call_kwargs = interaction.edit_original_response.call_args[1]
        assert "Wrong Screen Detected" not in call_kwargs["content"]
        assert "Stat Scan Tip" in call_kwargs["content"] or "Character Profile Updated!" in call_kwargs["content"]


# =========================================================================
# Additional Regression Tests for /profile Stats Fix
# =========================================================================

def test_render_stat_bar_uses_solid_blocks():
    """Verify render_stat_bar renders solid block characters without slanted unicode."""
    bar = render_stat_bar(50, 100, length=10)
    assert bar == "█████░░░░░"
    assert "▰" not in bar
    assert "▱" not in bar

    empty_bar = render_stat_bar(0, 100, length=6)
    assert empty_bar == "░░░░░░"

    full_bar = render_stat_bar(100, 100, length=6)
    assert full_bar == "██████"


def test_build_scanned_profile_data_preserves_gear_rating_when_ocr_returns_zero():
    """When OCR scan returns 0 for gear_rating, preserve existing gear rating."""
    existing = {
        "ign": "t0pGunner",
        "class": "Bard",
        "gear_rating": 68366,
        "hp": 185780,
        "base_atk": 5410,
        "p_def": 946,
        "m_def": 507,
    }
    sheet_data = {
        "ign": "t0pGunner",
        "gear_rating": 68366,
    }
    ocr_result = {
        "gear_rating": 0,  # OCR crop did not contain top-level gear rating
        "hp": 185780,
        "base_atk": 5410,
        "p_def": 946,
        "m_def": 507,
        "is_refine_screen": False,
    }

    scanned = build_scanned_profile_data(
        ocr_result,
        existing=existing,
        sheet_data=sheet_data,
        app_mem={"ign": "t0pGunner"},
    )

    assert scanned["gear_rating"] == 68366
    assert scanned["gear"] == 68366


def test_build_scanned_profile_data_preserves_secondary_pvp_stats_when_ocr_omits_them():
    """When OCR scan does not include secondary PvP stats, existing values are preserved."""
    existing = {
        "ign": "t0pGunner",
        "class": "Bard",
        "gear_rating": 68366,
        "demi_human_dmg": 25.04,
        "medium_dmg": 20.16,
        "medium_reduction": 7.99,
        "mdmg_reduction": 35.75,
    }
    sheet_data = {}
    ocr_result = {
        "hp": 185780,
        "base_atk": 5410,
        "p_def": 946,
        "m_def": 507,
        # Secondary stats absent or 0 in OCR
        "demi_human_dmg": 0.0,
        "medium_dmg": 0.0,
    }

    scanned = build_scanned_profile_data(
        ocr_result,
        existing=existing,
        sheet_data=sheet_data,
        app_mem={"ign": "t0pGunner"},
    )

    assert scanned["demi_human_dmg"] == 25.04
    assert scanned["medium_dmg"] == 20.16
    assert scanned["medium_reduction"] == 7.99
    assert scanned["mdmg_reduction"] == 35.75


def test_build_profile_embed_falls_back_to_sheet_data_when_gear_rating_is_zero():
    """If profile_data has gear_rating <= 0, embed builder falls back to sheet_data."""
    mock_user = MagicMock(spec=discord.User)
    mock_user.id = 358646071129276429
    mock_user.display_name = "t0pGunner"
    mock_user.display_avatar = None
    mock_user.avatar = None

    profile_data = {
        "ign": "t0pGunner",
        "class": "Bard",
        "gear_rating": 0,
        "hp": 185780,
    }
    sheet_data = {
        "ign": "t0pGunner",
        "class": "Bard",
        "gear_rating": 68366,
    }

    with patch("database.get_member_activity", return_value={}):
        embed = build_profile_embed(
            target=mock_user,
            guild_id=1313387745241989181,
            profile_data=profile_data,
            sheet_data=sheet_data
        )

    # Description should contain the resolved gear rating
    assert "68,366" in embed.description


@pytest.mark.anyio
async def test_stat_edit_modal_on_sticky_message_does_not_edit_sticky():
    """When StatEditModal is submitted from sticky tutorial message, respond ephemeral and never edit sticky."""
    interaction = create_mock_interaction()
    interaction.channel_id = 1562141810204082348
    sticky_msg = MagicMock(spec=discord.Message)
    sticky_msg.id = 1566523822968934413
    interaction.message = sticky_msg
    interaction.response.edit_message = AsyncMock()
    interaction.response.send_message = AsyncMock()

    modal = StatEditModal(
        user_id=12345,
        guild_id=1313387745241989181,
        current_profile={"ign": "TestHero", "class": "Lord Knight", "hp": 50000},
        sheet_data={},
        parent_view=None  # Opened from persistent sticky button
    )

    with patch("database.get_setting", return_value="1566523822968934413"), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile"), \
         patch("services.sheets.get_sheet_mapping_members", return_value={}), \
         patch("services.sheets.update_sheet_member_stats", return_value=True), \
         patch("database.get_member_activity", return_value={}):

        await modal.on_submit(interaction)

        # Must NOT edit the sticky message
        interaction.response.edit_message.assert_not_called()
        # Must respond ephemerally to user
        interaction.response.send_message.assert_called_once()
        call_kwargs = interaction.response.send_message.call_args[1]
        assert call_kwargs.get("ephemeral") is True


@pytest.mark.anyio
async def test_gear_edit_modal_on_sticky_message_does_not_edit_sticky():
    """When GearEditModal is submitted from sticky tutorial message, respond ephemeral and never edit sticky."""
    interaction = create_mock_interaction()
    interaction.channel_id = 1562141810204082348
    sticky_msg = MagicMock(spec=discord.Message)
    sticky_msg.id = 1566523822968934413
    interaction.message = sticky_msg
    interaction.response.edit_message = AsyncMock()
    interaction.response.send_message = AsyncMock()

    target_user = MagicMock(spec=discord.User)
    modal = GearEditModal(
        user_id=12345,
        guild_id=1313387745241989181,
        current_profile={"ign": "TestHero", "gear_rating": 60000},
        target_user=target_user,
        sheet_data={},
        parent_view=None
    )

    with patch("database.get_setting", return_value="1566523822968934413"), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile"), \
         patch("services.sheets.update_sheet_member_stats", return_value=True), \
         patch("database.get_member_activity", return_value={}):

        await modal.on_submit(interaction)

        interaction.response.edit_message.assert_not_called()
        interaction.response.send_message.assert_called_once()
        assert interaction.response.send_message.call_args[1].get("ephemeral") is True


@pytest.mark.anyio
async def test_build_edit_modal_on_sticky_message_does_not_edit_sticky():
    """When BuildEditModal is submitted from sticky tutorial message, respond ephemeral and never edit sticky."""
    interaction = create_mock_interaction()
    interaction.channel_id = 1562141810204082348
    sticky_msg = MagicMock(spec=discord.Message)
    sticky_msg.id = 1566523822968934413
    interaction.message = sticky_msg
    interaction.response.edit_message = AsyncMock()
    interaction.response.send_message = AsyncMock()

    target_user = MagicMock(spec=discord.User)
    modal = BuildEditModal(
        user_id=12345,
        guild_id=1313387745241989181,
        current_build="LOV / Meteor",
        target_user=target_user,
        current_profile={"ign": "TestHero"},
        sheet_data={},
        parent_view=None
    )

    with patch("database.get_setting", return_value="1566523822968934413"), \
         patch("database.get_member_by_user_id", return_value={"ign": "TestHero"}), \
         patch("database.get_member_ign_map", return_value={}), \
         patch("database.save_member_profile"), \
         patch("services.sheets.update_sheet_member_build", return_value=True), \
         patch("database.get_member_activity", return_value={}):

        await modal.on_submit(interaction)

        interaction.response.edit_message.assert_not_called()
        interaction.response.send_message.assert_called_once()
        assert interaction.response.send_message.call_args[1].get("ephemeral") is True


@pytest.mark.anyio
async def test_repost_sticky_tutorial_detects_corrupted_embed_and_forces_repost(cog):
    """When old sticky message exists and is last_message_id, but embed title is corrupted, force repost."""
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = 1562141810204082348
    channel.last_message_id = 1566523822968934413

    # Corrupted message: title is member character card instead of Tutorial Guide
    corrupted_embed = discord.Embed(title="Bard  •  t0pGunner")
    corrupted_msg = MagicMock(spec=discord.Message)
    corrupted_msg.id = 1566523822968934413
    corrupted_msg.embeds = [corrupted_embed]
    corrupted_msg.delete = AsyncMock()

    channel.fetch_message = AsyncMock(return_value=corrupted_msg)
    channel.purge = AsyncMock(return_value=[])
    new_sticky = MagicMock(spec=discord.Message)
    new_sticky.id = 999999999999999999
    channel.send = AsyncMock(return_value=new_sticky)

    with patch.object(cog, "is_stat_check_channel", return_value=True), \
         patch("database.get_setting", return_value="1566523822968934413"), \
         patch("database.set_setting") as mock_set_setting:

        await cog.repost_sticky_tutorial(channel, force=False)

        # Channel purge should have been called because is_valid_tutorial was False!
        channel.purge.assert_called_once()
        channel.send.assert_called_once()
        mock_set_setting.assert_called_with("sticky_tutorial_msg_1562141810204082348", "999999999999999999")



