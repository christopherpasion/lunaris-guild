import json
import os
import sys
from dotenv import load_dotenv

# Staging & Custom Environment File Resolution
_cli_env = None
if "--staging" in sys.argv:
    _cli_env = ".env.staging"
elif "--env-file" in sys.argv:
    try:
        idx = sys.argv.index("--env-file")
        if idx + 1 < len(sys.argv):
            _cli_env = sys.argv[idx + 1]
    except Exception:
        pass

_explicit_env_file = _cli_env or os.getenv("ENV_FILE") or os.getenv("DOTENV_PATH")
if _explicit_env_file and os.path.exists(_explicit_env_file):
    load_dotenv(_explicit_env_file, override=True)
elif (os.getenv("ENVIRONMENT") == "staging" or os.getenv("APP_ENV") == "staging") and os.path.exists(".env.staging"):
    load_dotenv(".env.staging", override=True)
else:
    load_dotenv()

def safe_int(val, default=0):
    if not val:
        return default
    try:
        return int(val)
    except (ValueError, TypeError):
        return default

# Discord Bot Credentials & Dynamic Fallbacks
DEFAULT_GUILD_ID = 1313387745241989181
_INITIAL_ENV_GUILD_ID = os.getenv("GUILD_ID")
DISCORD_BOT_TOKEN = (os.getenv("DISCORD_BOT_TOKEN") or os.getenv("DISCORD_TOKEN") or "").strip()

# Production Identifiers & Guardrails (Staging must NEVER fall back to these)
PRODUCTION_DISCORD_GUILD_IDS = frozenset({1313387745241989181})
PRODUCTION_DISCORD_ROLE_IDS = frozenset({
    1313389172643463209,  # Primary Officer
    1526892371487227924,  # Member / RONW
    1340143822113476650,  # ROMC Member
    1556145924244377600,  # Elite Member
    1556145925926428713,  # Sub Member
    1559808903665946634,  # Recruiter / Job Change Reviewer
    1559809488637268029,  # Bot Moderator
    1527203718595088434,  # Legacy officer
    1533493352043909395,  # Legacy officer
    1556059862348202077,  # Legacy officer
})
PRODUCTION_DISCORD_CLIENT_IDS = frozenset({"1556140913510711296"})
PRODUCTION_WEB_HOSTS = frozenset({
    "lunaris-guild.online",
    "www.lunaris-guild.online",
    "lunaris-olive.vercel.app",
})
PRODUCTION_SUPABASE_PROJECT_IDS = frozenset({"tfqhplolzyntugivmens"})
PRODUCTION_MASTER_ROSTER_SHEET_IDS = frozenset({"1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE"})

# Payload & Ingress Limits
MAX_IMAGE_ATTACHMENT_BYTES = 10 * 1024 * 1024  # 10 MB limit per screenshot attachment to defend against OOM


class StagingConfigurationError(ValueError):
    """Raised when staging configuration is missing, incomplete, or contains production defaults."""
    pass


def is_staging_mode() -> bool:
    """Returns True if the current process is configured to run in staging mode."""
    env = (os.getenv("ENVIRONMENT") or os.getenv("APP_ENV") or "").strip().lower()
    return env == "staging"



def _parse_positive_int_id(raw_val) -> int:
    if raw_val is None or isinstance(raw_val, bool):
        return 0
    if isinstance(raw_val, int):
        return raw_val if raw_val > 0 else 0
    s = str(raw_val).strip()
    if s.isascii() and s.isdigit():
        parsed = int(s)
        return parsed if parsed > 0 else 0
    return 0


def _resolve_initial_role_id(env_name: str, default_id: int) -> int:
    raw = os.getenv(env_name)
    if raw is None or not raw.strip():
        return default_id
    return _parse_positive_int_id(raw)


if _INITIAL_ENV_GUILD_ID is None or not _INITIAL_ENV_GUILD_ID.strip():
    GUILD_ID = DEFAULT_GUILD_ID
else:
    GUILD_ID = _parse_positive_int_id(_INITIAL_ENV_GUILD_ID)
