"""
Regression tests for TASK-P1-07 Steps 1.7B, 1.7C, and 1.7D:
- Step 1.7B: B06-F05, B06-F06, B45-F02
- Step 1.7C: B06-F08, B06-F09, B06-F10, B06-F11, B06-F12, B06-F13, B06-F14, B06-F15
- Step 1.7D: B06-F16, B06-F17, B06-F18, B06-F19, B67-F03, B67-F04
"""

import datetime
import json
from unittest.mock import MagicMock, patch


def _make_urlopen_mock(payload_dict: dict):
    body = json.dumps({
        "candidates": [
            {"content": {"parts": [{"text": json.dumps(payload_dict)}]}}
        ]
    }).encode("utf-8")
    cm = MagicMock()
    cm.__enter__.return_value.read.return_value = body
    return cm


# ---------------------------------------------------------------------------
# Step 1.7B: AI Vision Stat Extraction & Slot Normalization (B06-F05, B06-F06, B45-F02)
# ---------------------------------------------------------------------------

def test_b06_f05_ai_vision_accepts_mdef_or_percentage_only_and_rejects_all_zero():
    """B06-F05: MDEF-only and percentage-only valid scans are accepted; all-zero scans are rejected."""
    import services.ai_vision as ai_vision

    # 1. MDEF-only scan -> accepted
    mdef_payload = {
        "mdef": 450,
        "base_atk": 0,
        "base_matk": 0,
        "def": 0,
        "hp": 0,
    }
    with patch("config.get_gemini_api_keys", return_value=["fake-key"]), \
         patch("urllib.request.urlopen", return_value=_make_urlopen_mock(mdef_payload)):
        res = ai_vision.analyze_character_screenshots([b"fake-bytes"])
        assert res["success"] is True
        assert res["mdef"] == 450

    # 2. Percentage-only / secondary modifier scan -> accepted
    pct_payload = {
        "base_atk": 0,
        "base_matk": 0,
        "def": 0,
        "mdef": 0,
        "hp": 0,
        "pdmg_reduction": 35.5,
        "patk_percent": 18.2,
    }
    with patch("config.get_gemini_api_keys", return_value=["fake-key"]), \
         patch("urllib.request.urlopen", return_value=_make_urlopen_mock(pct_payload)):
        res_pct = ai_vision.analyze_character_screenshots([b"fake-bytes"])
        assert res_pct["success"] is True
        assert res_pct["pdmg_reduction"] == 35.5
        assert res_pct["patk_percent"] == 18.2
        assert res_pct["atk_percent"] == 18.2

    # 3. All-zero scan -> rejected (success=False)
    zero_payload = {
        "base_atk": 0,
        "base_matk": 0,
        "def": 0,
        "mdef": 0,
        "hp": 0,
    }
    with patch("config.get_gemini_api_keys", return_value=["fake-key"]), \
         patch("urllib.request.urlopen", return_value=_make_urlopen_mock(zero_payload)):
        res_zero = ai_vision.analyze_character_screenshots([b"fake-bytes"])
        assert res_zero["success"] is False


def test_b06_f06_patk_percent_canonical_and_hybrid_preservation():
    """B06-F06: AI Vision emits both patk_percent and atk_percent, and hybrid code preserves patk_percent."""
    import services.ai_vision as ai_vision

    payload = {
        "class": "Lord Knight",
        "base_atk": 8000,
        "base_matk": 9500,
        "atk_percent": 24.5,
        "matk_percent": 31.0,
    }
    with patch("config.get_gemini_api_keys", return_value=["fake-key"]), \
         patch("urllib.request.urlopen", return_value=_make_urlopen_mock(payload)):
        res = ai_vision.analyze_character_screenshots([b"fake-bytes"], known_class="Lord Knight")
        assert res["success"] is True
        assert res["patk_percent"] == 24.5
        assert res["atk_percent"] == 24.5
        assert res["matk_percent"] == 31.0

    with open("cogs/profile.py", "r", encoding="utf-8") as f:
        profile_src = f.read()
    assert 'result.get("patk_percent") or result.get("atk_percent")' in profile_src

    with open("services/supabase_service.py", "r", encoding="utf-8") as f:
        supa_src = f.read()
    assert 'data.get("patk_percent")' in supa_src


