import json
import io
import pytest
from unittest.mock import MagicMock, patch
from services import ai_vision
import config


def test_inventory_prompt_contains_screen_definitions():
    """Verify that the system prompt explicitly recognizes both Enhance and Inventory/Gear screens."""
    from services.ai_vision import build_vision_system_prompt
    prompt = build_vision_system_prompt()
    assert "DEDICATED REFINE SCREEN ONLY" in prompt
    assert "ENHANCE & INVENTORY/GEAR SCREENS" in prompt
    assert "DO NOT confuse them with enhancement levels" in prompt


def test_safe_enhancement_stat_formatting():
    from services.sheets import safe_enhancement_stat
    s, num = safe_enhancement_stat("68")
    assert s == "68"
    assert num == 68

    s, num = safe_enhancement_stat("60 / 60")
    assert s == "60 / 60"
    assert num == 60

    s, num = safe_enhancement_stat("60 / 60 / 61")
    assert s == "60 / 60 / 61"
    assert num == 60


def test_vision_prompt_recognizes_aggressive_and_defensive():
    """Verify that the system prompt explicitly extracts Aggressive and Defensive ratings."""
    from services.ai_vision import build_vision_system_prompt
    prompt = build_vision_system_prompt()
    assert "'Aggressive' combat rating integer" in prompt
    assert "'Defensive' combat rating integer" in prompt
    assert '"aggressive":0' in prompt
    assert '"defensive":0' in prompt

    # Verify class hint behavior
    prompt_with_hint = build_vision_system_prompt(known_class="Lord Knight")
    assert "Player class is 'Lord Knight'." in prompt_with_hint
    prompt_no_hint = build_vision_system_prompt()
    assert "Player class is" not in prompt_no_hint


def _make_gemini_mock_response(parsed_data: dict) -> MagicMock:
    """Helper creating a mocked urllib.request.urlopen response for Gemini Vision."""
    response_payload = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": json.dumps(parsed_data)
                        }
                    ]
                }
            }
        ]
    }
    mock_resp = MagicMock()
    mock_resp.read.return_value = json.dumps(response_payload).encode("utf-8")
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None
    return mock_resp


def test_analyze_character_screenshots_behavioral_ratings_504_620(monkeypatch):
    """B23-F03: Behavioral test with mocked Gemini response verifying aggressive=504 and defensive=620."""
    from services.ai_vision import analyze_character_screenshots

    monkeypatch.setattr(config, "get_gemini_api_keys", lambda: ["mock-test-key"])

    sample_ocr_json = {
        "ign": "Valkyrie",
        "class": "Lord Knight",
        "gear_rating": 85000,
        "is_refine_screen": False,
        "enhancement_weapon": "68",
        "enhancement_accessories": "60 / 60",
        "enhancement_armor": "60 / 60 / 61",
        "hp": 250000,
        "base_atk": 6200,
        "base_matk": 0,
        "def": 1500,
        "mdef": 950,
        "pdmg_bonus": 18.5,
        "patk_percent": 12.0,
        "aggressive": 504,
        "defensive": 620
    }

    mock_resp = _make_gemini_mock_response(sample_ocr_json)

    with patch("urllib.request.urlopen", return_value=mock_resp) as mock_urlopen:
        result = analyze_character_screenshots([b"mock_image_bytes"], known_class="Lord Knight")

        assert result["success"] is True
        assert result["ign"] == "Valkyrie"
        assert result["class"] == "Lord Knight"
        assert result["gear_rating"] == 85000
        assert result["aggressive"] == 504
        assert result["defensive"] == 620
        assert result["hp"] == 250000
        assert result["base_atk"] == 6200
        assert result["enhancement_weapon"] == "68"
        assert result["enhancement_accessories"] == "60 / 60"
        assert result["enhancement_armor"] == "60 / 60 / 61"
        mock_urlopen.assert_called_once()


def test_analyze_character_screenshots_missing_or_invalid_fields(monkeypatch):
    """B23-F03: Behavioral test verifying missing fields default safely under production contract."""
    from services.ai_vision import analyze_character_screenshots

    monkeypatch.setattr(config, "get_gemini_api_keys", lambda: ["mock-test-key"])

    sample_sparse_json = {
        "ign": "SparseHero",
        "class": "High Priest",
        "gear_rating": 55000,
        "hp": 150000,
        "base_matk": 3500,
        "def": 800,
        "mdef": 1200,
        "mdmg_bonus": 10.0,
        "matk_percent": 8.0
        # aggressive and defensive omitted
    }

    mock_resp = _make_gemini_mock_response(sample_sparse_json)

    with patch("urllib.request.urlopen", return_value=mock_resp):
        result = analyze_character_screenshots([b"mock_image_bytes"], known_class="High Priest")

        assert result["success"] is True
        assert result["ign"] == "SparseHero"
        assert result["class"] == "High Priest"
        assert result["aggressive"] == 0
        assert result["defensive"] == 0
        assert result["gear_rating"] == 55000


def test_analyze_character_screenshots_api_failure_handled_gracefully(monkeypatch):
    """B23-F03: Verify API error response fails gracefully without raising unhandled exceptions."""
    from services.ai_vision import analyze_character_screenshots
    import urllib.error

    monkeypatch.setattr(config, "get_gemini_api_keys", lambda: ["mock-test-key"])

    mock_http_error = urllib.error.HTTPError(
        url="https://generativelanguage.googleapis.com",
        code=500,
        msg="Internal Server Error",
        hdrs={},
        fp=io.BytesIO(b'{"error": "Internal server error"}')
    )

    with patch("urllib.request.urlopen", side_effect=mock_http_error):
        result = analyze_character_screenshots([b"mock_image_bytes"])
        assert result["success"] is False
        assert "error" in result


def test_druid_magic_classification_and_hybrid_isolation():
    """Verify that Druid is classified strictly as a MAGIC class and NOT a HYBRID class."""
    assert ai_vision.is_magic_class("Druid") is True
    assert ai_vision.is_hybrid_class("Druid") is False
    assert ai_vision.is_magic_class("High Priest") is True
    assert ai_vision.is_hybrid_class("High Priest") is False
    assert ai_vision.is_hybrid_class("Paladin") is True


def test_image_hash_exists_supports_hours():
    """Verify check_image_hash_exists accepts hours parameter and defaults safely."""
    from db.audit import check_image_hash_exists
    import inspect
    sig = inspect.signature(check_image_hash_exists)
    assert "hours" in sig.parameters
    assert sig.parameters["hours"].default == 1