OFFICER_ROLE_ID = _resolve_initial_role_id("OFFICER_ROLE_ID", 1313389172643463209)
MEMBER_ROLE_ID = safe_int(os.getenv("MEMBER_ROLE_ID", "1526892371487227924"), 1526892371487227924)
TICKET_CATEGORY_ID = safe_int(os.getenv("TICKET_CATEGORY_ID", "0"), 0)
BOT_CHANNEL_ID = safe_int(os.getenv("BOT_CHANNEL_ID", "1562141810204082348"), 1562141810204082348)
HUMAN_RESOURCES_CHANNEL_ID = safe_int(os.getenv("HUMAN_RESOURCES_CHANNEL_ID", "0"), 0)
JOB_AND_NAME_CHANGE_CHANNEL_ID = safe_int(os.getenv("JOB_AND_NAME_CHANGE_CHANNEL_ID", "1556069573168726096"), 1556069573168726096)
LOA_CHANNEL_ID = safe_int(os.getenv("LOA_CHANNEL_ID", "1556059862306259025"), 1556059862306259025)
ATTENDANCE_NOTICE_CHANNEL_ID = safe_int(os.getenv("ATTENDANCE_NOTICE_CHANNEL_ID", "1556059568113717291"), 1556059568113717291)
ATTENDANCE_CHANNEL_ID = safe_int(os.getenv("ATTENDANCE_CHANNEL_ID", "1556059568113717291"), 1556059568113717291)
ROW_WARDEN_ROLE_ID = _resolve_initial_role_id("ROW_WARDEN_ROLE_ID", 0)
ROW_OFFICER_ROLE_ID = _resolve_initial_role_id("ROW_OFFICER_ROLE_ID", 0)
ELITE_ROLE_ID = safe_int(os.getenv("ELITE_ROLE_ID", "1556145924244377600"), 1556145924244377600)
SUB_ROLE_ID = safe_int(os.getenv("SUB_ROLE_ID", "1556145925926428713"), 1556145925926428713)
JOB_CHANGE_REVIEWER_ROLE_ID = _resolve_initial_role_id("JOB_CHANGE_REVIEWER_ROLE_ID", 1559808903665946634)
BOT_MODERATOR_ROLE_ID = _resolve_initial_role_id("BOT_MODERATOR_ROLE_ID", 1559809488637268029)
GUILD_MANAGEMENT_CHANNEL_ID = safe_int(os.getenv("GUILD_MANAGEMENT_CHANNEL_ID", "1556057601622544415"), 1556057601622544415)
WELCOME_CHANNEL_ID = safe_int(os.getenv("WELCOME_CHANNEL_ID", "1340005803934875648"), 1340005803934875648)
RECRUITER_ROLE_ID = _resolve_initial_role_id("RECRUITER_ROLE_ID", 1559808903665946634)
MEMBER_ROMC_ROLE_ID = safe_int(os.getenv("MEMBER_ROMC_ROLE_ID", "1340143822113476650"), 1340143822113476650)
MEMBER_RONW_ROLE_ID = safe_int(os.getenv("MEMBER_RONW_ROLE_ID", "1526892371487227924"), 1526892371487227924)
STATS_CHECK_CHANNEL_ID = safe_int(os.getenv("STATS_CHECK_CHANNEL_ID", "1562141810204082348"), 1562141810204082348)
MEMBER_PORTAL_CHANNEL_ID = safe_int(os.getenv("MEMBER_PORTAL_CHANNEL_ID", "1564007896180592740"), 1564007896180592740)
CALAMITY_ZONE_CHANNEL_ID = safe_int(os.getenv("CALAMITY_ZONE_CHANNEL_ID", "1567819500416536678"), 1567819500416536678)
CALAMITY_RUNNER_ROLE_ID = safe_int(os.getenv("CALAMITY_RUNNER_ROLE_ID", "1567821423710437459"), 1567821423710437459)
VISITOR_ROLE_ID = safe_int(os.getenv("VISITOR_ROLE_ID", "1356638905910296749"), 1356638905910296749)

DEFAULT_LEGACY_OFFICER_ROLE_IDS = (
    1527203718595088434,
    1533493352043909395,
    1556059862348202077,
)

_OFFICER_ROLE_ATTR_DEFAULTS = {
    "OFFICER_ROLE_ID": 1313389172643463209,
    "RECRUITER_ROLE_ID": 1559808903665946634,
    "BOT_MODERATOR_ROLE_ID": 1559809488637268029,
    "JOB_CHANGE_REVIEWER_ROLE_ID": 1559808903665946634,
    "ROW_WARDEN_ROLE_ID": 0,
    "ROW_OFFICER_ROLE_ID": 0,
}

_INITIAL_OFFICER_ROLE_ENV = {
    name: os.getenv(name)
    for name in (
        "DISCORD_OFFICER_ROLE_IDS",
        "LEGACY_OFFICER_ROLE_IDS",
        *_OFFICER_ROLE_ATTR_DEFAULTS.keys(),
    )
}

_INITIAL_OFFICER_ROLE_ATTRS = {
    name: globals()[name] for name in _OFFICER_ROLE_ATTR_DEFAULTS
}


