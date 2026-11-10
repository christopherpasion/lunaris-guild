#!/usr/bin/env python3
"""
scripts/staging_preflight.py
============================
LUNARIS — Phase 5: Staging Integration Preflight Validator
Offline, zero-network security and configuration verification utility.

Verifies:
1. Environment mode (ENVIRONMENT=staging / APP_ENV=staging).
2. Supabase project identity exclusively matching 'eyevqyxslwlwwvotewuf'.
3. Complete isolation from production identifiers (Guild ID, Client ID, Role IDs, Web domain).
4. Web and bot configuration alignment to the same isolated Supabase project.
5. Detection of placeholder status vs production-ready credentials.

STRICT BOUNDARY: Strictly local/offline. Never connects to Discord Gateway,
Supabase API, PostgreSQL, or web servers. Never prints secret contents.
"""

import sys
import os
import re
import argparse
from typing import Dict, List, Any, Optional

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# Constants & Canonical Identifiers
TARGET_STAGING_PROJECT_REF = "eyevqyxslwlwwvotewuf"
EXPECTED_SUPABASE_URL = f"https://{TARGET_STAGING_PROJECT_REF}.supabase.co"
EXPECTED_POOLER_HOST = "aws-0-ap-southeast-1.pooler.supabase.com"
EXPECTED_POOLER_USER = f"postgres.{TARGET_STAGING_PROJECT_REF}"

# Production Identifiers (Strictly Prohibited in Staging)
PRODUCTION_DISCORD_GUILD_IDS = frozenset({1313387745241989181})
PRODUCTION_DISCORD_CLIENT_IDS = frozenset({"1556140913510711296"})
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
PRODUCTION_DOMAINS = (
    "lunaris-guild.online",
    "www.lunaris-guild.online",
    "lunaris-olive.vercel.app",
)

PLACEHOLDER_MARKERS = (
    "placeholder",
    "[staging",
    "_placeholder",
    "your_",
    "changeme",
    "replace",
    "00000000",
)


def is_placeholder(val: Optional[str]) -> bool:
    """Returns True if the string value contains obvious placeholder markers."""
    if not val or not isinstance(val, str):
        return True
    s = val.strip().lower()
    return any(marker in s for marker in PLACEHOLDER_MARKERS)


