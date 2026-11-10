import json
import urllib.request
import urllib.error
from unittest.mock import patch, MagicMock
import pytest
import config
from services import ai_vision, attendance_ocr, loa_parser


def test_ai_vision_models_configured():
    """Verify ai_vision attempts only gemini-3.5-flash-lite with zero fallback aliases or retired models."""
    import inspect
    source = inspect.getsource(ai_vision.analyze_character_screenshots)
    assert '"gemini-3.5-flash-lite"' in source
    assert '"gemini-flash-lite-latest"' not in source
    assert '"gemini-flash-latest"' not in source
    assert '"gemini-1.5-flash"' not in source
    assert '"gemini-2.0-flash"' not in source
    assert '"gemini-2.5-flash-lite"' not in source


def test_attendance_ocr_models_configured():
    """Verify attendance_ocr attempts only gemini-3.5-flash-lite with zero fallback aliases or retired models."""
    import inspect
    source = inspect.getsource(attendance_ocr.extract_attendance_from_screenshots)
    assert '"gemini-3.5-flash-lite"' in source
    assert '"gemini-flash-lite-latest"' not in source
    assert '"gemini-flash-latest"' not in source
    assert '"gemini-1.5-flash"' not in source
    assert '"gemini-2.0-flash"' not in source


def test_loa_parser_models_configured():
    """Verify loa_parser attempts only gemini-3.5-flash-lite with zero fallback aliases or retired models."""
    import inspect
    source = inspect.getsource(loa_parser.parse_loa_gemini)
    assert '"gemini-3.5-flash-lite"' in source
    assert '"gemini-flash-lite-latest"' not in source
    assert '"gemini-flash-latest"' not in source
    assert '"gemini-1.5-flash"' not in source
    assert '"gemini-2.0-flash"' not in source


def test_audit_submissions_script_model():
    """Verify scripts/audit_and_ocr_submissions.py uses gemini-3.5-flash-lite."""
    with open("scripts/audit_and_ocr_submissions.py", "r", encoding="utf-8") as f:
        src = f.read()
    assert "gemini-3.5-flash-lite" in src
    assert "gemini-3.1-flash-lite-preview" not in src
    assert "gemini-flash-latest" not in src
    assert "gemini-1.5" not in src


def test_ai_vision_synthetic_ocr_json_compatibility(monkeypatch):
    """Verify synthetic OCR JSON format compatibility with gemini-3.5-flash-lite."""
    monkeypatch.setattr(config, "get_gemini_api_keys", lambda: ["mock-secret-key-12345"])

    synthetic_response = {
        "candidates": [{
            "content": {
                "parts": [{
                    "text": json.dumps({
                        "ign": "SyntheticHero",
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
                    })
                }]
            }
        }]
    }

    mock_resp = MagicMock()
    mock_resp.read.return_value = json.dumps(synthetic_response).encode("utf-8")
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None

    with patch("urllib.request.urlopen", return_value=mock_resp) as mock_urlopen:
        result = ai_vision.analyze_character_screenshots([b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"], known_class="Lord Knight")
        assert result["success"] is True
        assert result["ign"] == "SyntheticHero"
        assert result["class"] == "Lord Knight"
        assert result["gear_rating"] == 85000
        assert result["aggressive"] == 504
        assert result["defensive"] == 620

        # Verify request targeted exclusively gemini-3.5-flash-lite
        call_args = mock_urlopen.call_args[0]
        req = call_args[0]
        assert "gemini-3.5-flash-lite" in req.full_url
        assert req.headers.get("X-goog-api-key") == "mock-secret-key-12345"


def test_attendance_ocr_synthetic_compatibility(monkeypatch):
    """Verify synthetic attendance OCR JSON format compatibility with gemini-3.5-flash-lite."""
    monkeypatch.setattr(config, "get_gemini_api_keys", lambda: ["mock-attendance-key-67890"])

    synthetic_response = {
        "candidates": [{
            "content": {
                "parts": [{
                    "text": json.dumps([
                        {"ign": "PlayerAlpha", "job": "Lord Knight", "status": "PRESENT"},
                        {"ign": "PlayerBeta", "job": "High Priest", "status": "PRESENT"}
                    ])
                }]
            }
        }]
    }

    mock_resp = MagicMock()
    mock_resp.read.return_value = json.dumps(synthetic_response).encode("utf-8")
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None

    with patch("urllib.request.urlopen", return_value=mock_resp) as mock_urlopen:
        results = attendance_ocr.extract_attendance_from_screenshots([b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"])
        assert len(results) == 2
        assert results[0]["ign"] == "PlayerAlpha"
        assert results[1]["ign"] == "PlayerBeta"

        call_args = mock_urlopen.call_args[0]
        req = call_args[0]
        assert "gemini-3.5-flash-lite" in req.full_url


def test_loa_parser_synthetic_compatibility(monkeypatch):
    """Verify synthetic LoA message parsing compatibility with gemini-3.5-flash-lite."""
    monkeypatch.setattr(config, "get_gemini_api_keys", lambda: ["mock-loa-key-11111"])

    synthetic_response = {
        "candidates": [{
            "content": {
                "parts": [{
                    "text": json.dumps({
                        "status": "EXCUSED",
                        "affected_events": ["GUILD_LEAGUE"],
                        "target_date_utc7": "2026-11-05",
                        "target_dates": ["2026-11-05"],
                        "confidence": 0.95,
                        "notes": "Work travel"
                    })
                }]
            }
        }]
    }

    mock_resp = MagicMock()
    mock_resp.read.return_value = json.dumps(synthetic_response).encode("utf-8")
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None

    with patch("urllib.request.urlopen", return_value=mock_resp) as mock_urlopen:
        res = loa_parser.parse_loa_gemini("Can't attend GL on 2026-11-05 due to work")
        assert res["status"] == "EXCUSED"
        assert res["target_date_utc7"] == "2026-11-05"
        assert "GUILD_LEAGUE" in res["affected_events"]

        call_args = mock_urlopen.call_args[0]
        req = call_args[0]
        assert "gemini-3.5-flash-lite" in req.full_url


def test_ai_vision_error_handling_and_credential_sanitization(monkeypatch):
    """Verify error handling and that API credentials are NEVER displayed in errors or logs."""
    test_key = "AIzaSySecretKey999888777"
    monkeypatch.setattr(config, "get_gemini_api_keys", lambda: [test_key])

    # Simulate HTTP 429 quota exhaustion error
    error_body = f'{{"error": {{"code": 429, "message": "Resource has been exhausted (e.g. check quota) with key {test_key}"}}}}'.encode("utf-8")
    http_error = urllib.error.HTTPError(
        url=f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent",
        code=429,
        msg="Too Many Requests",
        hdrs={},
        fp=MagicMock(read=lambda: error_body)
    )

    with patch("urllib.request.urlopen", side_effect=http_error):
        result = ai_vision.analyze_character_screenshots([b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"])
        assert result["success"] is False
        assert "error" in result

        # Verify key sanitization helper masks secret
        sanitized = ai_vision._sanitize_vision_error(f"Error with key {test_key}", test_key)
        assert test_key not in sanitized
        assert "[REDACTED_KEY]" in sanitized
