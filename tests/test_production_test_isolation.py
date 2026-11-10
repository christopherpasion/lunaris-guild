"""
Regression test suite proving permanent test isolation.
Verifies that:
1. Direct psycopg2 connections, pools, and get_pg_connection fail closed if production
   Supabase project ID ('tfqhplolzyntugivmens') is detected.
2. Google Sheets mutations fail closed if production Master Roster sheet ID
   ('1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE') is targeted in test/staging.
3. validate_staging_config fail-closed rejection of production project ID and production sheet ID.
4. Bot dual-write paths fail closed without mutating production.
"""

import os
import sys
import pytest
from unittest.mock import patch, MagicMock

import config
import services.supabase_service as supabase_service
import services.sheets as sheets

PRODUCTION_PROJECT_ID = "tfqhplolzyntugivmens"
PRODUCTION_SHEET_ID = "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE"
DISPOSABLE_STAGING_SHEET_ID = "1uArTLErOlWqydv_so6VEw-jjMBPSwmIJ-NOLPsv-Ff4"


def test_get_pg_connection_rejects_production_project_in_test_mode(monkeypatch):
    """Verifies get_pg_connection raises RuntimeError if DATABASE_URL contains production project."""
    prod_dsn = f"postgresql://postgres.tfqhplolzyntugivmens:secret@aws-0-ap-southeast-1.pooler.supabase.com:6543/postgres"
    monkeypatch.setattr(supabase_service, "DATABASE_URL", prod_dsn)
    monkeypatch.setattr(supabase_service, "_pg_pool", None)

    with pytest.raises(RuntimeError, match="CRITICAL ISOLATION BREACH.*tfqhplolzyntugivmens"):
        supabase_service.get_pg_connection()


def test_get_pg_pool_rejects_production_project_in_test_mode(monkeypatch):
    """Verifies get_pg_pool raises RuntimeError if DATABASE_URL contains production project."""
    prod_dsn = f"postgresql://postgres.tfqhplolzyntugivmens:secret@aws-0-ap-southeast-1.pooler.supabase.com:6543/postgres"
    monkeypatch.setattr(supabase_service, "DATABASE_URL", prod_dsn)
    monkeypatch.setattr(supabase_service, "_pg_pool", None)

    with pytest.raises(RuntimeError, match="CRITICAL ISOLATION BREACH.*tfqhplolzyntugivmens"):
        supabase_service.get_pg_pool()


def test_psycopg2_connect_intercepted_on_production_dsn():
    """Verifies psycopg2.connect fails closed if connection string contains production project."""
    import psycopg2
    prod_dsn = f"postgresql://postgres.tfqhplolzyntugivmens:secret@aws-0-ap-southeast-1.pooler.supabase.com:6543/postgres"

    with pytest.raises(RuntimeError, match="CRITICAL ISOLATION BREACH.*tfqhplolzyntugivmens"):
        psycopg2.connect(prod_dsn)


def test_psycopg2_threaded_pool_intercepted_on_production_dsn():
    """Verifies psycopg2 ThreadedConnectionPool fails closed if DSN contains production project."""
    import psycopg2.pool
    prod_dsn = f"postgresql://postgres.tfqhplolzyntugivmens:secret@aws-0-ap-southeast-1.pooler.supabase.com:6543/postgres"

    with pytest.raises(RuntimeError, match="CRITICAL ISOLATION BREACH.*tfqhplolzyntugivmens"):
        psycopg2.pool.ThreadedConnectionPool(1, 2, dsn=prod_dsn)


def test_sheets_replace_roster_member_fails_closed_on_production_sheet():
    """Verifies replace_roster_member raises RuntimeError if targeting production sheet."""
    with pytest.raises(RuntimeError, match="CRITICAL ISOLATION BREACH.*1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE"):
        sheets.replace_roster_member(
            old_ign="OldPlayer",
            target_row=40,
            new_member_data={"ign": "NewPlayer", "class": "Paladin"},
            custom_sheet_id=PRODUCTION_SHEET_ID
        )


def test_sheets_add_new_roster_member_fails_closed_on_production_sheet():
    """Verifies add_new_roster_member_at_row raises RuntimeError if targeting production sheet."""
    with pytest.raises(RuntimeError, match="CRITICAL ISOLATION BREACH.*1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE"):
        sheets.add_new_roster_member_at_row(
            target_row=40,
            new_member_data={"ign": "NewPlayer", "class": "Paladin"},
            custom_sheet_id=PRODUCTION_SHEET_ID
        )