def _parse_id_csv(raw_csv: str) -> set:
    ids = set()
    if not raw_csv:
        return ids
    for token in str(raw_csv).split(","):
        parsed = _parse_positive_int_id(token)
        if parsed > 0:
            ids.add(parsed)
    return ids


def _compute_officer_role_ids(ignore_set_override: bool = False) -> set:
    """
    Authoritative Officer role ID resolution shared with Next.js getOfficerRoleIds():
    - Accepts ONLY positive integer Discord role IDs (never role names or substrings).
    - When DISCORD_OFFICER_ROLE_IDS is explicitly set (non-empty), treats it as the
      explicit officer role list (unioned only with other explicitly set role env vars
      or runtime attribute overrides), cleanly excluding hardcoded legacy/default IDs.
    - Otherwise unions configured named officer roles (OFFICER_ROLE_ID, RECRUITER_ROLE_ID,
      BOT_MODERATOR_ROLE_ID, JOB_CHANGE_REVIEWER_ROLE_ID, ROW_WARDEN_ROLE_ID,
      ROW_OFFICER_ROLE_ID) with LEGACY_OFFICER_ROLE_IDS (which defaults to
      DEFAULT_LEGACY_OFFICER_ROLE_IDS when unset and can be cleared via
      LEGACY_OFFICER_ROLE_IDS="" or "0" or "none").
    """
    explicit_list_raw = os.getenv("DISCORD_OFFICER_ROLE_IDS")
    if explicit_list_raw is not None and explicit_list_raw.strip():
        resolved = _parse_id_csv(explicit_list_raw)
        for attr_name in _OFFICER_ROLE_ATTR_DEFAULTS:
            env_val = os.getenv(attr_name)
            if env_val is not None and env_val.strip():
                parsed = _parse_positive_int_id(env_val)
                if parsed > 0:
                    resolved.add(parsed)
        legacy_raw = os.getenv("LEGACY_OFFICER_ROLE_IDS")
        if legacy_raw is not None and legacy_raw.strip():
            resolved |= _parse_id_csv(legacy_raw)
        return resolved

    env_changed = any(
        os.getenv(k) != v for k, v in _INITIAL_OFFICER_ROLE_ENV.items()
    )
    attrs_changed = any(
        globals().get(k) != v for k, v in _INITIAL_OFFICER_ROLE_ATTRS.items()
    )
    if (
        not ignore_set_override
        and "_INITIAL_OFFICER_ROLE_IDS" in globals()
        and not env_changed
        and not attrs_changed
        and OFFICER_ROLE_IDS != _INITIAL_OFFICER_ROLE_IDS
    ):
        return {
            _parse_positive_int_id(item)
            for item in (OFFICER_ROLE_IDS or set())
            if _parse_positive_int_id(item) > 0
        }

    resolved = set()
    for attr_name, default_id in _OFFICER_ROLE_ATTR_DEFAULTS.items():
        current_env = os.getenv(attr_name)
        current_attr = globals().get(attr_name, 0)
        if current_attr != _INITIAL_OFFICER_ROLE_ATTRS[attr_name] and current_env == _INITIAL_OFFICER_ROLE_ENV[attr_name]:
            parsed = _parse_positive_int_id(current_attr)
        elif current_env != _INITIAL_OFFICER_ROLE_ENV[attr_name]:
            if current_env is None or not current_env.strip():
                parsed = 0 if is_staging_mode() else default_id
            else:
                parsed = _parse_positive_int_id(current_env)
        else:
            parsed = 0 if (is_staging_mode() and default_id in PRODUCTION_DISCORD_ROLE_IDS and (current_env is None or not current_env.strip())) else _parse_positive_int_id(current_attr)
        if parsed > 0 and (not is_staging_mode() or parsed not in PRODUCTION_DISCORD_ROLE_IDS):
            resolved.add(parsed)

    legacy_raw = os.getenv("LEGACY_OFFICER_ROLE_IDS")
    if legacy_raw is None:
        if not is_staging_mode():
            resolved.update(DEFAULT_LEGACY_OFFICER_ROLE_IDS)
    elif legacy_raw.strip():
        legacy_ids = _parse_id_csv(legacy_raw)
        if is_staging_mode():
            legacy_ids = {lid for lid in legacy_ids if lid not in PRODUCTION_DISCORD_ROLE_IDS}
        resolved |= legacy_ids

    if is_staging_mode():
        resolved = {r for r in resolved if r not in PRODUCTION_DISCORD_ROLE_IDS}

    return resolved


