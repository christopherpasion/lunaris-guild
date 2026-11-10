"""
tests/test_staging_configuration_safety.py
=========================================
LUNARIS — PHASE 5: Staging Configuration Safety Guardrails Suite
Verifies:
1. Fail-closed validation for staging environment mode.
2. Rejection of production defaults (Guild ID, Role IDs, OAuth Client ID, Web URL, Database URL).
3. Complete synthetic staging configuration acceptance.
4. Prevention of external Discord Gateway / Supabase connection attempts when staging config is invalid.
5. Strict preservation of existing production configuration behavior.
"""

import os
import sys
import pytest
from unittest.mock import AsyncMock, patch

import config
import bot as bot_module
from services import supabase_service


@pytest.fixture(autouse=True)
def clean_config_env(monkeypatch):
    """Resets environment variables to a clean state for each test."""
    # Store initial state
    orig_env = os.environ.copy()
    yield
    # Restore original environment
    os.environ.clear()
    os.environ.update(orig_env)


class TestStagingModeDetection:
    """Verifies environment-mode resolution conventions."""

    def test_staging_mode_detection_via_environment_var(self, monkeypatch):
        monkeypatch.setenv("ENVIRONMENT", "staging")
        monkeypatch.delenv("APP_ENV", raising=False)
        assert config.is_staging_mode() is True

        monkeypatch.setenv("ENVIRONMENT", "STAGING")
        assert config.is_staging_mode() is True

    def test_staging_mode_detection_via_app_env(self, monkeypatch):
        monkeypatch.delenv("ENVIRONMENT", raising=False)
        monkeypatch.setenv("APP_ENV", "staging")
        assert config.is_staging_mode() is True

    def test_staging_mode_detection_via_cli_flag(self, monkeypatch):
        import sys
        monkeypatch.setattr(sys, "argv", ["bot.py", "--staging"])
        monkeypatch.setenv("ENVIRONMENT", "staging")
        assert config.is_staging_mode() is True

    def test_non_staging_modes(self, monkeypatch):
        for mode in ("production", "development", "test", "", None):
            if mode is None:
                monkeypatch.delenv("ENVIRONMENT", raising=False)
                monkeypatch.delenv("APP_ENV", raising=False)
            else:
                monkeypatch.setenv("ENVIRONMENT", mode)
                monkeypatch.delenv("APP_ENV", raising=False)
            assert config.is_staging_mode() is False