def test_validate_staging_config_rejects_production_supabase_url(monkeypatch):
    """Verifies config.validate_staging_config rejects production Supabase project in SUPABASE_URL."""
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "valid_staging_bot_token_1234567890")
    monkeypatch.setenv("GUILD_ID", "999999999999999999")
    monkeypatch.setenv("OFFICER_ROLE_ID", "888888888888888888")
    monkeypatch.setenv("MEMBER_ROLE_ID", "777777777777777777")
    monkeypatch.setenv("DISCORD_CLIENT_ID", "666666666666666666")
    monkeypatch.setenv("DISCORD_CLIENT_SECRET", "valid_staging_secret_12345")
    monkeypatch.setenv("DISCORD_REDIRECT_URI", "https://staging.lunaris.internal/auth/callback")
    monkeypatch.setenv("WEB_URL", "https://staging.lunaris.internal")
    monkeypatch.setenv("SESSION_SECRET_KEY", "staging_secret_key_at_least_32_characters_long_12345")
    monkeypatch.setenv("MASTER_ROSTER_SHEET_ID", DISPOSABLE_STAGING_SHEET_ID)

    # Inject production Supabase URL
    monkeypatch.setenv("SUPABASE_URL", f"https://{PRODUCTION_PROJECT_ID}.supabase.co")

    with pytest.raises(config.StagingConfigurationError, match="SUPABASE_URL cannot target production Supabase project"):
        config.validate_staging_config()


def test_validate_staging_config_rejects_production_database_url(monkeypatch):
    """Verifies config.validate_staging_config rejects production Supabase project in DATABASE_URL."""
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "valid_staging_bot_token_1234567890")
    monkeypatch.setenv("GUILD_ID", "999999999999999999")
    monkeypatch.setenv("OFFICER_ROLE_ID", "888888888888888888")
    monkeypatch.setenv("MEMBER_ROLE_ID", "777777777777777777")
    monkeypatch.setenv("DISCORD_CLIENT_ID", "666666666666666666")
    monkeypatch.setenv("DISCORD_CLIENT_SECRET", "valid_staging_secret_12345")
    monkeypatch.setenv("DISCORD_REDIRECT_URI", "https://staging.lunaris.internal/auth/callback")
    monkeypatch.setenv("WEB_URL", "https://staging.lunaris.internal")
    monkeypatch.setenv("SESSION_SECRET_KEY", "staging_secret_key_at_least_32_characters_long_12345")
    monkeypatch.setenv("SUPABASE_URL", "https://eyevqyxslwlwwvotewuf.supabase.co")
    monkeypatch.setenv("ENABLE_POSTGRES", "true")
    monkeypatch.setenv("MASTER_ROSTER_SHEET_ID", DISPOSABLE_STAGING_SHEET_ID)

    # Inject production DATABASE_URL
    monkeypatch.setenv("DATABASE_URL", f"postgresql://postgres.{PRODUCTION_PROJECT_ID}:secret@aws-0-ap-southeast-1.pooler.supabase.com:6543/postgres")

    with pytest.raises(config.StagingConfigurationError, match="DATABASE_URL cannot target production Supabase project"):
        config.validate_staging_config()


def test_validate_staging_config_rejects_production_master_roster_sheet(monkeypatch):
    """Verifies config.validate_staging_config rejects production Master Roster Sheet ID."""
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "valid_staging_bot_token_1234567890")
    monkeypatch.setenv("GUILD_ID", "999999999999999999")
    monkeypatch.setenv("OFFICER_ROLE_ID", "888888888888888888")
    monkeypatch.setenv("MEMBER_ROLE_ID", "777777777777777777")
    monkeypatch.setenv("DISCORD_CLIENT_ID", "666666666666666666")
    monkeypatch.setenv("DISCORD_CLIENT_SECRET", "valid_staging_secret_12345")
    monkeypatch.setenv("DISCORD_REDIRECT_URI", "https://staging.lunaris.internal/auth/callback")
    monkeypatch.setenv("WEB_URL", "https://staging.lunaris.internal")
    monkeypatch.setenv("SESSION_SECRET_KEY", "staging_secret_key_at_least_32_characters_long_12345")
    monkeypatch.setenv("SUPABASE_URL", "https://eyevqyxslwlwwvotewuf.supabase.co")
    monkeypatch.setenv("ENABLE_POSTGRES", "false")

    # Inject production Master Roster Sheet ID
    monkeypatch.setenv("MASTER_ROSTER_SHEET_ID", PRODUCTION_SHEET_ID)

    with pytest.raises(config.StagingConfigurationError, match="MASTER_ROSTER_SHEET_ID cannot target production Master Roster Sheet"):
        config.validate_staging_config()


def test_unmocked_dual_write_fails_closed_before_production_mutation(monkeypatch):
    """
    Verifies that if add_new_roster_member_at_row runs and attempts to dual-write
    while DATABASE_URL points to production, it fails closed before any database write.
    """
    prod_dsn = f"postgresql://postgres.{PRODUCTION_PROJECT_ID}:secret@aws-0-ap-southeast-1.pooler.supabase.com:6543/postgres"
    monkeypatch.setattr(supabase_service, "DATABASE_URL", prod_dsn)
    monkeypatch.setattr(supabase_service, "_pg_pool", None)

    # Even if sheets client is mocked to target disposable sheet:
    with patch("services.sheets.get_gspread_client") as mock_client:
        sh = MagicMock()
        ws = MagicMock()
        ws.get_values.return_value = [[""]]  # vacant row
        sh.worksheet.return_value = ws
        mock_client.return_value.open_by_key.return_value = sh

        # Calling sync_member_profile_to_supabase directly must raise RuntimeError
        with pytest.raises(RuntimeError, match="CRITICAL ISOLATION BREACH.*tfqhplolzyntugivmens"):
            supabase_service.sync_member_profile_to_supabase("UnmockedRecruit", {"class": "High Wizard"})


