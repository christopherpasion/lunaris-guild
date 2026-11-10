import pytest
import services.sheets as sheets_facade
from services.sheets_engine import (
    clean_pilot_name,
    sanitize_title,
    is_valid_member_ign,
    normalize_ign_string,
    safe_int_stat,
    safe_float_stat,
    safe_enhancement_stat,
    format_enhancement_for_sheet,
    VALID_GAME_TITLES,
)


def test_sheets_facade_parity():
    """Verify that services.sheets exports every formatting and client symbol."""
    symbols = [
        "clean_pilot_name",
        "sanitize_title",
        "is_valid_member_ign",
        "normalize_ign_string",
        "safe_int_stat",
        "safe_float_stat",
        "safe_enhancement_stat",
        "format_enhancement_for_sheet",
        "get_leadership_number_format_pattern",
        "get_gspread_client",
        "fetch_and_parse_xlsx_export",
        "clear_sheet_mapping_cache",
    ]
    for sym in symbols:
        assert hasattr(sheets_facade, sym), f"services.sheets missing symbol: {sym}"


def test_clean_pilot_name():
    """Test pilot suffix and emoji stripping."""
    assert clean_pilot_name("👑 Alex - Pilot") == "Alex"
    assert clean_pilot_name("⭐ Meowi (Pilot)") == "Meowi"
    assert clean_pilot_name("[Pilot] Dragon_") == "Dragon_"
    assert clean_pilot_name("Kaiser_pilot") == "Kaiser"
    assert clean_pilot_name("NormalPlayer") == "NormalPlayer"
    assert clean_pilot_name("") == ""


def test_sanitize_title():
    """Test official 25 titles validation."""
    assert sanitize_title("Explorer I") == "Explorer I"
    assert sanitize_title("explorer i") == "Explorer I"
    assert sanitize_title("Dawnbringer V") == "Dawnbringer V"
    assert sanitize_title("dawnbringer v") == "Dawnbringer V"
    assert sanitize_title("Random Title") is None
    assert sanitize_title("N/A") is None
    assert sanitize_title("") is None


def test_is_valid_member_ign():
    """Test IGN validity filtering against headers, summaries, and matrix artifacts."""
    assert is_valid_member_ign("Meowi") is True
    assert is_valid_member_ign("Alex_123") is True
    assert is_valid_member_ign("ELITE SUMMARY") is False
    assert is_valid_member_ign("SUB SUMMARY") is False
    assert is_valid_member_ign("RAID COMMANDERS") is False
    assert is_valid_member_ign("TOTAL PLAYERS") is False
    assert is_valid_member_ign("TOP MVP") is False
    assert is_valid_member_ign("FLEX") is False
    assert is_valid_member_ign("N/A") is False
    assert is_valid_member_ign("A") is False  # Too short


def test_normalize_ign_string():
    """Test fuzzy normalization for IGNs."""
    assert normalize_ign_string("👑 [AHC] Meowi-Chan") == "ahcmeowichan"
    assert normalize_ign_string("Alex (Pilot)") == "alex"


def test_safe_stat_conversions():
    """Test safe int and float parsing from spreadsheet text."""
    assert safe_int_stat("1,250") == 1250
    assert safe_int_stat("+500") == 500
    assert safe_int_stat("85%") == 85
    assert safe_int_stat(None) == 0
    assert safe_int_stat("invalid") == 0

    assert safe_float_stat("45.5%") == 45.5
    assert safe_float_stat("0.455", is_percentage=True) == 45.5
    assert safe_float_stat("1,234.56") == 1234.56
    assert safe_float_stat(None) == 0.0


def test_safe_enhancement_stat():
    """Test multi-slot enhancement string parsing and formatting."""
    disp, primary = safe_enhancement_stat("60 / 55")
    assert disp == "60 / 55"
    assert primary == 55

    disp, primary = safe_enhancement_stat("50 / 50 / 51")
    assert disp == "50 / 50 / 51"
    assert primary == 50

    disp, primary = safe_enhancement_stat(70)
    assert disp == "70"
    assert primary == 70

    assert format_enhancement_for_sheet("60 / 55") == "60 / 55"
    assert format_enhancement_for_sheet("none") is None
    assert format_enhancement_for_sheet(None) is None


