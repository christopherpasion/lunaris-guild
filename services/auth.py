import os
import re
import httpx
import logging
from typing import Optional, Dict
import config
from config import DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET, DISCORD_REDIRECT_URI, GUILD_ID, OFFICER_ROLE_ID, MEMBER_ROLE_ID

logger = logging.getLogger("AuthService")

DISCORD_API_BASE = "https://discord.com/api/v10"

_SENSITIVE_TOKEN_PATTERNS = (
    re.compile(r'("?(?:access_token|refresh_token|client_secret|secret|password|token)"?\s*:\s*")[^"]+(")', re.IGNORECASE),
    re.compile(r"((?:access_token|refresh_token|client_secret|secret|token)=)[^\s&]+", re.IGNORECASE),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE),
)


def _redact_auth_log(message: str) -> str:
    """Redacts secrets, OAuth tokens, and configured credentials from log strings."""
    if not isinstance(message, str):
        message = str(message)
    redacted = message
    for secret_val in (
        getattr(config, "DISCORD_CLIENT_SECRET", ""),
        getattr(config, "SECRET_KEY", ""),
        os.getenv("SESSION_SECRET_KEY", ""),
        os.getenv("PORTAL_JWT_SECRET", ""),
        os.getenv("DISCORD_CLIENT_SECRET", ""),
    ):
        if isinstance(secret_val, str) and len(secret_val.strip()) >= 6:
            redacted = redacted.replace(secret_val.strip(), "[REDACTED]")
    for pattern in _SENSITIVE_TOKEN_PATTERNS:
        redacted = pattern.sub(r"\1[REDACTED]", redacted)
    return redacted[:300]


def require_session_secret() -> str:
    """Validates and returns the persistent session signing secret or raises ValueError."""
    return config.validate_session_secret()


def get_discord_oauth_url(state: Optional[str] = None) -> str:
    """Generates Discord OAuth2 authorization URL with optional CSRF state parameter."""
    scope = "identify guilds.members.read"
    import urllib.parse
    params = {
        "client_id": DISCORD_CLIENT_ID,
        "redirect_uri": DISCORD_REDIRECT_URI,
        "response_type": "code",
        "scope": scope
    }
    if state:
        params["state"] = state
    return f"https://discord.com/api/oauth2/authorize?{urllib.parse.urlencode(params)}"

def get_current_user(request) -> Optional[Dict]:
    """Retrieves authenticated user from session context after verifying persistent session secret configuration."""
    if not config.is_session_secret_configured():
        logger.error("Session access denied: persistent SESSION_SECRET_KEY / PORTAL_JWT_SECRET is not configured.")
        return None
    session = getattr(request, "session", None)
    if not isinstance(session, dict):
        return None
    user = session.get("user")
    return user if isinstance(user, dict) else None

def is_officer_user(request) -> bool:
    """Checks if currently logged in session user has Officer privileges."""
    user = get_current_user(request)
    if not user:
        return False
    is_dev = getattr(config, "ENVIRONMENT", "production").lower() == "development"
    if is_dev and user.get("is_mock_officer"):
        return True
    return bool(user.get("is_officer"))

async def exchange_code_for_token(code: str) -> Optional[str]:
    """Exchanges authorization code for an OAuth2 access token."""
    data = {
        "client_id": DISCORD_CLIENT_ID,
        "client_secret": DISCORD_CLIENT_SECRET,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": DISCORD_REDIRECT_URI
    }
    headers = {"Content-Type": "application/x-www-form-urlencoded"}

    async with httpx.AsyncClient() as client:
        response = await client.post(f"{DISCORD_API_BASE}/oauth2/token", data=data, headers=headers)
        if response.status_code == 200:
            token_data = response.json()
            return token_data.get("access_token")
        else:
            logger.error(
                "OAuth token exchange failed: status=%s detail=%s",
                response.status_code,
                _redact_auth_log(response.text),
            )
            return None

async def fetch_discord_user_profile(access_token: str) -> Optional[Dict]:
    """Fetches user profile details from Discord API."""
    headers = {"Authorization": f"Bearer {access_token}"}
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{DISCORD_API_BASE}/users/@me", headers=headers)
        if res.status_code == 200:
            return res.json()
        return None

async def fetch_guild_member_info(access_token: str) -> Optional[Dict]:
    """Fetches member roles and status inside the configured allowed guild with unified officer resolution."""
    target_guild_id = config._resolve_primary_guild_id()
    allowed_guilds = config.get_allowed_guild_ids()
    if target_guild_id <= 0 or target_guild_id not in allowed_guilds:
        return {
            "status": "forbidden",
            "in_guild": False,
            "is_officer": False,
            "is_member": False,
            "is_temporary_failure": False,
        }

    headers = {"Authorization": f"Bearer {access_token}"}
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            res = await client.get(f"{DISCORD_API_BASE}/users/@me/guilds/{target_guild_id}/member", headers=headers)
    except (httpx.TimeoutException, httpx.NetworkError, OSError) as exc:
        logger.warning("Temporary Discord API network/timeout error in fetch_guild_member_info: %s", type(exc).__name__)
        return {
            "status": "unavailable",
            "in_guild": False,
            "is_officer": False,
            "is_member": False,
            "is_temporary_failure": True,
        }

    if res.status_code == 200:
        member_data = res.json()
        raw_roles = member_data.get("roles", []) if isinstance(member_data, dict) else []
        roles = {
            config._parse_positive_int_id(r)
            for r in (raw_roles if isinstance(raw_roles, list) else [])
            if config._parse_positive_int_id(r) > 0
        }

        # 1. Unified authoritative officer role set
        known_officer_roles = set(config.get_officer_role_ids())
        try:
            import database
            db_officer = config._parse_positive_int_id(database.get_setting("officer_role_id", "0"))
            if db_officer > 0:
                known_officer_roles.add(db_officer)
        except Exception:
            pass

        is_officer = bool(roles & known_officer_roles)

        # 2. Member role resolution
        known_member_roles = set()
        member_role_id = config._parse_positive_int_id(getattr(config, "MEMBER_ROLE_ID", MEMBER_ROLE_ID))
        if member_role_id > 0:
            known_member_roles.add(member_role_id)
        try:
            import database
            db_member = config._parse_positive_int_id(database.get_setting("member_role_id", "0"))
            if db_member > 0:
                known_member_roles.add(db_member)
        except Exception:
            pass

        is_member = bool((roles & known_member_roles) or is_officer)

        return {
            "status": "ok",
            "in_guild": True,
            "roles": list(roles),
            "is_officer": is_officer,
            "is_member": is_member,
            "is_temporary_failure": False,
            "nick": member_data.get("nick") if isinstance(member_data, dict) else None,
        }
    if res.status_code == 404:
        return {
            "status": "not_in_guild",
            "in_guild": False,
            "is_officer": False,
            "is_member": False,
            "is_temporary_failure": False,
        }
    if res.status_code == 403:
        return {
            "status": "forbidden",
            "in_guild": False,
            "is_officer": False,
            "is_member": False,
            "is_temporary_failure": False,
        }

    is_temp = res.status_code == 429 or res.status_code >= 500
    logger.error(
        "Failed to fetch guild member info: status=%s temporary=%s detail=%s",
        res.status_code,
        is_temp,
        _redact_auth_log(res.text),
    )
    return {
        "status": "unavailable" if is_temp else "forbidden",
        "in_guild": False,
        "is_officer": False,
        "is_member": False,
        "is_temporary_failure": is_temp,
    }