def test_standard_pytest_neutralizes_production_env_vars():
    """Verifies that test environment cannot silently inherit production credentials."""
    assert PRODUCTION_PROJECT_ID not in os.environ.get("DATABASE_URL", "")
    assert os.environ.get("SUPABASE_DB_PASS", "") == ""
    assert getattr(config, "MASTER_ROSTER_SHEET_ID", "") == DISPOSABLE_STAGING_SHEET_ID
    assert getattr(config, "MASTER_ROSTER_SHEET_ID", "") != PRODUCTION_SHEET_ID


def test_socket_boundary_blocks_external_endpoints():
    """Verifies that low-level socket connections to external database or Google hosts are blocked."""
    import socket
    s = socket.socket()
    with pytest.raises(RuntimeError, match="External network connection blocked during unit test"):
        s.connect(("aws-0-ap-southeast-1.pooler.supabase.com", 6543))


def test_explicit_test_runner_initialization_fails_closed_on_production_dsn(monkeypatch):
    """
    Verifies that explicit test runner initialization (LUNARIS_TEST_MODE=true or ENVIRONMENT=test)
    categorically fails closed if DATABASE_URL targets production Supabase project.
    """
    monkeypatch.setenv("LUNARIS_TEST_MODE", "true")
    monkeypatch.setenv("ENVIRONMENT", "test")

    prod_dsn = f"postgresql://postgres.{PRODUCTION_PROJECT_ID}:secret@aws-0-ap-southeast-1.pooler.supabase.com:6543/postgres"
    monkeypatch.setattr(supabase_service, "DATABASE_URL", prod_dsn)
    monkeypatch.setattr(supabase_service, "_pg_pool", None)

    with pytest.raises(RuntimeError, match="CRITICAL ISOLATION BREACH.*tfqhplolzyntugivmens"):
        supabase_service.get_pg_connection()


def test_normal_production_bot_process_allows_authorized_database(monkeypatch):
    """
    Verifies that a normal production-mode bot process (LUNARIS_TEST_MODE unset,
    PYTEST_CURRENT_TEST unset, ENVIRONMENT=production) allows authorized production
    database connection targets without false-positive isolation failures.
    """
    monkeypatch.delenv("LUNARIS_TEST_MODE", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "production")

    prod_target = f"postgresql://postgres.{PRODUCTION_PROJECT_ID}:secret@aws-0-ap-southeast-1.pooler.supabase.com:6543/postgres"

    # assert_database_target_allowed must NOT raise in production mode
    supabase_service.assert_database_target_allowed(prod_target, context="production verification")
    assert not supabase_service.is_test_environment()


def test_link_existing_member_discord_id_sql_fails_closed_on_production_dsn(monkeypatch):
    """
    Verifies link_existing_member_discord_id_sql re-raises CRITICAL ISOLATION BREACH
    when targeted with production credentials, preventing silent execution.
    """
    prod_dsn = f"postgresql://postgres.{PRODUCTION_PROJECT_ID}:secret@aws-0-ap-southeast-1.pooler.supabase.com:6543/postgres"
    monkeypatch.setattr(supabase_service, "DATABASE_URL", prod_dsn)
    monkeypatch.setattr(supabase_service, "_pg_pool", None)

    with pytest.raises(RuntimeError, match="CRITICAL ISOLATION BREACH.*tfqhplolzyntugivmens"):
        supabase_service.link_existing_member_discord_id_sql(
            member_id="1833915b-3cbb-4d31-867b-5d87151c9a90",
            discord_id="541219461890572288",
            discord_name="Leaf"
        )


def test_find_existing_member_by_ign_fails_closed_on_production_dsn(monkeypatch):
    """
    Verifies find_existing_member_by_ign re-raises CRITICAL ISOLATION BREACH
    when targeted with production credentials.
    """
    prod_dsn = f"postgresql://postgres.{PRODUCTION_PROJECT_ID}:secret@aws-0-ap-southeast-1.pooler.supabase.com:6543/postgres"
    monkeypatch.setattr(supabase_service, "DATABASE_URL", prod_dsn)
    monkeypatch.setattr(supabase_service, "_pg_pool", None)

    with pytest.raises(RuntimeError, match="CRITICAL ISOLATION BREACH.*tfqhplolzyntugivmens"):
        supabase_service.find_existing_member_by_ign("Floor")


def test_sheets_mutation_fails_closed_under_test_runner(monkeypatch):
    """
    Verifies that _guard_sheets_mutation detects explicit test mode and fails closed
    against modifying the production Master Roster Sheet.
    """
    monkeypatch.setenv("LUNARIS_TEST_MODE", "true")
    monkeypatch.setenv("ENVIRONMENT", "test")

    with pytest.raises(RuntimeError, match="CRITICAL ISOLATION BREACH.*1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE"):
        sheets._guard_sheets_mutation(PRODUCTION_SHEET_ID, "test_operation")


