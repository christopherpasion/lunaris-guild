import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

import config
import bot as bot_module
from services import auth as auth_service


def test_b04_f05_absent_or_empty_allowlist_derives_from_configured_guild_id(monkeypatch):
    """When ALLOWED_GUILD_IDS is absent or empty, allowlist must derive strictly from configured GUILD_ID."""
    custom_primary = 987654321098765432
    monkeypatch.delenv("ALLOWED_GUILD_IDS", raising=False)
    monkeypatch.setattr(config, "GUILD_ID", custom_primary)

    assert config.validate_guild_config() == {custom_primary}
    assert config.get_allowed_guild_ids() == {custom_primary}
    assert config.DEFAULT_GUILD_ID not in config.get_allowed_guild_ids()

    # Empty / whitespace ALLOWED_GUILD_IDS also derives from primary GUILD_ID
    monkeypatch.setenv("ALLOWED_GUILD_IDS", "   ")
    assert config.get_allowed_guild_ids() == {custom_primary}

    # Dynamic env override of GUILD_ID is also respected
    env_primary = 555666777888999000
    monkeypatch.setenv("GUILD_ID", str(env_primary))
    assert config.get_allowed_guild_ids() == {env_primary}


def test_b04_f05_explicit_multi_guild_and_malformed_guild_configs(monkeypatch, caplog):
    """Explicit ALLOWED_GUILD_IDS supports multiple guilds and intentional exclusion; malformed inputs fail closed."""
    g1 = 111111111111111111
    g2 = 222222222222222222
    other_primary = 333333333333333333
    monkeypatch.setattr(config, "GUILD_ID", other_primary)
    monkeypatch.setenv("ALLOWED_GUILD_IDS", f" {g1} , {g2} ")

    allowed = config.get_allowed_guild_ids()
    assert allowed == {g1, g2}
    assert other_primary not in allowed

    # Malformed explicit ALLOWED_GUILD_IDS must NOT fall back to GUILD_ID
    for bad_raw in ("not-a-guild-id", f"{g1},invalid", "0", "-42", f"{g1},"):
        monkeypatch.setenv("ALLOWED_GUILD_IDS", bad_raw)
        with pytest.raises(ValueError):
            config.validate_guild_config()
        with caplog.at_level(logging.ERROR, logger="Config"):
            assert config.get_allowed_guild_ids() == set()

    # Missing/invalid primary GUILD_ID when ALLOWED_GUILD_IDS is absent fails closed
    monkeypatch.delenv("ALLOWED_GUILD_IDS", raising=False)
    monkeypatch.setattr(config, "GUILD_ID", 0)
    with pytest.raises(ValueError):
        config.validate_guild_config()
    assert config.get_allowed_guild_ids() == set()


def test_b04_f05_bot_handlers_preserve_primary_and_prevent_destructive_leave_on_bad_config(monkeypatch):
    """
    - Configured primary guild is NOT left on join/ready when ALLOWED_GUILD_IDS is omitted.
    - Unauthorized guild IS left when config is valid.
    - Malformed guild config fails startup before bot.start and skips destructive guild.leave() in handlers.
    """
    async def _run():
        custom_primary = 444555666777888999
        unauthorized_id = 999888777666555444
        monkeypatch.delenv("ALLOWED_GUILD_IDS", raising=False)
        monkeypatch.setattr(config, "GUILD_ID", custom_primary)

        primary_guild = SimpleNamespace(id=custom_primary, name="PrimaryGuild", leave=AsyncMock())
        unauth_guild = SimpleNamespace(id=unauthorized_id, name="RogueGuild", leave=AsyncMock())

        await bot_module.on_guild_join(primary_guild)
        primary_guild.leave.assert_not_awaited()

        await bot_module.on_guild_join(unauth_guild)
        unauth_guild.leave.assert_awaited_once()

        # Malformed config must NOT trigger destructive guild.leave() in on_guild_join or on_ready
        monkeypatch.setenv("ALLOWED_GUILD_IDS", "malformed_guild_id")
        primary_guild.leave.reset_mock()
        await bot_module.on_guild_join(primary_guild)
        primary_guild.leave.assert_not_awaited()

        # Interaction check still fails closed when allowlist is empty due to malformed config
        interaction = SimpleNamespace(
            guild_id=custom_primary,
            response=SimpleNamespace(is_done=lambda: False, send_message=AsyncMock()),
        )
        allowed = await bot_module.global_guild_interaction_check(interaction)
        assert allowed is False
        interaction.response.send_message.assert_awaited_once()

        # main() validates guild config BEFORE calling bot.start
        monkeypatch.setattr(config, "DISCORD_BOT_TOKEN", "synthetic-bot-token")
        with patch.object(bot_module.bot, "start", new_callable=AsyncMock) as mock_start:
            with pytest.raises(SystemExit) as exc_info:
                await bot_module.main()
            assert exc_info.value.code == 1
            mock_start.assert_not_awaited()

    asyncio.run(_run())


