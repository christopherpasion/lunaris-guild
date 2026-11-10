import io
import json
import logging
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_ai_vision_logs_opaque_key_ordinal_and_redacts_key_fragments(monkeypatch, caplog):
    from services import ai_vision

    secret_key_1 = "AQ.SyntheticSecretKeyOne_9876543210"
    secret_key_2 = "AIzaSySyntheticSecretKeyTwo_1234567890"
    monkeypatch.setattr(ai_vision.config, "get_gemini_api_keys", lambda: [secret_key_1, secret_key_2])

    # Tiny valid 1x1 PNG bytes
    png_1x1 = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )

    all_zero_payload = json.dumps(
        {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": json.dumps(
                                    {
                                        "ign": "TestPilot",
                                        "class": "Lord Knight",
                                        "gear_rating": 0,
                                        "is_refine_screen": False,
                                        "hp": 0,
                                        "base_atk": 0,
                                        "base_matk": 0,
                                        "def": 0,
                                        "mdef": 0,
                                    }
                                )
                            }
                        ]
                    }
                }
            ]
        }
    ).encode("utf-8")

    captured_requests = []

    def fake_urlopen(req, timeout=35):
        captured_requests.append(req)
        call_num = len(captured_requests)
        if call_num == 1:
            # 1) All-zero combat stats return path
            resp = MagicMock()
            resp.read.return_value = all_zero_payload
            resp.__enter__.return_value = resp
            resp.__exit__.return_value = False
            return resp
        if call_num == 2:
            # 2) HTTPError 403 whose body echoes the secret key and a ?key= query param
            err_body = f"API key invalid: {secret_key_1} for url https://example.com?key={secret_key_1}".encode("utf-8")
            raise urllib.error.HTTPError(
                req.full_url, 403, "Forbidden", hdrs=None, fp=io.BytesIO(err_body)
            )
        # 3) Generic exception echoing secret_key_2
        raise RuntimeError(f"Upstream socket failure for key={secret_key_2} ({secret_key_2[:10]})")

    with caplog.at_level(logging.WARNING, logger="AIVisionService"), patch.object(
        ai_vision.urllib.request, "urlopen", side_effect=fake_urlopen
    ):
        res = ai_vision.analyze_character_screenshots([png_1x1], known_class="Lord Knight")

    assert res["success"] is False
    # Verify API key is passed in header, never in URL query string
    for req in captured_requests:
        assert "key=" not in req.full_url
        assert secret_key_1 not in req.full_url
        assert secret_key_2 not in req.full_url

    log_text = "\n".join(r.getMessage() for r in caplog.records)
    assert "Gemini key#1" in log_text
    assert "Gemini key#2" in log_text
    assert secret_key_1 not in log_text
    assert secret_key_1[:10] not in log_text
    assert secret_key_2 not in log_text
    assert secret_key_2[:10] not in log_text


def test_portal_auth_flow_rejects_production_or_shared_config_before_fixture_creation(monkeypatch, capsys):
    from scripts import test_portal_auth_flow

    with patch.object(test_portal_auth_flow, "create_portal_otp_entry") as mock_create_otp, patch.object(
        test_portal_auth_flow, "get_active_member_by_discord_id"
    ) as mock_get_member:
        # 1) Default environment without ALLOW_PORTAL_AUTH_E2E_TEST -> rejected before DB calls
        monkeypatch.setenv("ENVIRONMENT", "development")
        monkeypatch.delenv("ALLOW_PORTAL_AUTH_E2E_TEST", raising=False)
        assert test_portal_auth_flow.test_flow(discord_id="123456") == 1
        assert mock_create_otp.call_count == 0
        assert mock_get_member.call_count == 0

        # 2) Production ENVIRONMENT -> rejected before DB calls even if flag set
        monkeypatch.setenv("ENVIRONMENT", "production")
        monkeypatch.setenv("ALLOW_PORTAL_AUTH_E2E_TEST", "true")
        assert test_portal_auth_flow.test_flow(discord_id="123456") == 1
        assert mock_create_otp.call_count == 0

        # 3) Shared/production Supabase host in DATABASE_URL -> rejected before DB calls
        monkeypatch.setenv("ENVIRONMENT", "development")
        monkeypatch.setenv("ALLOW_PORTAL_AUTH_E2E_TEST", "true")
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@aws-0-ap-northeast-1.pooler.supabase.com:6543/postgres")
        assert test_portal_auth_flow.test_flow(discord_id="123456") == 1
        assert mock_create_otp.call_count == 0
    capsys.readouterr()


def test_portal_auth_flow_redacts_pin_token_and_session_cookies_in_stdout(monkeypatch, capsys):
    from scripts import test_portal_auth_flow

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("ALLOW_PORTAL_AUTH_E2E_TEST", "true")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_DB_HOST", raising=False)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("NEXT_PUBLIC_SUPABASE_URL", raising=False)

    created_otps = []

    def fake_create_otp(discord_id, ign, code, token, duration_minutes=15):
        created_otps.append((code, token))
        return True

    resp_otp_ok = MagicMock()
    resp_otp_ok.status_code = 200
    resp_otp_ok.content = b'{"success": true, "token": "secret_jwt_value_111"}'
    resp_otp_ok.json.return_value = {"success": True, "token": "secret_jwt_value_111"}
    resp_otp_ok.cookies = {"lunaris_session": "super_secret_cookie_value_111"}

    resp_otp_reuse = MagicMock()
    resp_otp_reuse.status_code = 401
    resp_otp_reuse.content = b'{"error": "invalid_or_expired_code"}'
    resp_otp_reuse.json.return_value = {"error": "invalid_or_expired_code"}
    resp_otp_reuse.cookies = {}

    resp_token_ok = MagicMock()
    resp_token_ok.status_code = 302
    resp_token_ok.headers = {"location": "http://localhost:3000/"}
    resp_token_ok.cookies = {"lunaris_session": "super_secret_cookie_value_222"}

    with patch.object(
        test_portal_auth_flow,
        "get_active_member_by_discord_id",
        return_value={"ign": "TestMember", "discord_id": "999000111"},
    ), patch.object(
        test_portal_auth_flow, "create_portal_otp_entry", side_effect=fake_create_otp
    ), patch.object(
        test_portal_auth_flow.requests, "post", side_effect=[resp_otp_ok, resp_otp_reuse]
    ), patch.object(
        test_portal_auth_flow.requests, "get", return_value=resp_token_ok
    ):
        rc = test_portal_auth_flow.test_flow(discord_id="999000111", base_url="http://localhost:3000")

    captured = capsys.readouterr()
    combined_out = captured.out + captured.err
    assert rc == 0
    assert len(created_otps) == 2
    for pin_code, magic_token in created_otps:
        assert pin_code not in combined_out
        assert magic_token not in combined_out
    assert "secret_jwt_value_111" not in combined_out
    assert "super_secret_cookie_value_111" not in combined_out
    assert "super_secret_cookie_value_222" not in combined_out
    assert "318073757589700629" not in (PROJECT_ROOT / "scripts/test_portal_auth_flow.py").read_text(encoding="utf-8")
