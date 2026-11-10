import os
import sys
import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from services.readiness_engine import (
    evaluate_guild_readiness,
    resolve_role,
    parse_num,
    parse_pct,
    parse_enh_levels,
    parse_named_armor_enh,
    load_guidelines_benchmarks,
    DEFAULT_DPS_BENCHMARKS,
    STANDARDS,
    is_explicit_zero_stat,
    resolve_stat_with_zero_precedence,
)

def test_resolve_role():
    assert resolve_role("High Priest", "", "") == "PRIEST"
    assert resolve_role("Paladin", "", "") == "TANK"
    assert resolve_role("Paladin", "DPS", "DPS") == "TANK" # Paladins remain front-line tanks in GvG
    assert resolve_role("Lord Knight", "", "", atk_val=2100) == "TANK"
    assert resolve_role("Lord Knight", "", "", atk_val=3025) == "DPS" # High ATK LK evaluated as DPS
    assert resolve_role("Lord Knight", "DPS", "") == "DPS"
    assert resolve_role("Sniper", "", "DPS") == "DPS"
    assert resolve_role("Assassin X", "", "") == "DPS"
    assert resolve_role("High Wizard", "", "") == "DPS"
    assert resolve_role("Professor", "util", "UTIL") == "UTILITY"

def test_parse_num():
    assert parse_num("112,761") == 112761.0
    assert parse_num("76.5k") == 76.5
    assert parse_num("36.14%") == 36.14
    assert parse_num("N/A") is None
    assert parse_num("0") is None
    assert parse_num("-") is None



def test_zero_stat_precedence_b06_f17():
    """
    B06-F17 / B22-F03: Verify that an explicit '0' or 0 in the authoritative Google Sheet
    takes precedence as a real zero stat and does NOT fall back to stale OCR values.
    """
    # parse_num returns None for "0" (treating it as missing/empty in numeric base stat extraction)
    assert parse_num("0") is None

    # is_explicit_zero_stat correctly identifies intentional zero entries
    assert is_explicit_zero_stat("0") is True
    assert is_explicit_zero_stat("0.0") is True
    assert is_explicit_zero_stat("0%") is True
    assert is_explicit_zero_stat(0) is True
    assert is_explicit_zero_stat("N/A") is False
    assert is_explicit_zero_stat("-") is False
    assert is_explicit_zero_stat(None) is False

    # resolve_stat_with_zero_precedence respects explicit sheet zero over OCR fallback
    val, source = resolve_stat_with_zero_precedence("0", "5000")
    assert val == 0.0
    assert source == "sheet_zero"

    # Sheet positive number takes precedence
    val2, source2 = resolve_stat_with_zero_precedence("4200", "5000")
    assert val2 == 4200.0
    assert source2 == "sheet"

    # Missing sheet falls back to OCR
    val3, source3 = resolve_stat_with_zero_precedence("N/A", "5000")
    assert val3 == 5000.0
    assert source3 == "ocr"

def test_parse_pct():
    assert parse_pct("25%") == 25.0
    assert parse_pct("15.5%") == 15.5
    assert parse_pct("0.0%") == 0.0
    assert parse_pct("0%") == 0.0
    assert parse_pct("0") == 0.0
    assert parse_pct(0) == 0.0
    assert parse_pct("N/A") is None
    assert parse_pct("-") is None
    assert parse_pct(None) is None

def test_load_guidelines_benchmarks():
    defaults = load_guidelines_benchmarks(None)
    assert defaults["demi_human_dmg"] == 25.0
    assert defaults["medium_dmg"] == 15.0
    assert defaults["dmg_bonus"] == 50.0
    assert defaults["atk_matk_percent"] == 25.0
    assert defaults["reduction_druid"] == 5.0
    assert defaults["reduction_merchant"] == 5.0
    assert defaults["reduction_mage"] == 5.0
    assert defaults["pdmg_reduction"] == 10.0
    assert defaults["mdmg_reduction"] == 10.0
    assert defaults["medium_reduction"] == 5.0
    assert defaults["demi_human_reduction"] == 5.0

def test_load_guidelines_benchmarks_horizontal_mock():
    class MockWorksheet:
        def get(self, range_name):
            if range_name in ("AA2:AP3", "T13:AD14"):
                return [
                    ["P.DMG%/MDMG BONUS%", "ATK%/MATK%", "DEMI HUMAN DMG %", "MEDIUM DMG %", "DMG RED DRUID %", "DMG RED MERCH %", "DMG RED MAGE %", "PDMG RED %", "MDMG RED %", "MEDIUM RED %", "D.HUMAN RED %"],
                    ["55%", "30%", "28%", "18%", "8%", "7%", "6%", "12%", "11%", "6%", "5%"]
                ]
            return []

    class MockSpreadsheet:
        def worksheet(self, title):
            return MockWorksheet()

    benchmarks = load_guidelines_benchmarks(MockSpreadsheet())
    assert benchmarks["dmg_bonus"] == 55.0
    assert benchmarks["atk_matk_percent"] == 30.0
    assert benchmarks["demi_human_dmg"] == 28.0
    assert benchmarks["medium_dmg"] == 18.0
    assert benchmarks["reduction_druid"] == 8.0
    assert benchmarks["reduction_merchant"] == 7.0
    assert benchmarks["reduction_mage"] == 6.0
    assert benchmarks["pdmg_reduction"] == 12.0
    assert benchmarks["mdmg_reduction"] == 11.0
    assert benchmarks["medium_reduction"] == 6.0
    assert benchmarks["demi_human_reduction"] == 5.0