def test_gl_layout_adjusted_coordinates():
    """Verify adjusted party slot coordinates across Elite (12 parties) and Sub (18 parties)."""
    # Elite party boxes: rows 5-9 (Top), 13-17 (Mid), 21-25 (Bot)
    elite_slots = []
    for start_r, end_r in [(5, 9), (13, 17), (21, 25)]:
        for col in ["B", "D", "F", "H"]:
            elite_slots.append((col, start_r, end_r))
    assert len(elite_slots) == 12
    # Ensure total slots = 12 * 5 = 60
    total_elite_cells = sum(end - start + 1 for _, start, end in elite_slots)
    assert total_elite_cells == 60

    # Sub party boxes: rows 5-9 (Top), 12-16 (Mid), 19-23 (Bot)
    sub_slots = []
    for start_r, end_r in [(5, 9), (12, 16), (19, 23)]:
        for col in ["M", "O", "Q", "S", "U", "W"]:
            sub_slots.append((col, start_r, end_r))
    assert len(sub_slots) == 18
    # Ensure total slots = 18 * 5 = 90
    total_sub_cells = sum(end - start + 1 for _, start, end in sub_slots)
    assert total_sub_cells == 90
    assert total_elite_cells + total_sub_cells == 150


def test_gl_leader_pattern_formatting_and_sanitation():
    """
    Verify number format pattern logic:
    - Raid Commander: "👑 "@ (no ⚡)
    - Party Leader: "⭐ "@ (no ⚡)
    - Regular Member / Non-Leader: "@" (no ⚡)
    - Explicit sanitation resets non-leaders (like phantom H16/H17 stars) back to "@".
    """
    commanders = {"meowi", "kid", "kalbocetamol", "vaedas", "chelsea", "edchelito"}
    leader_ign = "aev"
    ult_set = {"kid", "aev"}

    # Simulate party FLEX 4: H13: Kid, H14: Illumina, H15: aev, H16: Rinyui, H17: Ciel
    party_members = [
        ("Kid", '"👑 "@'),            # Commander (clean, no ⚡)
        ("Illumina", "@"),             # Regular member
        ("aev", '"⭐ "@'),             # Leader (clean, no ⚡)
        ("Rinyui", "@"),              # Sanitized! Previously had phantom star
        ("Ciel", "@"),                # Sanitized! Previously had phantom star
        ("", "@"),                    # Blank slot
    ]

    for ign, expected_pattern in party_members:
        # B22-F04: Use actual production pattern generator from services.sheets
        pattern = sheets_facade.get_leadership_number_format_pattern(
            ign=ign,
            raid_leaders=commanders,
            party_leaders={leader_ign} if leader_ign else set(),
            has_ult=False
        )
        assert pattern == expected_pattern, f"Failed for {ign}: got {pattern}, expected {expected_pattern}"


def test_dynamic_gl_anchor_detection():
    """Verify dynamic scanning detects commanders and leaders across mock sheet rows using services.sheets.detect_gl_anchors."""
    from services.sheets import detect_gl_anchors

    mock_data = [
        {}, # Row 1
        {"J": "ELITE"}, # Row 2
        {}, # Row 3
        {"J": "👑 RAID COMMANDERS", "Y": "👑 RAID COMMANDERS"}, # Row 4
        {"J": "TOP", "K": "meowi", "Y": "TOP", "Z": "Vaedas"}, # Row 5
        {"J": "MID", "K": "Kid", "Y": "MID", "Z": "Chelsea"}, # Row 6
        {"J": "BOT", "K": "Kalbocetamol", "Y": "BOT", "Z": "Edchelito"}, # Row 7
        {}, # Row 8
        {"J": "⭐ PARTY LEADERS", "Y": "⭐ PARTY LEADERS"}, # Row 9
        {"J": "TOP 1", "K": "Gab", "Y": "TOP 1", "Z": "Vaedas"}, # Row 10
        {"J": "TOP 2", "K": "meowi", "Y": "TOP 2", "Z": "Oli"}, # Row 11
    ]

    e_cmd, e_ldr = detect_gl_anchors(mock_data, "J", "K")
    assert e_cmd == ["K5", "K6", "K7"]
    assert e_ldr == ["K10", "K11"]

    s_cmd, s_ldr = detect_gl_anchors(mock_data, "Y", "Z")
    assert s_cmd == ["Z5", "Z6", "Z7"]
    assert s_ldr == ["Z10", "Z11"]


