import os
import sys
import random
import secrets
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.supabase_service import create_portal_otp_entry, get_active_member_by_discord_id

_PRODUCTION_HOST_TOKENS = (
    "supabase.com",
    "supabase.co",
    "tfqhplolzyntugivmens",
)


def _is_nonproduction_environment() -> bool:
    env = os.getenv("ENVIRONMENT", "development").strip().lower()
    if env in ("prod", "production"):
        return False
    if os.getenv("ALLOW_PORTAL_AUTH_E2E_TEST", "").strip().lower() != "true":
        return False
    db_targets = " ".join(
        str(os.getenv(k, ""))
        for k in ("DATABASE_URL", "SUPABASE_DB_HOST", "SUPABASE_URL", "NEXT_PUBLIC_SUPABASE_URL")
    ).lower()
    if any(tok in db_targets for tok in _PRODUCTION_HOST_TOKENS):
        return False
    return True


def test_flow(discord_id: str | None = None, base_url: str | None = None) -> int:
    if not _is_nonproduction_environment():
        print(
            "ERROR: Refusing to run manual portal auth fixture against production/shared configuration. "
            "Set ENVIRONMENT=development, ALLOW_PORTAL_AUTH_E2E_TEST=true, and use a disposable non-production database.",
            file=sys.stderr,
        )
        return 1

    target_discord_id = (discord_id or os.getenv("TEST_PORTAL_DISCORD_ID", "")).strip()
    if not target_discord_id:
        print("ERROR: TEST_PORTAL_DISCORD_ID is required for manual auth flow testing.", file=sys.stderr)
        return 1

    target_base_url = (base_url or os.getenv("PORTAL_TEST_BASE_URL", "http://localhost:3000")).rstrip("/")

    member = get_active_member_by_discord_id(target_discord_id)
    if not member:
        print("ERROR: Target test member not found or inactive", file=sys.stderr)
        return 1

    ign = member["ign"]
    print("Found active test member (record resolved: True)")

    code = f"{random.randint(100000, 999999)}"
    token = secrets.token_urlsafe(32)
    saved = create_portal_otp_entry(target_discord_id, ign, code, token, duration_minutes=15)
    assert saved is True
    print("Generated disposable OTP fixture (PIN: [REDACTED], Token: [REDACTED])")

    # 1. Test POST /api/auth/otp
    print("\n--- Testing POST /api/auth/otp ---")
    otp_res = requests.post(
        f"{target_base_url}/api/auth/otp",
        json={"code": code},
        timeout=10,
    )
    otp_body = otp_res.json() if otp_res.content else {}
    print("OTP Response Code:", otp_res.status_code)
    print("OTP Response Success:", bool(otp_body.get("success")))
    print("OTP Session Cookie Present:", "lunaris_session" in otp_res.cookies)
    assert otp_res.status_code == 200
    assert otp_body.get("success") is True

    # 2. Test re-use of same code (should fail)
    print("\n--- Testing OTP Re-use (Should Fail) ---")
    reuse_res = requests.post(
        f"{target_base_url}/api/auth/otp",
        json={"code": code},
        timeout=10,
    )
    reuse_body = reuse_res.json() if reuse_res.content else {}
    print("Re-use Response Code:", reuse_res.status_code)
    print("Re-use Error Reason:", reuse_body.get("error", "rejected"))
    assert reuse_res.status_code == 401

    # 3. Generate another OTP to test token route
    code2 = f"{random.randint(100000, 999999)}"
    token2 = secrets.token_urlsafe(32)
    saved2 = create_portal_otp_entry(target_discord_id, ign, code2, token2, duration_minutes=15)
    assert saved2 is True
    print("\n--- Testing GET /api/auth/token (token=[REDACTED]) ---")
    token_res = requests.get(
        f"{target_base_url}/api/auth/token",
        params={"token": token2},
        allow_redirects=False,
        timeout=10,
    )
    print("Token Route Status Code:", token_res.status_code)
    print("Token Route Location Header:", token_res.headers.get("location"))
    print("Token Route Session Cookie Present:", "lunaris_session" in token_res.cookies)
    assert token_res.status_code == 302
    assert "lunaris_session" in token_res.cookies

    print("\nALL PORTAL AUTH TESTS PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(test_flow())