def get_officer_role_ids() -> set:
    """Returns the authoritative set of positive-integer Discord Officer role IDs."""
    return _compute_officer_role_ids(ignore_set_override=False)


OFFICER_ROLE_IDS = _compute_officer_role_ids(ignore_set_override=True)
_INITIAL_OFFICER_ROLE_IDS = frozenset(OFFICER_ROLE_IDS)


def _resolve_primary_guild_id() -> int:
    """Resolves the configured primary guild ID from runtime attribute or environment override."""
    current_env = os.getenv("GUILD_ID")
    if current_env != _INITIAL_ENV_GUILD_ID:
        if current_env is None or not current_env.strip():
            if is_staging_mode():
                raw_attr = globals().get("GUILD_ID")
                parsed_attr = _parse_positive_int_id(raw_attr)
                return 0 if parsed_attr in PRODUCTION_DISCORD_GUILD_IDS else parsed_attr
            return _parse_positive_int_id(GUILD_ID)
        return _parse_positive_int_id(current_env)
    if is_staging_mode():
        if _INITIAL_ENV_GUILD_ID is None or not _INITIAL_ENV_GUILD_ID.strip():
            raw_attr = globals().get("GUILD_ID")
            parsed_attr = _parse_positive_int_id(raw_attr)
            return 0 if parsed_attr in PRODUCTION_DISCORD_GUILD_IDS else parsed_attr
    return _parse_positive_int_id(GUILD_ID)


def validate_guild_config() -> set:
    """
    Validates and returns the set of authorized Discord guild IDs.
    - When ALLOWED_GUILD_IDS is omitted or empty, derives strictly from the configured primary GUILD_ID.
    - When ALLOWED_GUILD_IDS is explicitly set, requires every comma-separated entry to be a positive integer guild ID.
    Raises ValueError or StagingConfigurationError if the guild configuration is missing, malformed, or references production in staging mode.
    """
    raw = os.getenv("ALLOWED_GUILD_IDS")
    if raw is None or not raw.strip():
        primary_id = _resolve_primary_guild_id()
        if is_staging_mode():
            if primary_id <= 0:
                raise StagingConfigurationError(
                    "Staging configuration rejected: Explicit, non-production GUILD_ID is required in staging mode."
                )
            if primary_id in PRODUCTION_DISCORD_GUILD_IDS:
                raise StagingConfigurationError(
                    f"Staging configuration rejected: Primary GUILD_ID cannot be set to production guild ({primary_id})."
                )
        elif primary_id <= 0:
            raise ValueError("Invalid or missing primary GUILD_ID configuration.")
        return {primary_id}

    ids = set()
    parts = raw.split(",")
    for part in parts:
        gid = _parse_positive_int_id(part)
        if gid <= 0:
            raise ValueError("Invalid ALLOWED_GUILD_IDS configuration: all entries must be positive integer guild IDs.")
        if is_staging_mode() and gid in PRODUCTION_DISCORD_GUILD_IDS:
            raise StagingConfigurationError(
                f"Staging configuration rejected: ALLOWED_GUILD_IDS contains production guild ({gid})."
            )
        ids.add(gid)

    if not ids:
        raise ValueError("Invalid ALLOWED_GUILD_IDS configuration: allowlist cannot be empty.")
    return ids


def get_allowed_guild_ids() -> set:
    """Returns the set of authorized guild IDs allowed to run this bot (fails closed to empty set on malformed config)."""
    try:
        return validate_guild_config()
    except ValueError as err:
        import logging
        logging.getLogger("Config").error("Guild allowlist validation failed: %s", err)
        return set()


# Environment Mode
ENVIRONMENT = os.getenv("ENVIRONMENT", "production").lower()

# Supabase Cloud Database & Storage
ENABLE_POSTGRES = os.getenv("ENABLE_POSTGRES", "false").lower() == "true"
DATABASE_URL = os.getenv("DATABASE_URL", "")
SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "")
ENABLE_STORAGE_RETENTION_SCHEDULER = os.getenv("ENABLE_STORAGE_RETENTION_SCHEDULER", "false").strip().lower() == "true"
CRON_SECRET = os.getenv("CRON_SECRET", "").strip()

# Web Application Security (B04-F06: no ephemeral random fallback; require persistent secret when used)
MIN_SESSION_SECRET_LENGTH = 32
_INSECURE_SECRET_PLACEHOLDERS = {
    "changeme",
    "secret",
    "default",
    "password",
    "your-secret-key",
    "your_secret_key",
    "replace-me",
    "replace_me",
    "development",
    "dev-secret",
    "test",
    "none",
    "null",
    "placeholder",
}
_INITIAL_ENV_SESSION_SECRET = os.getenv("SESSION_SECRET_KEY")
_INITIAL_ENV_PORTAL_JWT_SECRET = os.getenv("PORTAL_JWT_SECRET")


