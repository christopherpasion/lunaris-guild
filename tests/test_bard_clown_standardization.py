import pytest
import cogs.lunaris_onboarding as lo
import cogs.attendance as att
import services.sheets as sheets_service
import services.supabase_service as supabase_service

def test_discord_onboarding_classes_standardized_to_bard():
    # 1. RONW_CLASSES must contain "Bard" and NOT "Clown"
    assert "Bard" in lo.RONW_CLASSES
    assert "Clown" not in lo.RONW_CLASSES
    assert len(lo.RONW_CLASSES) == 15

    # 2. ROMC_CLASSES contains "Bard"
    assert "Bard" in lo.ROMC_CLASSES
    assert "Clown" not in lo.ROMC_CLASSES

    # 3. Emojis resolve for both canonical "Bard" and legacy "Clown"
    pe_bard = lo.get_class_partial_emoji("Bard")
    pe_clown = lo.get_class_partial_emoji("Clown")
    assert pe_bard is not None
    assert pe_clown is not None
    assert pe_bard.id == 1556167026752618496
    assert pe_clown.id == 1556167026752618496
    assert pe_bard.name == "bard"
    assert pe_clown.name == "bard"

def test_supabase_service_normalizes_clown_to_bard():
    assert supabase_service.normalize_class("Bard") == "Bard"
    assert supabase_service.normalize_class("bard") == "Bard"
    assert supabase_service.normalize_class("Clown") == "Bard"
    assert supabase_service.normalize_class("clown") == "Bard"
    assert supabase_service.normalize_class("CLOWN") == "Bard"

    # Other classes must remain unchanged
    assert supabase_service.normalize_class("Lord Knight") == "Lord Knight"
    assert supabase_service.normalize_class("High Wizard") == "High Wizard"
    assert supabase_service.normalize_class("Paladin") == "Paladin"
    assert supabase_service.normalize_class("Sniper") == "Sniper"
    assert supabase_service.normalize_class("Dancer") == "Dancer"

def test_sheets_service_normalizes_clown_to_bard():
    assert sheets_service._canonicalize_sheet_class("Bard") == "Bard"
    assert sheets_service._canonicalize_sheet_class("bard") == "Bard"
    assert sheets_service._canonicalize_sheet_class("Clown") == "Bard"
    assert sheets_service._canonicalize_sheet_class("clown") == "Bard"

    # Other classes remain unchanged
    assert sheets_service._canonicalize_sheet_class("Sniper") == "Sniper"
    assert sheets_service._canonicalize_sheet_class("Dancer") == "Dancer"

def test_attendance_normalizes_clown_to_bard():
    assert att.CLASS_ROLE_MAPPING.get("clown") == "Bard"
    assert att.CLASS_ROLE_MAPPING.get("bard") == "Bard"
    assert att.VALID_GAME_CLASSES.get("clown") == "Bard"
    assert att.VALID_GAME_CLASSES.get("bard") == "Bard"
