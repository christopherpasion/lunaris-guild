"""
services/alert_service.py
Automated Discord Officer Health & Uptime Alert Webhook Service.
Dispatches rich emergency embeds to the private officer channel upon
gateway disconnects (>30s), restarts, or backup failures with anti-spam debounce.
"""

import os
import sys
import time
import logging
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List

import aiohttp
import config

logger = logging.getLogger("AlertService")

SEVERITY_COLORS = {
    "critical": 0xED4245,  # Discord Red
    "warning": 0xFEE75C,   # Discord Yellow / Gold
    "success": 0x57F287,   # Discord Green
    "info": 0x5865F2,      # Discord Blurple
}

# In-memory tracking for anti-spam debounce: { category: last_dispatch_timestamp }
_alert_history: Dict[str, float] = {}
DEFAULT_DEBOUNCE_SECONDS = 300.0  # 5 minutes


def _should_debounce(category: Optional[str], severity: str) -> bool:
    """Returns True if the alert should be suppressed due to active debounce cooldown."""
    if not category:
        return False
    # Never debounce resolution / success notices
    if severity.lower() in ("success", "resolved"):
        return False

    if category not in _alert_history:
        return False

    now = time.monotonic()
    last_sent = _alert_history[category]
    if now - last_sent < DEFAULT_DEBOUNCE_SECONDS:
        return True
    return False


def _record_alert_sent(category: Optional[str]) -> None:
    if category:
        _alert_history[category] = time.monotonic()


def clear_alert_history() -> None:
    """Clears debounce history (useful for unit tests)."""
    global _alert_history
    _alert_history.clear()


async def send_officer_alert(
    title: str,
    description: str,
    severity: str = "warning",
    fields: Optional[List[Dict[str, Any]]] = None,
    category: Optional[str] = None,
    webhook_url: Optional[str] = None,
) -> bool:
    """
    Sends an asynchronous rich embed to the configured Discord Officer Webhook.
    Returns True if sent, False if debounced, unconfigured, or on error.
    Never raises exceptions.
    """
    target_url = webhook_url if webhook_url is not None else getattr(config, "OFFICER_ALERT_WEBHOOK_URL", "")
    if not target_url:
        logger.debug(f"[Officer Alert] Webhook URL unconfigured. Suppressed alert: {title}")
        return False

    if _should_debounce(category, severity):
        logger.info(f"[Officer Alert] Debounced duplicate alert for category '{category}': {title}")
        return False

    color = SEVERITY_COLORS.get(severity.lower(), SEVERITY_COLORS["info"])
    embed: Dict[str, Any] = {
        "title": title,
        "description": description,
        "color": color,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "footer": {
            "text": "LUNARIS Infrastructure & Uptime Watchdog",
        },
    }

    if fields:
        embed["fields"] = [
            {
                "name": str(f.get("name", "Detail")),
                "value": str(f.get("value", "")),
                "inline": bool(f.get("inline", True)),
            }
            for f in fields
            if f.get("name") and f.get("value") is not None
        ]

    payload = {
        "username": "LUNARIS Watchdog",
        "avatar_url": "https://lunaris-olive.vercel.app/icon.png",
        "embeds": [embed],
    }

    timeout = aiohttp.ClientTimeout(total=5.0)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(target_url, json=payload) as resp:
                if 200 <= resp.status < 300:
                    _record_alert_sent(category)
                    logger.info(f"✅ [Officer Alert] Dispatched alert embed to webhook: {title} (status={resp.status})")
                    return True
                else:
                    body = await resp.text()
                    logger.warning(f"⚠️ [Officer Alert] Webhook returned HTTP {resp.status}: {body[:200]}")
                    return False
    except aiohttp.ClientError as net_err:
        logger.error(f"🚨 [Officer Alert] Network error dispatching webhook: {net_err}")
        return False
    except Exception as err:
        logger.error(f"🚨 [Officer Alert] Unexpected error dispatching webhook: {err}", exc_info=True)
        return False