def test_b04_f06_no_ephemeral_secret_fallback_and_validation_enforced(monkeypatch, caplog):
    """
    - Missing SESSION_SECRET_KEY / PORTAL_JWT_SECRET must not generate an ephemeral fallback key.
    - Weak or placeholder secrets must be rejected without logging the secret value.
    - Valid persistent secret is accepted by config and services/auth.py.
    """
    monkeypatch.delenv("SESSION_SECRET_KEY", raising=False)
    monkeypatch.delenv("PORTAL_JWT_SECRET", raising=False)
    monkeypatch.setattr(config, "_INITIAL_ENV_SESSION_SECRET", None)
    monkeypatch.setattr(config, "_INITIAL_ENV_PORTAL_JWT_SECRET", None)
    monkeypatch.setattr(config, "SECRET_KEY", "")

    assert config. is_session_secret_configured() is False
    with pytest.raises(ValueError):
        config.validate_session_secret()
    with pytest.raises(ValueError):
        auth_service.require_session_secret()

    # Session helpers fail closed when secret is unconfigured
    fake_req = SimpleNamespace(session={"user": {"id": "123", "is_officer": True, "is_mock_officer": True}})
    monkeypatch.setattr(config, "ENVIRONMENT", "development")
    assert auth_service.get_current_user(fake_req) is None
    assert auth_service.is_officer_user(fake_req) is False

    # Weak or placeholder secrets are rejected and never logged
    weak_secret = "short_secret_value_12345"
    placeholder_secret = "changeme"
    for bad_secret in (weak_secret, placeholder_secret):
        caplog.clear()
        monkeypatch.setenv("SESSION_SECRET_KEY", bad_secret)
        assert config.is_session_secret_configured() is False
        with caplog.at_level(logging.ERROR):
            with pytest.raises(ValueError):
                config.validate_session_secret()
            log_output = "\n".join(r.getMessage() for r in caplog.records)
            assert bad_secret not in log_output

    # Valid persistent secret (>= 32 chars) succeeds and preserves auth session behavior
    valid_secret = "a" * 32 + "_persistent_signing_secret"
    monkeypatch.setenv("SESSION_SECRET_KEY", valid_secret)
    assert config.is_session_secret_configured() is True
    assert config.get_session_secret_key() == valid_secret
    assert auth_service.require_session_secret() == valid_secret
    assert auth_service.get_current_user(fake_req) == {"id": "123", "is_officer": True, "is_mock_officer": True}
    assert auth_service.is_officer_user(fake_req) is True


def test_b04_f06_auth_service_redacts_secrets_and_tokens_in_error_logs(monkeypatch, caplog):
    """OAuth error logs in services/auth.py must never expose client secrets or bearer/access tokens."""
    async def _run():
        synthetic_client_secret = "SuperSecretDiscordClientSecretValue999"
        synthetic_access_token = "SyntheticAccessTokenValue888777"
        monkeypatch.setattr(auth_service, "DISCORD_CLIENT_SECRET", synthetic_client_secret)
        monkeypatch.setattr(config, "DISCORD_CLIENT_SECRET", synthetic_client_secret)

        fake_resp = MagicMock()
        fake_resp.status_code = 400
        fake_resp.text = (
            f'{{"error":"invalid_client","client_secret":"{synthetic_client_secret}",'
            f'"access_token":"{synthetic_access_token}"}}'
        )

        mock_client = AsyncMock()
        mock_client.post.return_value = fake_resp
        mock_client.__aenter__.return_value = mock_client
        mock_client.__aexit__.return_value = False

        with caplog.at_level(logging.ERROR, logger="AuthService"), patch(
            "services.auth.httpx.AsyncClient", return_value=mock_client
        ):
            token = await auth_service.exchange_code_for_token("bad_code")
            assert token is None

        log_text = "\n".join(r.getMessage() for r in caplog.records)
        assert synthetic_client_secret not in log_text
        assert synthetic_access_token not in log_text
        assert "[REDACTED]" in log_text

    asyncio.run(_run())