def _is_valid_secret_value(candidate: str) -> bool:
    if not isinstance(candidate, str):
        return False
    val = candidate.strip()
    if len(val) < MIN_SESSION_SECRET_LENGTH:
        return False
    if val.lower() in _INSECURE_SECRET_PLACEHOLDERS:
        return False
    return True


_raw_configured_secret = (os.getenv("SESSION_SECRET_KEY") or os.getenv("PORTAL_JWT_SECRET") or "").strip()
SECRET_KEY = _raw_configured_secret if _is_valid_secret_value(_raw_configured_secret) else ""


def _resolve_session_secret_candidate() -> str:
    current_session_env = os.getenv("SESSION_SECRET_KEY")
    current_jwt_env = os.getenv("PORTAL_JWT_SECRET")
    if current_session_env != _INITIAL_ENV_SESSION_SECRET or current_jwt_env != _INITIAL_ENV_PORTAL_JWT_SECRET:
        return (current_session_env or current_jwt_env or "").strip()
    if isinstance(SECRET_KEY, str) and SECRET_KEY.strip():
        return SECRET_KEY.strip()
    return (current_session_env or current_jwt_env or "").strip()


def is_session_secret_configured(secret: str | None = None) -> bool:
    """Returns True iff a persistent, non-placeholder session secret (>= 32 chars) is configured."""
    candidate = secret if secret is not None else _resolve_session_secret_candidate()
    return _is_valid_secret_value(candidate)


def validate_session_secret(secret: str | None = None) -> str:
    """
    Validates and returns the configured persistent session secret (SESSION_SECRET_KEY or PORTAL_JWT_SECRET).
    Raises ValueError without exposing secret contents if missing, weak (<32 chars), or a placeholder.
    """
    candidate = (secret if secret is not None else _resolve_session_secret_candidate())
    if not _is_valid_secret_value(candidate):
        import logging
        logging.getLogger("Config").error(
            "Session secret validation failed: SESSION_SECRET_KEY / PORTAL_JWT_SECRET is missing or does not meet security requirements."
        )
        raise ValueError(
            "Persistent SESSION_SECRET_KEY or PORTAL_JWT_SECRET (>= 32 chars, non-placeholder) is required."
        )
    return candidate.strip()


def get_session_secret_key() -> str:
    """Returns the validated persistent session secret key or raises ValueError."""
    return validate_session_secret()

# OAuth2 Settings
DISCORD_CLIENT_ID = os.getenv("DISCORD_CLIENT_ID", "")
DISCORD_CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET", "")
DISCORD_REDIRECT_URI = os.getenv("DISCORD_REDIRECT_URI", "http://localhost:8000/auth/callback")

# Web Server Configuration
WEB_HOST = os.getenv("WEB_HOST", "localhost")
WEB_PORT = safe_int(os.getenv("WEB_PORT", "8000"), 8000)
WEB_URL = (os.getenv("WEB_URL") or os.getenv("NEXT_PUBLIC_APP_URL") or ("" if is_staging_mode() else "https://www.lunaris-guild.online")).strip()
ORACLE_SYNC_URL = os.getenv("ORACLE_SYNC_URL", "").strip()

# Canonical domain normalization: Prevent stale ahc-bot.vercel.app deployment from being used in production
if not is_staging_mode():
    if "ahc-bot.vercel.app" in WEB_URL:
        WEB_URL = "https://www.lunaris-guild.online"
    if "ahc-bot.vercel.app" in DISCORD_REDIRECT_URI:
        DISCORD_REDIRECT_URI = "https://www.lunaris-guild.online/auth/callback"