class TestStagingFailClosedValidation:
    """Verifies that missing or production-default identifiers in staging fail closed."""

    def test_missing_staging_guild_id_fails_closed(self, monkeypatch):
        monkeypatch.setenv("ENVIRONMENT", "staging")
        monkeypatch.delenv("GUILD_ID", raising=False)
        monkeypatch.delenv("ALLOWED_GUILD_IDS", raising=False)

        # In staging, missing GUILD_ID must NOT silently fall back to DEFAULT_GUILD_ID
        with pytest.raises(config.StagingConfigurationError) as exc_info:
            config.validate_guild_config()
        assert "Explicit, non-production GUILD_ID is required" in str(exc_info.value)

        with pytest.raises(config.StagingConfigurationError) as exc_info2:
            config.validate_staging_config()
        assert "GUILD_ID must be explicitly configured" in str(exc_info2.value)

    def test_production_guild_id_rejected_in_staging(self, monkeypatch):
        monkeypatch.setenv("ENVIRONMENT", "staging")
        monkeypatch.setenv("GUILD_ID", str(config.DEFAULT_GUILD_ID))  # 1313387745241989181

        with pytest.raises(config.StagingConfigurationError) as exc_info:
            config.validate_guild_config()
        assert "cannot be set to production guild" in str(exc_info.value)

        with pytest.raises(config.StagingConfigurationError) as exc_info2:
            config.validate_staging_config()
        assert "cannot be set to production guild" in str(exc_info2.value)

    def test_production_allowed_guild_ids_rejected_in_staging(self, monkeypatch):
        monkeypatch.setenv("ENVIRONMENT", "staging")
        synthetic_staging_guild = 999111222333444555
        monkeypatch.setenv("GUILD_ID", str(synthetic_staging_guild))
        monkeypatch.setenv("ALLOWED_GUILD_IDS", f"{synthetic_staging_guild},{config.DEFAULT_GUILD_ID}")

        with pytest.raises(config.StagingConfigurationError) as exc_info:
            config.validate_guild_config()
        assert "ALLOWED_GUILD_IDS contains production guild" in str(exc_info.value)

    def test_production_role_ids_rejected_in_staging(self, monkeypatch):
        monkeypatch.setenv("ENVIRONMENT", "staging")
        # Production officer role
        monkeypatch.setenv("OFFICER_ROLE_ID", "1313389172643463209")
        # Production member role
        monkeypatch.setenv("MEMBER_ROLE_ID", "1526892371487227924")

        with pytest.raises(config.StagingConfigurationError) as exc_info:
            config.validate_staging_config()
        err_msg = str(exc_info.value)
        assert "OFFICER_ROLE_ID cannot use production role ID" in err_msg
        assert "MEMBER_ROLE_ID cannot use production role ID" in err_msg

    def test_production_legacy_roles_not_injected_in_staging(self, monkeypatch):
        monkeypatch.setenv("ENVIRONMENT", "staging")
        monkeypatch.delenv("DISCORD_OFFICER_ROLE_IDS", raising=False)
        monkeypatch.delenv("LEGACY_OFFICER_ROLE_IDS", raising=False)
        monkeypatch.delenv("OFFICER_ROLE_ID", raising=False)

        # In staging, unconfigured officer roles must NOT inject DEFAULT_LEGACY_OFFICER_ROLE_IDS
        officer_ids = config.get_officer_role_ids()
        for prod_legacy_id in config.DEFAULT_LEGACY_OFFICER_ROLE_IDS:
            assert prod_legacy_id not in officer_ids
        assert 1313389172643463209 not in officer_ids

    def test_production_oauth_and_web_url_rejected_in_staging(self, monkeypatch):
        monkeypatch.setenv("ENVIRONMENT", "staging")
        monkeypatch.setenv("DISCORD_CLIENT_ID", "1556140913510711296")  # Production client ID
        monkeypatch.setenv("DISCORD_REDIRECT_URI", "https://lunaris-olive.vercel.app/api/auth/discord/callback")
        monkeypatch.setenv("WEB_URL", "https://lunaris-olive.vercel.app")

        with pytest.raises(config.StagingConfigurationError) as exc_info:
            config.validate_staging_config()
        err_msg = str(exc_info.value)
        assert "DISCORD_CLIENT_ID cannot be set to the production Discord client ID" in err_msg
        assert "DISCORD_REDIRECT_URI cannot point to production domain" in err_msg
        assert "WEB_URL / NEXT_PUBLIC_APP_URL cannot point to production domain" in err_msg


class TestValidSyntheticStagingConfig:
    """Verifies that a complete, isolated synthetic staging configuration passes cleanly."""

    def test_complete_synthetic_staging_configuration_passes(self, monkeypatch):
        synth_guild = 999111222333444555
        synth_officer = 999111222333444556
        synth_member = 999111222333444557
        synth_client_id = "999111222333444558"

        monkeypatch.setenv("ENVIRONMENT", "staging")
        monkeypatch.setenv("DISCORD_BOT_TOKEN", "synthetic_staging_bot_token_with_enough_entropy_123456")
        monkeypatch.setenv("GUILD_ID", str(synth_guild))
        monkeypatch.setenv("OFFICER_ROLE_ID", str(synth_officer))
        monkeypatch.setenv("MEMBER_ROLE_ID", str(synth_member))
        monkeypatch.setenv("DISCORD_CLIENT_ID", synth_client_id)
        monkeypatch.setenv("DISCORD_CLIENT_SECRET", "synthetic_staging_client_secret_xyz789")
        monkeypatch.setenv("DISCORD_REDIRECT_URI", "http://localhost:3000/api/auth/discord/callback")
        monkeypatch.setenv("WEB_URL", "http://localhost:3000")
        monkeypatch.setenv("SUPABASE_URL", "https://staging-project-isolated.supabase.co")
        monkeypatch.setenv("SESSION_SECRET_KEY", "a" * 64)
        monkeypatch.setenv("ENABLE_POSTGRES", "false")

        validated = config.validate_staging_config()
        assert validated["guild_id"] == synth_guild
        assert synth_officer in validated["officer_role_ids"]
        assert validated["member_role_id"] == synth_member
        assert validated["client_id"] == synth_client_id

        # Guild config validates cleanly
        assert config.validate_guild_config() == {synth_guild}