# ---------------------------------------------------------------------------
# Step 1.7C: Attendance OCR, LOA Parser & Auction Parser (B06-F08..B06-F15)
# ---------------------------------------------------------------------------

def test_b06_f08_f09_f10_attendance_ocr_cross_reference():
    """B06-F08, B06-F09, B06-F10: Stored ABSENT stays Absent, Unicode keys preserved, empty scan blocked."""
    import services.attendance_ocr as attendance_ocr

    roster_col = ["IGN", "Alice", "Bob", "天使kid", "exe", "___", "Charlie"]
    mock_ws = MagicMock()
    mock_ws.col_values.return_value = roster_col
    mock_sh = MagicMock()
    mock_sh.worksheet.return_value = mock_ws
    mock_gc = MagicMock()
    mock_gc.open_by_key.return_value = mock_sh

    loa_map = {
        "Alice": {"ign": "Alice", "status": "ABSENT", "affected_events": "ALL", "notes": "Marked AWOL"},
        "Bob": {"ign": "Bob", "status": "EXCUSED", "affected_events": "ALL", "notes": "Family trip"},
        "Charlie": {"ign": "Charlie", "status": "UNKNOWN_STATUS", "affected_events": "ALL", "notes": "Mystery"},
    }

    with patch.object(attendance_ocr, "get_gspread_client", return_value=mock_gc), \
         patch.object(attendance_ocr.database, "execute_query", return_value=[]), \
         patch.object(attendance_ocr.database, "get_member_loa", side_effect=lambda ign, d, ev: loa_map.get(ign)), \
         patch("services.gl_absent_sync.sync_sheet_attendance_to_db", return_value=None):
        # 1. Empty scan must NOT default everyone to Present (B06-F10)
        empty_res = attendance_ocr.cross_reference_attendance([], "2026-10-29", "GUILD_LEAGUE")
        assert empty_res["scan_empty"] is True
        assert empty_res["requires_review"] is True
        assert empty_res["defaulted_present_count"] == 0
        assert empty_res["member_statuses"]["Alice"] == "Absent"  # B06-F08: ABSENT never becomes Excused
        assert empty_res["member_statuses"]["Bob"] == "Excused"
        assert empty_res["present_list"] == []

        # 2. Non-empty scan: Unicode names distinguished & colliding scan flagged (B06-F09)
        scanned = [
            {"ign": "天使kid", "is_offline": True, "status_text": "Offline 2h"},
            {"ign": "ヨメヨ", "is_offline": False, "status_text": "Online"},  # alias -> exe
            {"ign": "Charlie", "is_offline": True, "status_text": "Offline 1h"},
            {"ign": "Charlie!", "is_offline": False, "status_text": "Online"},  # compact collision on "charlie"
        ]
        res = attendance_ocr.cross_reference_attendance(scanned, "2026-10-29", "GUILD_LEAGUE")
        assert res["member_statuses"]["Alice"] == "Absent"
        assert res["member_statuses"]["天使kid"] == "Absent"
        assert res["member_statuses"]["exe"] == "Present"
        assert res["member_statuses"]["___"] == "Present"
        assert "Charlie" not in res["member_statuses"]  # Ambiguous scan is excluded from Present
        assert res["requires_review"] is True
        assert "Charlie" in res["ambiguous_scans"]