def test_parse_enh_levels():
    assert parse_enh_levels("60") == [60]
    assert parse_enh_levels("50 / 49 / 46") == [50, 49, 46]
    assert parse_enh_levels("60, 60") == [60, 60]
    assert parse_enh_levels("N/A") == []

def test_parse_named_armor_enh():
    named = "Armor: 55, Cape: 50, Shoes: 52"
    res = parse_named_armor_enh(named)
    assert res["clothes"] == 55
    assert res["cape"] == 50
    assert res["shoes"] == 52

    positional = "55 / 50 / 52"
    res2 = parse_named_armor_enh(positional)
    assert res2["clothes"] == 55
    assert res2["cape"] == 50
    assert res2["shoes"] == 52

def test_readiness_engine_live_evaluation(tmp_path, monkeypatch):
    from unittest.mock import patch
    import services.readiness_engine as re_mod
    # B22-F03: Never overwrite production data/guild_readiness_cache.json during testing
    monkeypatch.setattr(re_mod, 'CACHE_FILE', str(tmp_path / 'guild_readiness_cache.json'))

    def _mock_fetch_raw_data():
        db_rows = []
        gl_map = {}
        for i in range(150):
            ign = f"Player_{i+1}"
            is_elite = i < 60
            div = "Elite" if is_elite else "Sub"
            is_dps = (i < 35) or (60 <= i < 112)
            cls = "Sniper" if is_dps else "High Priest"
            role = "DPS" if is_dps else "Utility"
            db_rows.append({
                "IGN": ign,
                "CLASS": cls,
                "ROLE": role,
                "PILOT": ign,
                "GEAR RATING": "8000",
                "HP": "100000" if is_dps else "140000",
                "BASE ATK": "4000" if is_dps else "1200",
                "BASE MATK": "1000" if is_dps else "3000",
                "DEF": "650" if is_dps else "850",
                "MDEF": "450" if is_dps else "550",
                "Enhancement Weapon": "70",
                "Enhancement Armor": "60 / 60 / 60",
                "Enhancement Accessories": "70 / 70",
                "DEMI HUMAN DMG %": "25%",
                "MEDIUM DMG %": "15%",
                "PDMG BONUS": "50%",
                "MDMG BONUS": "10%",
                "DEMI HUMAN REDUCTION %": "5%",
                "MEDIUM REDUCTION %": "5%",
                "PDMG REDUCTION": "10%",
                "MDMG REDUCTION": "10%",
                "DRUID REDUCTION": "5%",
                "MERCHANT REDUCTION": "5%",
                "MAGE REDUCTION": "5%",
            })
            gl_map[ign.lower()] = {"party": f"{div} P{i//6+1}", "division": div}

        benchmarks = {
            "demi_human_dmg": 25.0,
            "medium_dmg": 15.0,
            "dmg_bonus": 50.0,
            "atk_matk_percent": 25.0,
            "reduction_druid": 5.0,
            "reduction_merchant": 5.0,
            "reduction_mage": 5.0,
            "pdmg_reduction": 10.0,
            "mdmg_reduction": 10.0,
            "medium_reduction": 5.0,
            "demi_human_reduction": 5.0,
        }
        return db_rows, gl_map, {}, {}, [], benchmarks

    with patch.object(re_mod, "fetch_raw_data", side_effect=_mock_fetch_raw_data):
        data = evaluate_guild_readiness(force_refresh=True)
    assert "summary" in data
    assert "members" in data
    assert "benchmarks" in data

    
    summary = data["summary"]
    assert "benchmarks" in summary
    assert summary["total_roster"] == 150
    assert summary["elite_count"] + summary["sub_count"] + summary["bench_count"] == summary["total_roster"]
    assert summary["elite_count"] <= 60
    assert summary["sub_count"] <= 90
    assert summary["bench_count"] >= 0
    assert summary["dps_count"] + summary["utility_count"] == 150
    assert summary["dps_count"] > 0
    assert summary["utility_count"] > 0
    assert summary["on_red_count"] >= 0
    assert summary["incomplete_count"] >= 0
    assert summary["not_updated_count"] >= 0
    assert summary["ready_count"] >= 0
    
    # Ensure every member has required frontend fields
    for m in data["members"]:
        assert "ign" in m
        assert "class" in m
        assert "division" in m
        assert "status" in m
        assert m["status"] in ("FAIL", "INCOMPLETE", "NOT_UPDATED", "READY")
        assert m["role"] in ("DPS", "Utility")
        assert m["role_category"] in ("DPS", "Utility")
        assert "target_hp" in m
        assert "failures" in m
        assert "reminder_message" in m
        assert "is_magic" in m
        assert "is_hybrid" in m
        assert isinstance(m["is_magic"], bool)
        assert isinstance(m["is_hybrid"], bool)
        
        # Verify secondary combat metric targets exist on all members
        assert "target_demi_human_dmg" in m
        assert "target_medium_dmg" in m
        assert "target_dmg_bonus" in m
        assert "target_atk_pct" in m
        assert "target_pdmg_reduction" in m
        assert "target_mdmg_reduction" in m
        assert "target_medium_reduction" in m
        assert "target_demi_human_reduction" in m