class TestConnectionGuardsInStaging:
    """Verifies that invalid staging configuration blocks bot login and Supabase pool creation."""

    def test_bot_startup_fails_closed_before_gateway_connection_in_staging(self, monkeypatch):
        async def _run():
            monkeypatch.setenv("ENVIRONMENT", "staging")
            monkeypatch.delenv("GUILD_ID", raising=False)  # Missing guild ID

            with patch.object(bot_module.bot, "start", new_callable=AsyncMock) as mock_bot_start:
                with pytest.raises(SystemExit) as exc_info:
                    await bot_module.main()

                assert exc_info.value.code == 1
                # bot.start MUST NOT be called when staging validation fails
                mock_bot_start.assert_not_called()

        import asyncio
        asyncio.run(_run())

    def test_supabase_pool_connection_blocked_on_invalid_staging_config(self, monkeypatch):
        monkeypatch.setenv("ENVIRONMENT", "staging")
        monkeypatch.delenv("GUILD_ID", raising=False)

        # Reset pool if any
        supabase_service._pg_pool = None

        with patch("psycopg2.pool.ThreadedConnectionPool") as mock_pool_constructor:
            pool = supabase_service.get_pg_pool()
            assert pool is None
            mock_pool_constructor.assert_not_called()

    def test_bot_startup_prevents_guild_pruning_on_incomplete_staging_config(self, monkeypatch):
        """Verifies that incomplete staging config halts before any guild-pruning can occur."""
        async def _run():
            monkeypatch.setenv("ENVIRONMENT", "staging")
            monkeypatch.setenv("GUILD_ID", "unconfigured_placeholder")

            mock_guild = AsyncMock()
            mock_guild.id = 123456789012345678
            mock_guild.leave = AsyncMock()

            with patch.object(type(bot_module.bot), "guilds", new_callable=pytest.importorskip("unittest.mock").PropertyMock) as mock_guilds_prop:
                mock_guilds_prop.return_value = [mock_guild]
                with patch.object(bot_module.bot, "start", new_callable=AsyncMock) as mock_bot_start:
                    with pytest.raises(SystemExit) as exc_info:
                        await bot_module.main()

                    assert exc_info.value.code == 1
                    mock_bot_start.assert_not_called()
                    mock_guild.leave.assert_not_called()

        import asyncio
        asyncio.run(_run())