def test_b06_f11_sync_attendance_to_sheet_clears_notes_and_uses_ws_id():
    """B06-F11: sync_attendance_to_sheet emits empty note '' for rows without notes and uses ws.id."""
    import services.attendance_ocr as attendance_ocr

    mock_ws = MagicMock()
    mock_ws.id = 987654
    mock_ws.row_values.return_value = ["IGN", "Class", "2026-10-29"]
    mock_ws.col_values.return_value = ["IGN", "Alice", "Bob"]
    mock_sh = MagicMock()
    mock_sh.worksheet.return_value = mock_ws
    mock_gc = MagicMock()
    mock_gc.open_by_key.return_value = mock_sh

    member_statuses = {"Alice": "Present", "Bob": "Excused"}
    member_notes = {"Bob": "Doctor appointment"}

    with patch.object(attendance_ocr, "get_gspread_client", return_value=mock_gc), \
         patch("services.gl_absent_sync.sync_gl_roster_tables", return_value=None):
        res = attendance_ocr.sync_attendance_to_sheet("2026-10-29", member_statuses, member_notes)
        assert res["success"] is True
        assert res["updated_rows"] == 2
        mock_ws.batch_update.assert_called_once()
        mock_sh.batch_update.assert_called_once()
        note_reqs = mock_sh.batch_update.call_args[0][0]["requests"]
        assert len(note_reqs) == 2
        # Verify dynamic sheetId from ws.id (987654) and that Alice's note is cleared ("")
        by_row = {r["updateCells"]["range"]["startRowIndex"]: r for r in note_reqs}
        assert by_row[1]["updateCells"]["range"]["sheetId"] == 987654
        assert by_row[1]["updateCells"]["rows"][0]["values"][0]["note"] == ""
        assert by_row[2]["updateCells"]["rows"][0]["values"][0]["note"] == "Doctor appointment"


def test_b06_f12_loa_parser_dates_and_reconciliation():
    """B06-F12: resolve_target_dates_utc7 handles explicit dates, multi-weekdays, and next-week modifiers."""
    from services.loa_parser import resolve_target_dates_utc7

    now = datetime.datetime(2026, 10, 26, 12, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=7)))  # Monday
    # Multiple weekdays in same message: Tuesday (Oct 27) and Thursday (Oct 29)
    dates_multi = resolve_target_dates_utc7("I will miss Tuesday and Thursday", current_dt=now)
    assert dates_multi == ["2026-10-27", "2026-10-29"]

    # Next week modifier shifts Monday -> next week's Monday (Nov 2)
    dates_next_wk = resolve_target_dates_utc7("Out next week Monday", current_dt=now)
    assert dates_next_wk == ["2026-11-02"]

    # Explicit calendar date
    dates_explicit = resolve_target_dates_utc7("Cannot attend on Nov 14, 2026", current_dt=now)
    assert dates_explicit == ["2026-11-14"]


def test_b06_f13_loa_parser_fails_closed_and_validates_schema():
    """B06-F13: parse_loa_gemini fails closed on outage and flags schema repair with requires_review."""
    import services.loa_parser as loa_parser

    # 1. Missing API keys -> fail closed
    with patch("config.get_gemini_api_keys", return_value=[]):
        outage_res = loa_parser.parse_loa_gemini("I cannot make WoE tonight")
        assert outage_res["status"] == "NONE"
        assert outage_res["confidence"] == 0.0
        assert outage_res["parser_unavailable"] is True
        assert outage_res["requires_review"] is True

    # 2. LLM disagrees on date + invalid affected_events -> schema repair + requires_review
    llm_payload = {
        "status": "EXCUSED",
        "affected_events": "INVALID_EVENT",
        "target_date_utc7": "2099-01-01",
        "notes": ["non-string-note"],
    }
    with patch("config.get_gemini_api_keys", return_value=["fake-key"]), \
         patch("urllib.request.urlopen", return_value=_make_urlopen_mock(llm_payload)):
        repaired = loa_parser.parse_loa_gemini("I will miss Oct 29, 2026")
        assert repaired["status"] == "EXCUSED"
        assert repaired["affected_events"] == ["ALL"]
        assert repaired["target_date_utc7"] == "2026-10-29"
        assert repaired["target_dates"] == ["2026-10-29"]
        assert repaired["requires_review"] is True
        assert repaired["confidence"] <= 0.65