def parse_env_file(filepath: str) -> Dict[str, str]:
    """Parses a key-value .env file without modifying the current process environment."""
    env: Dict[str, str] = {}
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"Environment file not found: {filepath}")
    with open(filepath, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip("\"'")
                env[k] = v
    return env


def mask_secret(val: Optional[str], placeholder_allowed: bool = False) -> str:
    """Returns a redacted descriptive fingerprint of a secret value."""
    if not val:
        return "[MISSING]"
    if is_placeholder(val):
        return "[PLACEHOLDER PENDING OPERATOR CONFIGURATION]"
    length = len(val)
    return f"[CONFIGURED ({length} chars)]"


def run_preflight(
    env_source: Dict[str, str],
    is_template_mode: bool = False
) -> Dict[str, Any]:
    """
    Executes the full offline preflight evaluation against an environment dictionary.
    Returns structured results with pass/blocked status, check details, and remaining operator actions.
    """
    errors: List[str] = []
    warnings: List[str] = []
    checks: List[Dict[str, str]] = []
    pending_actions: List[str] = []

    def get(k: str, default: str = "") -> str:
        return env_source.get(k, default).strip()

    # 1. Environment Mode Check
    env_mode = (get("ENVIRONMENT") or get("APP_ENV") or get("NEXT_PUBLIC_ENVIRONMENT")).lower()
    if env_mode == "staging":
        checks.append({"check": "Environment Mode", "status": "PASS", "detail": f"Mode='{env_mode}' (Staging guards active)"})
    else:
        errors.append(f"Invalid environment mode '{env_mode}'. Must be 'staging'.")
        checks.append({"check": "Environment Mode", "status": "FAIL", "detail": f"Mode='{env_mode}'"})

    # 2. Supabase Project Identity Checks
    supabase_url = get("SUPABASE_URL")
    next_supabase_url = get("NEXT_PUBLIC_SUPABASE_URL")

    if supabase_url == EXPECTED_SUPABASE_URL:
        checks.append({"check": "SUPABASE_URL Identity", "status": "PASS", "detail": f"Target project '{TARGET_STAGING_PROJECT_REF}' confirmed"})
    else:
        errors.append(f"SUPABASE_URL must match staging project '{TARGET_STAGING_PROJECT_REF}', got '{supabase_url}'.")
        checks.append({"check": "SUPABASE_URL Identity", "status": "FAIL", "detail": supabase_url})

    if next_supabase_url == EXPECTED_SUPABASE_URL:
        checks.append({"check": "NEXT_PUBLIC_SUPABASE_URL Identity", "status": "PASS", "detail": "Aligned with server SUPABASE_URL"})
    else:
        errors.append(f"NEXT_PUBLIC_SUPABASE_URL must match staging project '{TARGET_STAGING_PROJECT_REF}', got '{next_supabase_url}'.")
        checks.append({"check": "NEXT_PUBLIC_SUPABASE_URL Identity", "status": "FAIL", "detail": next_supabase_url})

    # PostgreSQL / Staging Database Integration Checks
    raw_enable_pg = get("ENABLE_POSTGRES").lower()
    enable_pg = raw_enable_pg == "true"
    db_url = get("DATABASE_URL")
    db_host = get("SUPABASE_DB_HOST")
    db_user = get("SUPABASE_DB_USER")

    if enable_pg:
        checks.append({"check": "ENABLE_POSTGRES Flag", "status": "PASS", "detail": "PostgreSQL enabled (SQLite fallback disabled)"})
    else:
        if is_template_mode:
            checks.append({"check": "ENABLE_POSTGRES Flag", "status": "PENDING", "detail": f"ENABLE_POSTGRES='{raw_enable_pg}'"})
        else:
            errors.append("ENABLE_POSTGRES must be 'true' in staging integration (bot cannot fall back to local SQLite).")
            checks.append({"check": "ENABLE_POSTGRES Flag", "status": "FAIL", "detail": "Disabled / fallback to SQLite"})

    # Check DATABASE_URL Scope, Scheme, and TLS
    if not db_url:
        if is_template_mode:
            checks.append({"check": "DATABASE_URL Scope & TLS", "status": "PENDING", "detail": "[MISSING]"})
        else:
            errors.append("DATABASE_URL is missing in staging integration mode.")
            checks.append({"check": "DATABASE_URL Scope & TLS", "status": "FAIL", "detail": "[MISSING]"})
    elif is_placeholder(db_url) or any(marker in db_url.lower() for marker in ["[password]", "[your-password]", "<password>"]):
        if is_template_mode:
            checks.append({"check": "DATABASE_URL Scope & TLS", "status": "PENDING", "detail": "[PLACEHOLDER PENDING OPERATOR PASSWORD]"})
        else:
            errors.append("DATABASE_URL contains unpopulated password placeholder.")
            checks.append({"check": "DATABASE_URL Scope & TLS", "status": "FAIL", "detail": "[PASSWORD PLACEHOLDER]"})
            pending_actions.append("Configure staging PostgreSQL password in DATABASE_URL.")
    else:
        # Check scheme
        if not (db_url.startswith("postgresql://") or db_url.startswith("postgres://")):
            errors.append("DATABASE_URL must start with 'postgresql://' or 'postgres://'.")
            checks.append({"check": "DATABASE_URL Scheme", "status": "FAIL", "detail": "Invalid scheme"})

        # Check structural DSN syntax (catches unencoded special characters in passwords)
        try:
            from services.supabase_service import validate_postgres_dsn
            validate_postgres_dsn(db_url)
            checks.append({"check": "DATABASE_URL Structural Syntax", "status": "PASS", "detail": "Valid PostgreSQL DSN syntax"})
        except Exception as dsn_err:
            errors.append(f"DATABASE_URL structure is invalid: {dsn_err}")
            checks.append({"check": "DATABASE_URL Structural Syntax", "status": "FAIL", "detail": "Malformed DSN"})

        # Check target project ref
        if TARGET_STAGING_PROJECT_REF in db_url.lower():
            checks.append({"check": "DATABASE_URL Project Scope", "status": "PASS", "detail": f"Scoped to staging '{TARGET_STAGING_PROJECT_REF}'"})
        else:
            errors.append(f"DATABASE_URL does not reference staging project '{TARGET_STAGING_PROJECT_REF}'.")
            checks.append({"check": "DATABASE_URL Project Scope", "status": "FAIL", "detail": "Missing project ref"})

        # Check TLS requirement (sslmode=require)
        if "sslmode=" in db_url.lower():
            checks.append({"check": "DATABASE_URL TLS Enforcement", "status": "PASS", "detail": "TLS sslmode parameter present"})
        else:
            errors.append("DATABASE_URL lacks required TLS (must include 'sslmode=require').")
            checks.append({"check": "DATABASE_URL TLS Enforcement", "status": "FAIL", "detail": "Missing sslmode=require"})

    if db_host:
        if db_host in (EXPECTED_POOLER_HOST, f"db.{TARGET_STAGING_PROJECT_REF}.supabase.co"):
            checks.append({"check": "SUPABASE_DB_HOST", "status": "PASS", "detail": db_host})
        else:
            errors.append(f"SUPABASE_DB_HOST '{db_host}' does not match expected staging host ('{EXPECTED_POOLER_HOST}' or 'db.{TARGET_STAGING_PROJECT_REF}.supabase.co').")
            checks.append({"check": "SUPABASE_DB_HOST", "status": "FAIL", "detail": db_host})

    if db_user:
        if db_user in (EXPECTED_POOLER_USER, "postgres"):
            checks.append({"check": "SUPABASE_DB_USER", "status": "PASS", "detail": db_user})
        else:
            errors.append(f"SUPABASE_DB_USER '{db_user}' does not match expected user ('{EXPECTED_POOLER_USER}' or 'postgres').")
            checks.append({"check": "SUPABASE_DB_USER", "status": "FAIL", "detail": db_user})

    # 3. Production Isolation Guardrails (Fail-Closed)
    guild_id_raw = get("GUILD_ID")
    parsed_gid = int(guild_id_raw) if guild_id_raw.isdigit() else 0
    if parsed_gid in PRODUCTION_DISCORD_GUILD_IDS:
        errors.append(f"GUILD_ID cannot be set to production guild ({parsed_gid}) in staging!")
        checks.append({"check": "Production Guild Isolation", "status": "FAIL", "detail": "Production Guild ID detected"})
    elif parsed_gid > 0:
        checks.append({"check": "Production Guild Isolation", "status": "PASS", "detail": f"Staging Guild ID {parsed_gid} is isolated"})
    else:
        checks.append({"check": "Production Guild Isolation", "status": "PENDING" if is_template_mode else "FAIL", "detail": "Placeholder / unconfigured"})
        if not is_template_mode:
            errors.append("Explicit, non-production GUILD_ID snowflake required.")
        pending_actions.append("Create dedicated Discord Staging Test Server and set GUILD_ID.")

    # Discord OAuth Client ID
    client_id = get("DISCORD_CLIENT_ID")
    if client_id in PRODUCTION_DISCORD_CLIENT_IDS:
        errors.append("DISCORD_CLIENT_ID matches production Discord application!")
        checks.append({"check": "Discord Client ID Isolation", "status": "FAIL", "detail": "Production Client ID detected"})
    elif client_id and not is_placeholder(client_id):
        checks.append({"check": "Discord Client ID Isolation", "status": "PASS", "detail": "Non-production Client ID configured"})
    else:
        checks.append({"check": "Discord Client ID Isolation", "status": "PENDING" if is_template_mode else "FAIL", "detail": "Placeholder / unconfigured"})
        if not is_template_mode:
            errors.append("Dedicated staging DISCORD_CLIENT_ID required.")
        pending_actions.append("Create dedicated Staging Discord Application and set DISCORD_CLIENT_ID.")

    # Officer & Member Role Isolation
    for role_key in ("OFFICER_ROLE_ID", "MEMBER_ROLE_ID"):
        val = get(role_key)
        parsed_role = int(val) if val.isdigit() else 0
        if parsed_role in PRODUCTION_DISCORD_ROLE_IDS:
            errors.append(f"{role_key} uses production role ID ({parsed_role})!")
            checks.append({"check": f"{role_key} Isolation", "status": "FAIL", "detail": "Production Role ID detected"})
        elif parsed_role > 0:
            checks.append({"check": f"{role_key} Isolation", "status": "PASS", "detail": f"Staging Role ID {parsed_role}"})
        else:
            checks.append({"check": f"{role_key} Isolation", "status": "PENDING" if is_template_mode else "FAIL", "detail": "Placeholder / unconfigured"})
            if not is_template_mode:
                errors.append(f"{role_key} must be configured with a non-production role snowflake.")
            pending_actions.append(f"Create test server role and set {role_key}.")

    # Domain Isolation (Web URL & OAuth Redirect)
    web_url = (get("WEB_URL") or get("NEXT_PUBLIC_APP_URL")).lower()
    redirect_uri = get("DISCORD_REDIRECT_URI").lower()

    if any(prod_domain in web_url for prod_domain in PRODUCTION_DOMAINS):
        errors.append(f"WEB_URL points to production domain: {web_url}")
        checks.append({"check": "Web URL Isolation", "status": "FAIL", "detail": web_url})
    elif web_url:
        checks.append({"check": "Web URL Isolation", "status": "PASS", "detail": web_url})
    else:
        errors.append("WEB_URL / NEXT_PUBLIC_APP_URL is empty.")

    if any(prod_domain in redirect_uri for prod_domain in PRODUCTION_DOMAINS):
        errors.append(f"DISCORD_REDIRECT_URI points to production domain: {redirect_uri}")
        checks.append({"check": "OAuth Redirect Isolation", "status": "FAIL", "detail": redirect_uri})
    elif redirect_uri:
        checks.append({"check": "OAuth Redirect Isolation", "status": "PASS", "detail": redirect_uri})
    else:
        errors.append("DISCORD_REDIRECT_URI is empty.")

    # 4. Credential & Placeholder Audit (Zero Secret Printing)
    credentials_to_audit = [
        ("DISCORD_BOT_TOKEN", get("DISCORD_BOT_TOKEN"), "Staging Discord Bot Token"),
        ("SUPABASE_KEY", get("SUPABASE_KEY"), "Staging Supabase Anon Key"),
        ("SUPABASE_SERVICE_ROLE_KEY", get("SUPABASE_SERVICE_ROLE_KEY"), "Staging Supabase Service Role Key"),
        ("DISCORD_CLIENT_SECRET", get("DISCORD_CLIENT_SECRET"), "Staging Discord Client Secret"),
        ("SESSION_SECRET_KEY", get("SESSION_SECRET_KEY"), "Staging Session Secret Key"),
    ]

    for cred_key, cred_val, cred_label in credentials_to_audit:
        status_masked = mask_secret(cred_val, placeholder_allowed=is_template_mode)
        if is_placeholder(cred_val):
            checks.append({"check": f"Credential: {cred_label}", "status": "PENDING" if is_template_mode else "BLOCKED", "detail": status_masked})
            pending_actions.append(f"Obtain and configure {cred_label} ({cred_key}).")
            if not is_template_mode:
                errors.append(f"{cred_key} contains unpopulated placeholder.")
        elif cred_key == "SESSION_SECRET_KEY" and len(cred_val) < 32:
            errors.append("SESSION_SECRET_KEY must be at least 32 characters.")
            checks.append({"check": f"Credential: {cred_label}", "status": "FAIL", "detail": "Length < 32"})
        else:
            checks.append({"check": f"Credential: {cred_label}", "status": "PASS", "detail": status_masked})

    # Summary Determination
    if errors and not (is_template_mode and all("placeholder" in e.lower() or "required" in e.lower() or "configured" in e.lower() for e in errors)):
        overall_status = "BLOCKED"
    elif is_template_mode:
        overall_status = "TEMPLATE_VALID"
    elif pending_actions:
        overall_status = "BLOCKED"
    else:
        overall_status = "PASS"

    return {
        "status": overall_status,
        "is_template_mode": is_template_mode,
        "project_reference": TARGET_STAGING_PROJECT_REF,
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
        "pending_operator_actions": list(dict.fromkeys(pending_actions)),
    }


def main():
    parser = argparse.ArgumentParser(description="LUNARIS Staging Integration Preflight Validator")
    parser.add_argument("--env-file", type=str, default="", help="Path to staging .env file to validate")
    parser.add_argument("--template", action="store_true", help="Validate template syntax without requiring live credentials")
    parser.add_argument("--json", action="store_true", help="Output results in JSON format")
    parser.add_argument("--quiet", action="store_true", help="Exit code only (0 on PASS/TEMPLATE_VALID, 1 on BLOCKED)")

    args = parser.parse_args()

    # Determine environment source
    env_source: Dict[str, str] = {}
    source_name = ""

    if args.env_file:
        source_name = args.env_file
        try:
            env_source = parse_env_file(args.env_file)
        except Exception as e:
            if not args.quiet:
                print(f"❌ Error loading env file '{args.env_file}': {e}", file=sys.stderr)
            sys.exit(1)
    elif os.path.exists(".env.staging"):
        source_name = ".env.staging"
        env_source = parse_env_file(".env.staging")
    elif args.template and os.path.exists(".env.staging.template"):
        source_name = ".env.staging.template"
        env_source = parse_env_file(".env.staging.template")
    else:
        source_name = "Active Process Environment (os.environ)"
        env_source = dict(os.environ)

    report = run_preflight(env_source, is_template_mode=args.template)

    if args.json:
        import json
        print(json.dumps(report, indent=2))
        sys.exit(0 if report["status"] in ("PASS", "TEMPLATE_VALID") else 1)

    if not args.quiet:
        print("==============================================================================")
        print("LUNARIS — STAGING INTEGRATION PREFLIGHT REPORT")
        print("==============================================================================")
        print(f"Target Staging Project : {TARGET_STAGING_PROJECT_REF} (Singapore)")
        print(f"Configuration Source   : {source_name}")
        print(f"Evaluation Mode        : {'TEMPLATE VERIFICATION' if args.template else 'LIVE READINESS'}")
        print(f"Overall Status         : {report['status']}")
        print("------------------------------------------------------------------------------")
        print("PREFLIGHT CHECKS:")
        for c in report["checks"]:
            mark = "✅" if c["status"] == "PASS" else ("ℹ️" if c["status"] == "PENDING" else "❌")
            print(f"  {mark} {c['check']:<32} [{c['status']}] {c['detail']}")

        if report["errors"]:
            print("------------------------------------------------------------------------------")
            print("BLOCKING DEFECTS:")
            for err in report["errors"]:
                print(f"  ❌ {err}")

        if report["pending_operator_actions"]:
            print("------------------------------------------------------------------------------")
            print("PENDING OPERATOR SETUP ACTIONS:")
            for action in report["pending_operator_actions"]:
                print(f"  👉 {action}")

        print("==============================================================================")

    sys.exit(0 if report["status"] in ("PASS", "TEMPLATE_VALID") else 1)


if __name__ == "__main__":
    main()