class TestStagingPreflightScript:
    """Verifies that the local staging preflight script validates staging isolation correctly."""

    def test_preflight_validates_staging_template(self):
        from scripts import staging_preflight
        template_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env.staging.template")
        assert os.path.exists(template_path)
        env = staging_preflight.parse_env_file(template_path)
        result = staging_preflight.run_preflight(env, is_template_mode=True)
        assert result["status"] == "TEMPLATE_VALID"
        assert result["project_reference"] == "eyevqyxslwlwwvotewuf"
        assert any(c["check"] == "SUPABASE_URL Identity" and c["status"] == "PASS" for c in result["checks"])

    def test_preflight_synthetic_staging_config_passes(self):
        from scripts import staging_preflight
        synth_env = {
            "ENVIRONMENT": "staging",
            "SUPABASE_URL": "https://eyevqyxslwlwwvotewuf.supabase.co",
            "NEXT_PUBLIC_SUPABASE_URL": "https://eyevqyxslwlwwvotewuf.supabase.co",
            "ENABLE_POSTGRES": "true",
            "DATABASE_URL": "postgresql://postgres.eyevqyxslwlwwvotewuf:secret_pass@aws-0-ap-southeast-1.pooler.supabase.com:6543/postgres?sslmode=require",
            "SUPABASE_DB_HOST": "aws-0-ap-southeast-1.pooler.supabase.com",
            "SUPABASE_DB_USER": "postgres.eyevqyxslwlwwvotewuf",
            "GUILD_ID": "999888777666555444",
            "ALLOWED_GUILD_IDS": "999888777666555444",
            "OFFICER_ROLE_ID": "999888777666555445",
            "MEMBER_ROLE_ID": "999888777666555446",
            "DISCORD_BOT_TOKEN": "synthetic_bot_token_with_high_entropy_abcdef1234567890",
            "DISCORD_CLIENT_ID": "999888777666555447",
            "DISCORD_CLIENT_SECRET": "synthetic_client_secret_high_entropy_1234567890",
            "DISCORD_REDIRECT_URI": "http://localhost:3000/api/auth/discord/callback",
            "WEB_URL": "http://localhost:3000",
            "NEXT_PUBLIC_APP_URL": "http://localhost:3000",
            "SESSION_SECRET_KEY": "z" * 64,
            "SUPABASE_KEY": "synth_anon_key_valid_high_entropy_1234567890",
            "SUPABASE_SERVICE_ROLE_KEY": "synth_service_key_valid_high_entropy_1234567890",
        }
        result = staging_preflight.run_preflight(synth_env, is_template_mode=False)
        assert result["status"] == "PASS"
        assert len(result["errors"]) == 0
        assert len(result["pending_operator_actions"]) == 0

    def test_preflight_blocks_on_production_guild(self):
        from scripts import staging_preflight
        synth_env = {
            "ENVIRONMENT": "staging",
            "SUPABASE_URL": "https://eyevqyxslwlwwvotewuf.supabase.co",
            "NEXT_PUBLIC_SUPABASE_URL": "https://eyevqyxslwlwwvotewuf.supabase.co",
            "GUILD_ID": str(config.DEFAULT_GUILD_ID),  # Production guild!
            "OFFICER_ROLE_ID": "999888777666555445",
            "MEMBER_ROLE_ID": "999888777666555446",
            "DISCORD_BOT_TOKEN": "synthetic_staging_bot_token_entropy_1234567890",
            "DISCORD_CLIENT_ID": "999888777666555447",
            "DISCORD_CLIENT_SECRET": "synthetic_client_secret_entropy_1234567890",
            "DISCORD_REDIRECT_URI": "http://localhost:3000/api/auth/discord/callback",
            "WEB_URL": "http://localhost:3000",
            "SESSION_SECRET_KEY": "z" * 64,
            "SUPABASE_KEY": "synth_anon_key_valid_1234567890",
            "SUPABASE_SERVICE_ROLE_KEY": "synth_service_key_valid_1234567890",
        }
        result = staging_preflight.run_preflight(synth_env, is_template_mode=False)
        assert result["status"] == "BLOCKED"
        assert any("cannot be set to production guild" in err for err in result["errors"])

    def test_preflight_blocks_on_wrong_project_ref(self):
        from scripts import staging_preflight
        synth_env = {
            "ENVIRONMENT": "staging",
            "SUPABASE_URL": "https://otherproject123.supabase.co",
            "NEXT_PUBLIC_SUPABASE_URL": "https://otherproject123.supabase.co",
            "GUILD_ID": "999888777666555444",
            "OFFICER_ROLE_ID": "999888777666555445",
            "MEMBER_ROLE_ID": "999888777666555446",
            "DISCORD_BOT_TOKEN": "synthetic_staging_bot_token_entropy_1234567890",
            "DISCORD_CLIENT_ID": "999888777666555447",
            "DISCORD_CLIENT_SECRET": "synthetic_client_secret_entropy_1234567890",
            "DISCORD_REDIRECT_URI": "http://localhost:3000/api/auth/discord/callback",
            "WEB_URL": "http://localhost:3000",
            "SESSION_SECRET_KEY": "z" * 64,
            "SUPABASE_KEY": "synth_anon_key_valid_1234567890",
            "SUPABASE_SERVICE_ROLE_KEY": "synth_service_key_valid_1234567890",
        }
        result = staging_preflight.run_preflight(synth_env, is_template_mode=False)
        assert result["status"] == "BLOCKED"
        assert any("eyevqyxslwlwwvotewuf" in err for err in result["errors"])

    def test_preflight_blocks_when_enable_postgres_is_disabled(self):
        from scripts import staging_preflight
        synth_env = {
            "ENVIRONMENT": "staging",
            "ENABLE_POSTGRES": "false",
            "SUPABASE_URL": "https://eyevqyxslwlwwvotewuf.supabase.co",
            "NEXT_PUBLIC_SUPABASE_URL": "https://eyevqyxslwlwwvotewuf.supabase.co",
            "DATABASE_URL": "postgresql://postgres.eyevqyxslwlwwvotewuf:secret_pass@aws-0-ap-southeast-1.pooler.supabase.com:6543/postgres?sslmode=require",
            "GUILD_ID": "999888777666555444",
            "OFFICER_ROLE_ID": "999888777666555445",
            "MEMBER_ROLE_ID": "999888777666555446",
            "DISCORD_BOT_TOKEN": "synthetic_bot_token_with_high_entropy_abcdef1234567890",
            "DISCORD_CLIENT_ID": "999888777666555447",
            "DISCORD_CLIENT_SECRET": "synthetic_client_secret_high_entropy_1234567890",
            "DISCORD_REDIRECT_URI": "http://localhost:3000/api/auth/discord/callback",
            "WEB_URL": "http://localhost:3000",
            "NEXT_PUBLIC_APP_URL": "http://localhost:3000",
            "SESSION_SECRET_KEY": "z" * 64,
            "SUPABASE_KEY": "synth_anon_key_valid_high_entropy_1234567890",
            "SUPABASE_SERVICE_ROLE_KEY": "synth_service_key_valid_high_entropy_1234567890",
        }
        result = staging_preflight.run_preflight(synth_env, is_template_mode=False)
        assert result["status"] == "BLOCKED"
        assert any("ENABLE_POSTGRES must be 'true'" in err for err in result["errors"])

    def test_preflight_blocks_when_database_url_lacks_tls(self):
        from scripts import staging_preflight
        synth_env = {
            "ENVIRONMENT": "staging",
            "ENABLE_POSTGRES": "true",
            "SUPABASE_URL": "https://eyevqyxslwlwwvotewuf.supabase.co",
            "NEXT_PUBLIC_SUPABASE_URL": "https://eyevqyxslwlwwvotewuf.supabase.co",
            "DATABASE_URL": "postgresql://postgres.eyevqyxslwlwwvotewuf:secret_pass@aws-0-ap-southeast-1.pooler.supabase.com:6543/postgres",  # missing sslmode=require
            "GUILD_ID": "999888777666555444",
            "OFFICER_ROLE_ID": "999888777666555445",
            "MEMBER_ROLE_ID": "999888777666555446",
            "DISCORD_BOT_TOKEN": "synthetic_bot_token_with_high_entropy_abcdef1234567890",
            "DISCORD_CLIENT_ID": "999888777666555447",
            "DISCORD_CLIENT_SECRET": "synthetic_client_secret_high_entropy_1234567890",
            "DISCORD_REDIRECT_URI": "http://localhost:3000/api/auth/discord/callback",
            "WEB_URL": "http://localhost:3000",
            "NEXT_PUBLIC_APP_URL": "http://localhost:3000",
            "SESSION_SECRET_KEY": "z" * 64,
            "SUPABASE_KEY": "synth_anon_key_valid_high_entropy_1234567890",
            "SUPABASE_SERVICE_ROLE_KEY": "synth_service_key_valid_high_entropy_1234567890",
        }
        result = staging_preflight.run_preflight(synth_env, is_template_mode=False)
        assert result["status"] == "BLOCKED"
        assert any("lacks required TLS" in err for err in result["errors"])


class TestProductionBehaviorPreserved:
    """Verifies that standard production defaults are strictly preserved when ENVIRONMENT is production or default."""

    def test_production_defaults_preserved_in_production_mode(self, monkeypatch):
        monkeypatch.setenv("ENVIRONMENT", "production")
        monkeypatch.delenv("GUILD_ID", raising=False)
        monkeypatch.delenv("ALLOWED_GUILD_IDS", raising=False)
        monkeypatch.delenv("DISCORD_OFFICER_ROLE_IDS", raising=False)
        monkeypatch.delenv("LEGACY_OFFICER_ROLE_IDS", raising=False)
        monkeypatch.delenv("OFFICER_ROLE_ID", raising=False)

        # In production mode, default GUILD_ID is preserved
        assert config.validate_guild_config() == {config.DEFAULT_GUILD_ID}
        # In production mode, default legacy officer roles are preserved
        officer_ids = config.get_officer_role_ids()
        assert 1313389172643463209 in officer_ids
        for legacy_id in config.DEFAULT_LEGACY_OFFICER_ROLE_IDS:
            assert legacy_id in officer_ids