def test_b06_f14_f15_auction_parser_word_boundaries_tiers_and_morrigane():
    """B06-F14 & B06-F15: Word boundaries for short aliases, unsupported gear tiers rejected, Morrigane monotonic."""
    from services.auction_parser import (
        canonicalize_item_name,
        is_valid_card_canonical,
        parse_auction_post,
    )

    # 1. 'glitter' must NOT match 'gl' -> Goblin Leader Card (B06-F14)
    canon_glitter = canonicalize_item_name("glitter", "Card")
    assert not is_valid_card_canonical(canon_glitter)

    # Exact 'gl' still matches Mirage: Goblin Leader Card
    canon_gl = canonicalize_item_name("gl", "Card")
    assert canon_gl == "Mirage: Goblin Leader Card"
    assert is_valid_card_canonical(canon_gl)

    # 2. Unsupported gear tiers (Level 120, Lvl 60, V) are preserved so validation rejects them (B06-F14)
    res_bad = parse_auction_post("Category: Gear\nItem: Safety Ring Level 120\nQty: 1")
    assert res_bad.is_valid is False

    # 3. Morrigane Set quantity decomposition is monotonically non-decreasing across 1..4 (B06-F15)
    counts = []
    for qty in (1, 2, 3, 4):
        res = parse_auction_post(f"Category: Gear\nItem: Morrigane Set\nQty: {qty}")
        assert res.is_valid is True
        belt = next(i for i in res.items if "Morriganes Belt" in i.canonical_item)
        counts.append(belt.qty)
    assert counts == [1, 1, 3, 4]
    assert all(counts[i] <= counts[i + 1] for i in range(len(counts) - 1))

    # 4. Tier-only relic ': Divine' is rejected (B06-F15)
    res_rel = parse_auction_post("Category: Relic\nItem: : Divine\nQty: 1")
    assert res_rel.is_valid is False


# ---------------------------------------------------------------------------
# Step 1.7D: Readiness Engine & Submission Audit Reports (B06-F16..B06-F19, B67-F03, B67-F04)
# ---------------------------------------------------------------------------

def test_b06_f16_f17_readiness_engine_low_enhancements_and_explicit_zero():
    """B06-F16 & B06-F17: Low enhancement values (<20) and explicit Sheet '0' are preserved accurately."""
    from services.readiness_engine import (
        parse_enh_levels,
        parse_named_armor_enh,
        resolve_stat_with_zero_precedence,
    )

    # B06-F16: "60 / 10 / 60" preserves 10 instead of dropping it
    assert parse_enh_levels("60 / 10 / 60") == [60, 10, 60]
    assert parse_enh_levels("+15 60 / +12 15 / +10 60") == [60, 15, 60]

    named = parse_named_armor_enh("Clothes: 60, Cape: 10")
    assert named["clothes"] == 60
    assert named["cape"] == 10
    assert named["shoes"] is None
    assert named["is_named"] is True

    # B06-F17: Explicit '0' on Sheet overrides stale OCR value (returns (0.0, 'sheet_zero'), not fallback 85.0)
    assert resolve_stat_with_zero_precedence("0", 85.0) == (0.0, "sheet_zero")
    assert resolve_stat_with_zero_precedence("0.0%", 85.0) == (0.0, "sheet_zero")
    # Blank Sheet cell falls back to OCR value
    assert resolve_stat_with_zero_precedence("", 85.0) == (85.0, "ocr")


def test_b06_f18_f19_readiness_engine_shared_gspread_and_resilient_io():
    """B06-F18 & B06-F19: readiness_engine uses get_gspread_client() and atomic cache writes."""
    with open("services/readiness_engine.py", "r", encoding="utf-8") as f:
        src = f.read()
    assert "get_gspread_client()" in src
    assert "os.replace(" in src
    assert "_CACHE_WRITE_LOCK" in src



