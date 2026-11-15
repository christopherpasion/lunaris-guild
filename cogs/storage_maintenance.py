"""
LUNARIS Guild Management System - Automated Storage Retention Maintenance Cog
(TASK-LIFECYCLE-CLEANUP / FIX 2 - RELIABLE CLEANUP EXECUTION)

Manages the 24-hour post-decision screenshot lifecycle and 2-hour abandoned upload purging:
- Genuinely invokes the secured Next.js maintenance endpoint:
  POST /api/admin/maintenance/storage-retention
- Uses dedicated CRON_SECRET Bearer token authorization.
- Operates independently of the SQL -> Google Sheets write gate.
- Strictly guarded by config.ENABLE_STORAGE_RETENTION_SCHEDULER (default False - inactive until explicitly authorized).
"""

import os
import logging
import asyncio
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

import config
from services.discord_utils import is_officer

logger = logging.getLogger("StorageMaintenanceCog")


class StorageMaintenanceCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Retention task loop: scheduled for hourly execution when active
        self.retention_loop.start()

    def cog_unload(self):
        self.retention_loop.cancel()

    @tasks.loop(hours=6)
    async def retention_loop(self):
        """6-hourly scheduled background task to enforce storage retention policies."""
        # STRICT SAFETY GUARD: Do not execute unless explicitly enabled in configuration
        if not getattr(config, "ENABLE_STORAGE_RETENTION_SCHEDULER", False):
            logger.debug("[Storage Maintenance] Scheduler is inactive (ENABLE_STORAGE_RETENTION_SCHEDULER=False). Skipping run.")
            return

        logger.info("[Storage Maintenance] Running scheduled storage retention sweep...")
        try:
            result = await self.execute_retention_sweep()
            if result.get("success"):
                logger.info(f"[Storage Maintenance] Scheduled sweep complete: {result.get('result')}")
            else:
                logger.warning(f"[Storage Maintenance] Scheduled sweep completed with error: {result.get('error')}")
        except Exception as e:
            logger.error(f"[Storage Maintenance] Unexpected error during scheduled sweep: {e}", exc_info=True)

    @retention_loop.before_loop
    async def before_retention_loop(self):
        await self.bot.wait_until_ready()

    async def execute_retention_sweep(self, dry_run: bool = False) -> Dict[str, Any]:
        """
        Genuinely invokes the secured Next.js storage retention maintenance endpoint:
        POST /api/admin/maintenance/storage-retention
        Headers:
          Authorization: Bearer <CRON_SECRET>
        """
        api_url = (
            getattr(config, "WEB_URL", "") or
            getattr(config, "WEBSITE_URL", "") or
            os.environ.get("WEB_URL", "") or
            os.environ.get("NEXT_PUBLIC_APP_URL", "") or
            "https://www.lunaris-guild.online"
        ).rstrip("/")
        endpoint = f"{api_url}/api/admin/maintenance/storage-retention"

        cron_secret = getattr(config, "CRON_SECRET", "") or os.environ.get("CRON_SECRET", "")
        if not cron_secret:
            logger.warning("[Storage Maintenance] CRON_SECRET is unconfigured. Cannot authorize maintenance call.")
            return {"success": False, "error": "Unconfigured CRON_SECRET", "status": 401}

        headers = {
            "Authorization": f"Bearer {cron_secret}",
            "Content-Type": "application/json"
        }
        payload = {
            "dryRun": dry_run,
            "source": "oracle_discord_bot"
        }

        timeout = aiohttp.ClientTimeout(total=30)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(endpoint, json=payload, headers=headers) as resp:
                    status = resp.status
                    if status == 200:
                        data = await resp.json()
                        return {"success": True, "status": 200, "result": data.get("result", {})}
                    elif status == 401:
                        logger.error("[Storage Maintenance] HTTP 401 Unauthorized: CRON_SECRET was rejected by maintenance endpoint.")
                        return {"success": False, "status": 401, "error": "Unauthorized (401)"}
                    elif status == 503:
                        logger.warning("[Storage Maintenance] HTTP 503 Service Unavailable: Durable storage service is unconfigured or degraded.")
                        return {"success": False, "status": 503, "error": "Service Unavailable (503)"}
                    else:
                        txt = await resp.text()
                        logger.error(f"[Storage Maintenance] HTTP {status} from maintenance endpoint: {txt}")
                        return {"success": False, "status": status, "error": f"HTTP {status}"}
        except aiohttp.ClientConnectorError as conn_err:
            logger.warning(f"[Storage Maintenance] Network connection failure to {endpoint}: {conn_err}")
            return {"success": False, "error": f"Connection error: {conn_err}", "status": 0}
        except asyncio.TimeoutError:
            logger.warning(f"[Storage Maintenance] Request timeout after 30s connecting to {endpoint}")
            return {"success": False, "error": "Timeout (30s)", "status": 0}
        except Exception as err:
            logger.error(f"[Storage Maintenance] Exception connecting to maintenance endpoint: {err}", exc_info=True)
            return {"success": False, "error": str(err), "status": 0}

    @app_commands.command(
        name="storage_retention_status",
        description="Check private screenshot storage retention policy status and pending proof counts (Officers only)."
    )
    async def storage_retention_status(self, interaction: discord.Interaction):
        """Officer diagnostic command to check retention configuration and health."""
        if not is_officer(interaction):
            await interaction.response.send_message(
                "❌ Access Denied: Only Guild Officers can run this command.",
                ephemeral=True
            )
            return

        is_enabled = getattr(config, "ENABLE_STORAGE_RETENTION_SCHEDULER", False)
        embed = discord.Embed(
            title="📸 Private Storage Retention Status",
            color=discord.Color.blue() if is_enabled else discord.Color.orange(),
            timestamp=datetime.now(timezone.utc)
        )
        embed.add_field(name="Scheduler Active", value="🟢 Enabled" if is_enabled else "🟡 Inactive (Pending Authorization)", inline=False)
        embed.add_field(name="Retention Policy", value="24 Hours Post-Authoritative Decision", inline=True)
        embed.add_field(name="Abandoned Upload Expiry", value="2 Hours", inline=True)
        embed.add_field(name="Pending Proof Protection", value="Indefinite until Officer Decision", inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(StorageMaintenanceCog(bot))
