"""
tests/test_officer_alert_service.py
Unit tests for Automated Discord Officer Health & Uptime Alert Webhook Service.
"""

import os
import sys
import asyncio
import pytest
from unittest.mock import AsyncMock, patch, MagicMock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import services.alert_service as alert_service


@pytest.fixture(autouse=True)
def reset_alerts():
    alert_service.clear_alert_history()
    yield
    alert_service.clear_alert_history()


def test_send_officer_alert_empty_url_returns_false():
    async def _run():
        result = await alert_service.send_officer_alert(
            title="Test Alert",
            description="Testing with empty webhook URL",
            webhook_url="",
        )
        assert result is False

    asyncio.run(_run())


def test_send_officer_alert_success_dispatch():
    async def _run():
        mock_response = AsyncMock()
        mock_response.status = 204
        mock_response.text = AsyncMock(return_value="")

        mock_post = MagicMock()
        mock_post.__aenter__ = AsyncMock(return_value=mock_response)
        mock_post.__aexit__ = AsyncMock(return_value=None)

        mock_session = MagicMock()
        mock_session.post = MagicMock(return_value=mock_post)
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=None)

        with patch("services.alert_service.aiohttp.ClientSession", return_value=mock_session):
            sent = await alert_service.send_officer_alert(
                title="Gateway Disconnect",
                description="Bot disconnected",
                severity="critical",
                fields=[{"name": "Duration", "value": "32s"}],
                category="gateway_test",
                webhook_url="https://discord.com/api/webhooks/mock/123",
            )

            assert sent is True
            mock_session.post.assert_called_once()
            call_kwargs = mock_session.post.call_args[1]
            payload = call_kwargs["json"]
            assert len(payload["embeds"]) == 1
            embed = payload["embeds"][0]
            assert embed["title"] == "Gateway Disconnect"
            assert embed["color"] == 0xED4245  # Critical red
            assert len(embed["fields"]) == 1
            assert embed["fields"][0]["name"] == "Duration"

    asyncio.run(_run())


def test_send_officer_alert_debounce_suppression():
    async def _run():
        mock_response = AsyncMock()
        mock_response.status = 204

        mock_post = MagicMock()
        mock_post.__aenter__ = AsyncMock(return_value=mock_response)
        mock_post.__aexit__ = AsyncMock(return_value=None)

        mock_session = MagicMock()
        mock_session.post = MagicMock(return_value=mock_post)
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=None)

        with patch("services.alert_service.aiohttp.ClientSession", return_value=mock_session):
            webhook = "https://discord.com/api/webhooks/mock/123"
            # First call succeeds
            first = await alert_service.send_officer_alert(
                title="Warning 1",
                description="First warning",
                severity="warning",
                category="test_repeat",
                webhook_url=webhook,
            )
            assert first is True

            # Immediate second call with same category is debounced
            second = await alert_service.send_officer_alert(
                title="Warning 2",
                description="Second warning",
                severity="warning",
                category="test_repeat",
                webhook_url=webhook,
            )
            assert second is False
            assert mock_session.post.call_count == 1

    asyncio.run(_run())


def test_send_officer_alert_success_bypasses_debounce():
    async def _run():
        mock_response = AsyncMock()
        mock_response.status = 204

        mock_post = MagicMock()
        mock_post.__aenter__ = AsyncMock(return_value=mock_response)
        mock_post.__aexit__ = AsyncMock(return_value=None)

        mock_session = MagicMock()
        mock_session.post = MagicMock(return_value=mock_post)
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=None)

        with patch("services.alert_service.aiohttp.ClientSession", return_value=mock_session):
            webhook = "https://discord.com/api/webhooks/mock/123"
            # Warning sent
            await alert_service.send_officer_alert(
                title="Gateway Down",
                description="Down",
                severity="critical",
                category="gateway_status",
                webhook_url=webhook,
            )

            # Immediate resolution / success bypasses debounce
            resolution = await alert_service.send_officer_alert(
                title="Gateway Reconnected",
                description="Up",
                severity="success",
                category="gateway_status",
                webhook_url=webhook,
            )
            assert resolution is True
            assert mock_session.post.call_count == 2

    asyncio.run(_run())


def test_send_officer_alert_network_error_handled_gracefully():
    async def _run():
        with patch("services.alert_service.aiohttp.ClientSession", side_effect=Exception("Network unreachable")):
            sent = await alert_service.send_officer_alert(
                title="Error Test",
                description="Should not raise",
                webhook_url="https://discord.com/api/webhooks/mock/123",
            )
            assert sent is False

    asyncio.run(_run())