# Google Sheets Integration
GOOGLE_SHEET_ID = os.getenv("GOOGLE_SHEET_ID", "")
MASTER_ROSTER_SHEET_ID = os.getenv("MASTER_ROSTER_SHEET_ID", "" if is_staging_mode() else "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
GOOGLE_CREDS_FILE = os.getenv("GOOGLE_CREDS_FILE", "ahc-guild-bot-5206038101fc.json")

# Server-Side Reconciliation Write Gate (Safe First-Deployment Mode)
# STRICT SAFETY INVARIANT: Downstream Google Sheets writes and outbox completion
# are disabled by default on first deployment to prevent automated mutations before
# GodAdmin explicitly confirms the official CSV/Excel import.
ENABLE_SHEETS_SYNC_WRITES = os.getenv("ENABLE_SHEETS_SYNC_WRITES", "false").lower() in ("true", "1", "yes")
SAFE_FIRST_DEPLOYMENT_MODE = not ENABLE_SHEETS_SYNC_WRITES

# Gemini AI Vision
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_API_KEY_FALLBACK = os.getenv("GEMINI_API_KEY_FALLBACK", "").strip()


def get_gemini_api_keys() -> list:
    """Returns configured Gemini API keys in priority order with multi-key pool support."""
    keys = []
    # 1. Comma-separated pool (e.g. GEMINI_API_KEYS=key1,key2,key3)
    raw_pool = os.getenv("GEMINI_API_KEYS", "")
    if raw_pool:
        for part in raw_pool.split(","):
            p = part.strip()
            if p and p not in keys:
                keys.append(p)
    # 2. Individual key variables
    for var in ("GEMINI_API_KEY", "GEMINI_API_KEY_FALLBACK", "GEMINI_API_KEY_1", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3"):
        val = os.getenv(var, "").strip()
        if val and val not in keys:
            keys.append(val)
    return keys

# Valkyrie 5v5 PvP Event (RETIRED - Preserved for historical/backwards configuration compatibility)
PVP_5V5_CHANNEL_ID = safe_int(os.getenv("PVP_5V5_CHANNEL_ID", "1553368598658158664"), 1553368598658158664)
PVP_5V5_FORM_URL = os.getenv(
    "PVP_5V5_FORM_URL",
    "https://docs.google.com/forms/d/e/1FAIpQLSfPcY7JzNA4_NgeV0dacKTSt2UVFme0u4l8C0z7bZ3aaQtoow/viewform"
)

# Guild Auction Scraper & Google Sheet Sync
ENABLE_MESSAGE_CONTENT_INTENT = os.getenv("ENABLE_MESSAGE_CONTENT_INTENT", "true").lower() == "true"
GUILD_AUCTION_CHANNEL_ID = safe_int(os.getenv("GUILD_AUCTION_CHANNEL_ID", "1556068360784191588"), 1556068360784191588)
GUILD_AUCTION_SHEET_TAB = os.getenv("GUILD_AUCTION_SHEET_TAB", "Guild Auction")
ENABLE_GUILD_AUCTION = os.getenv("ENABLE_GUILD_AUCTION", "true").lower() == "true"

# Historical Master Roster Fixtures (1-based sheet row numbers to IGN)
DEFAULT_HISTORICAL_FIXTURES = {
    92: "FishTea吉",
    147: "SayMyName",
    148: "Kzhy",
    149: "Bellingham",
}


def get_historical_fixtures() -> dict[int, str]:
    """
    Returns the authoritative historical sheet row invariants.
    Can be overridden via ROSTER_FIXTURES_JSON environment variable:
    e.g. '{"92": "FishTea吉", "147": "SayMyName", "148": "Kzhy", "149": "Bellingham"}'
    """
    raw = os.getenv("ROSTER_FIXTURES_JSON", "").strip()
    if not raw:
        return dict(DEFAULT_HISTORICAL_FIXTURES)
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            fixtures: dict[int, str] = {}
            for k, v in parsed.items():
                try:
                    row_num = int(k)
                    if row_num > 0 and str(v).strip():
                        fixtures[row_num] = str(v).strip()
                except (ValueError, TypeError):
                    continue
            if fixtures:
                return fixtures
    except Exception as e:
        import logging
        logging.getLogger("Config").warning("Failed to parse ROSTER_FIXTURES_JSON: %s", e)
    return dict(DEFAULT_HISTORICAL_FIXTURES)


def validate_channel_config() -> dict[str, int]:
    """
    Validates configured Discord channel snowflakes fail-closed against invalid identifiers.
    Returns dictionary of channel name to validated integer snowflake.
    """
    channel_map = {
        "BOT_CHANNEL_ID": BOT_CHANNEL_ID,
        "JOB_AND_NAME_CHANGE_CHANNEL_ID": JOB_AND_NAME_CHANGE_CHANNEL_ID,
        "LOA_CHANNEL_ID": LOA_CHANNEL_ID,
        "ATTENDANCE_CHANNEL_ID": ATTENDANCE_CHANNEL_ID,
        "GUILD_MANAGEMENT_CHANNEL_ID": GUILD_MANAGEMENT_CHANNEL_ID,
        "WELCOME_CHANNEL_ID": WELCOME_CHANNEL_ID,
        "MEMBER_PORTAL_CHANNEL_ID": MEMBER_PORTAL_CHANNEL_ID,
        "GUILD_AUCTION_CHANNEL_ID": GUILD_AUCTION_CHANNEL_ID,
    }
    validated: dict[str, int] = {}
    for name, cid in channel_map.items():
        parsed = _parse_positive_int_id(cid)
        validated[name] = parsed
    return validated


def validate_staging_config() -> dict:
    """
    Validates complete staging configuration fail-closed before any bot login,
    guild-pruning actions, OAuth operations, or external service connections.
    Rejects missing, incomplete, or production-default identifiers.
    Returns dictionary of validated staging configuration or raises StagingConfigurationError.
    """
    errors = []

    # 1. Bot Token
    token = (os.getenv("DISCORD_BOT_TOKEN") or os.getenv("DISCORD_TOKEN") or "").strip()
    if not token or token == "your_discord_bot_token_here":
        errors.append("DISCORD_BOT_TOKEN is missing or set to placeholder.")

    # 2. Guild ID
    raw_guild_id = os.getenv("GUILD_ID")
    if not raw_guild_id or not raw_guild_id.strip():
        errors.append("GUILD_ID must be explicitly configured in staging mode (cannot fall back to production).")
    else:
        parsed_gid = _parse_positive_int_id(raw_guild_id)
        if parsed_gid <= 0:
            errors.append(f"GUILD_ID '{raw_guild_id}' is not a valid positive integer Discord snowflake.")
        elif parsed_gid in PRODUCTION_DISCORD_GUILD_IDS:
            errors.append(f"GUILD_ID cannot be set to production guild ({parsed_gid}) in staging mode.")

    # Allowed Guilds (if provided)
    raw_allowed = os.getenv("ALLOWED_GUILD_IDS")
    if raw_allowed and raw_allowed.strip():
        for part in raw_allowed.split(","):
            parsed_a = _parse_positive_int_id(part)
            if parsed_a in PRODUCTION_DISCORD_GUILD_IDS:
                errors.append(f"ALLOWED_GUILD_IDS contains production guild ({parsed_a}) in staging mode.")

    # 3. Officer & Member Roles
    raw_officer_role = os.getenv("OFFICER_ROLE_ID")
    officer_roles = get_officer_role_ids()
    if not officer_roles:
        errors.append("At least one explicit staging officer role must be configured (OFFICER_ROLE_ID or DISCORD_OFFICER_ROLE_IDS).")
    if raw_officer_role:
        parsed_or = _parse_positive_int_id(raw_officer_role)
        if parsed_or in PRODUCTION_DISCORD_ROLE_IDS:
            errors.append(f"OFFICER_ROLE_ID cannot use production role ID ({parsed_or}) in staging mode.")

    raw_member_role = os.getenv("MEMBER_ROLE_ID")
    if not raw_member_role or not raw_member_role.strip():
        errors.append("MEMBER_ROLE_ID must be explicitly configured in staging mode.")
    else:
        parsed_mr = _parse_positive_int_id(raw_member_role)
        if parsed_mr in PRODUCTION_DISCORD_ROLE_IDS:
            errors.append(f"MEMBER_ROLE_ID cannot use production role ID ({parsed_mr}) in staging mode.")
        elif parsed_mr <= 0:
            errors.append(f"MEMBER_ROLE_ID '{raw_member_role}' is not a valid positive integer.")

    # 4. Discord OAuth Application
    raw_client_id = os.getenv("DISCORD_CLIENT_ID", "").strip()
    if not raw_client_id or raw_client_id.lower().startswith("your_"):
        errors.append("DISCORD_CLIENT_ID must be explicitly configured in staging mode.")
    elif raw_client_id in PRODUCTION_DISCORD_CLIENT_IDS:
        errors.append("DISCORD_CLIENT_ID cannot be set to the production Discord client ID in staging mode.")

    raw_client_secret = os.getenv("DISCORD_CLIENT_SECRET", "").strip()
    if not raw_client_secret or raw_client_secret.lower().startswith("your_"):
        errors.append("DISCORD_CLIENT_SECRET must be explicitly configured in staging mode.")

    raw_redirect_uri = os.getenv("DISCORD_REDIRECT_URI", "").strip()
    if not raw_redirect_uri:
        errors.append("DISCORD_REDIRECT_URI must be explicitly configured in staging mode.")
    elif any(prod_host in raw_redirect_uri.lower() for prod_host in PRODUCTION_WEB_HOSTS):
        errors.append(f"DISCORD_REDIRECT_URI cannot point to production domain in staging mode: {raw_redirect_uri}")

    # 5. Website Base URL
    raw_web_url = (os.getenv("WEB_URL") or os.getenv("NEXT_PUBLIC_APP_URL") or "").strip()
    if not raw_web_url:
        errors.append("WEB_URL / NEXT_PUBLIC_APP_URL must be explicitly configured in staging mode.")
    elif any(prod_host in raw_web_url.lower() for prod_host in PRODUCTION_WEB_HOSTS):
        errors.append(f"WEB_URL / NEXT_PUBLIC_APP_URL cannot point to production domain in staging mode: {raw_web_url}")

    # 6. Supabase & Database Config
    raw_supabase_url = os.getenv("SUPABASE_URL", "").strip()
    if not raw_supabase_url or "[ref]" in raw_supabase_url.lower() or "placeholder" in raw_supabase_url.lower() or raw_supabase_url.lower().startswith("your_"):
        errors.append("SUPABASE_URL must be explicitly configured with a non-placeholder URL in staging mode.")
    elif any(pid in raw_supabase_url.lower() for pid in PRODUCTION_SUPABASE_PROJECT_IDS):
        errors.append(f"SUPABASE_URL cannot target production Supabase project in staging mode: {raw_supabase_url}")

    if os.getenv("ENABLE_POSTGRES", "false").lower() == "true":
        raw_db_url = os.getenv("DATABASE_URL", "").strip()
        if not raw_db_url or "[ref]" in raw_db_url.lower() or "[password]" in raw_db_url.lower():
            errors.append("DATABASE_URL must be configured with a valid DSN when ENABLE_POSTGRES is true in staging mode.")
        elif any(pid in raw_db_url.lower() for pid in PRODUCTION_SUPABASE_PROJECT_IDS):
            errors.append("DATABASE_URL cannot target production Supabase project in staging mode.")

    # 7. Google Sheets Config
    raw_roster_sheet = os.getenv("MASTER_ROSTER_SHEET_ID", "").strip()
    if not raw_roster_sheet:
        errors.append("MASTER_ROSTER_SHEET_ID must be explicitly configured in staging mode (cannot fall back to production).")
    elif raw_roster_sheet in PRODUCTION_MASTER_ROSTER_SHEET_IDS:
        errors.append(f"MASTER_ROSTER_SHEET_ID cannot target production Master Roster Sheet ({raw_roster_sheet}) in staging mode.")

    raw_google_sheet = os.getenv("GOOGLE_SHEET_ID", "").strip()
    if raw_google_sheet in PRODUCTION_MASTER_ROSTER_SHEET_IDS:
        errors.append(f"GOOGLE_SHEET_ID cannot target production Master Roster Sheet ({raw_google_sheet}) in staging mode.")

    # 8. Session Secret Key
    raw_session_secret = (os.getenv("SESSION_SECRET_KEY") or os.getenv("PORTAL_JWT_SECRET") or "").strip()
    if not is_session_secret_configured(raw_session_secret):
        errors.append("Persistent SESSION_SECRET_KEY (>= 32 chars, non-placeholder) is required in staging mode.")

    if errors:
        msg = "Staging configuration validation failed:\n  - " + "\n  - ".join(errors)
        import logging
        logging.getLogger("Config").error(msg)
        raise StagingConfigurationError(msg)

    return {
        "guild_id": _parse_positive_int_id(raw_guild_id),
        "officer_role_ids": officer_roles,
        "member_role_id": _parse_positive_int_id(raw_member_role),
        "client_id": raw_client_id,
        "redirect_uri": raw_redirect_uri,
        "web_url": raw_web_url,
    }

# Cloudflare R2 / S3 Disaster Recovery Settings
R2_ACCOUNT_ID = (os.getenv("R2_ACCOUNT_ID") or "").strip()
R2_ACCESS_KEY_ID = (os.getenv("R2_ACCESS_KEY_ID") or "").strip()
R2_SECRET_ACCESS_KEY = (os.getenv("R2_SECRET_ACCESS_KEY") or "").strip()
R2_BUCKET_NAME = (os.getenv("R2_BUCKET_NAME") or "lunaris-backups").strip()
BACKUP_ENCRYPTION_KEY = (os.getenv("BACKUP_ENCRYPTION_KEY") or "").strip()
ENABLE_BACKUP_SCHEDULER = os.getenv("ENABLE_BACKUP_SCHEDULER", "1").lower() in ("1", "true", "yes")

# Discord Officer Emergency Webhook
OFFICER_ALERT_WEBHOOK_URL = (os.getenv("OFFICER_ALERT_WEBHOOK_URL") or "").strip()


