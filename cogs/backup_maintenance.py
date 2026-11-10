"""
cogs/backup_maintenance.py
Automated Disaster Recovery Scheduler & Officer Slash Command.
Periodically backs up SQLite and Supabase PostgreSQL data, encrypts with AES-256-GCM,
and streams off-site to Cloudflare R2.
"""

import os
import logging
import asyncio
from datetime import datetime, timezone
from typing import Optional, Dict, Any

import discord
from discord import app_commands
from discord.ext import commands, tasks

import config
import services.backup_service as backup_service
from services.discord_utils import is_officer

logger = logging.getLogger("BackupMaintenanceCog")


class BackupMaintenanceCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        if getattr(config, "ENABLE_BACKUP_SCHEDULER", True):
            self.daily_backup_loop.start()
            logger.info("Daily Disaster Recovery backup scheduler armed (24h interval).")

    def cog_unload(self):
        self.daily_backup_loop.cancel()

    @tasks.loop(hours=24)
    async def daily_backup_loop(self):
        """Automated 24-hour disaster recovery backup task."""
        if not getattr(config, "ENABLE_BACKUP_SCHEDULER", True):
            logger.debug("[Disaster Recovery] Backup scheduler is disabled in configuration.")
            return

        logger.info("🛡️ [Disaster Recovery] Running automated daily encrypted backup...")
        try:
            result = await asyncio.to_thread(backup_service.execute_full_backup)
            if result.get("success"):
                logger.info(
                    f"✅ [Disaster Recovery] Daily backup complete: {result.get('archive_name')} "
                    f"({result.get('archive_size_bytes')} bytes, R2 Uploaded: {result.get('r2_uploaded')})"
                )

                drill_field_val = "Not executed (Local storage only)"
                drill_success = True
                if result.get("r2_uploaded"):
                    try:
                        import scripts.restore_from_r2 as restore_engine
                        drill_res = await asyncio.to_thread(
                            restore_engine.execute_restore_drill,
                            backup_file_or_key="latest",
                            verify_only=True,
                            latest=True,
                        )
                        if drill_res.get("success"):
                            drill_field_val = (
                                f"✅ 100% Certified ({drill_res.get('tables_verified')} SQLite tables, "
                                f"PRAGMA OK, {drill_res.get('duration_seconds')}s)"
                            )
                        else:
                            drill_success = False
                            drill_field_val = f"❌ FAILED: {drill_res.get('error', 'Integrity check failed')}"
                    except Exception as drill_err:
                        drill_success = False
                        drill_field_val = f"❌ Exception: {drill_err}"

                try:
                    import services.alert_service as alert_svc
                    dest = "Cloudflare R2" if result.get("r2_uploaded") else "Local Host (/app/backups/)"
                    severity = "success" if drill_success else "critical"
                    title = (
                        "🛡️ [Disaster Recovery] Daily Encrypted Backup Succeeded"
                        if drill_success
                        else "🚨 [Disaster Recovery] Backup Stored but DR Drill Failed"
                    )
                    description = (
                        f"Automated daily snapshot successfully captured and stored in **{dest}**."
                        if drill_success
                        else f"Snapshot was uploaded to **{dest}**, but the automated DR verification drill failed!"
                    )
                    await alert_svc.send_officer_alert(
                        title=title,
                        description=description,
                        severity=severity,
                        fields=[
                            {"name": "Archive File", "value": f"`{result.get('archive_name')}`", "inline": False},
                            {"name": "Archive Size", "value": f"`{result.get('archive_size_bytes', 0):,} bytes`", "inline": True},
                            {"name": "Destination", "value": f"`{dest}`", "inline": True},
                            {"name": "Execution Time", "value": f"`{result.get('duration_seconds')}s`", "inline": True},
                            {"name": "🛡️ DR Restore Drill", "value": drill_field_val, "inline": False},
                        ],
                        category="backup_daily" if drill_success else "backup_daily_drill_failed",
                    )
                except Exception:
                    pass
            else:
                logger.warning(f"⚠️ [Disaster Recovery] Daily backup completed with warnings: {result}")
        except Exception as e:
            logger.error(f"🚨 [Disaster Recovery] Fatal error during scheduled backup: {e}", exc_info=True)
            try:
                import services.alert_service as alert_svc
                await alert_svc.send_officer_alert(
                    title="🚨 [CRITICAL] Daily Encrypted Backup Failed",
                    description=f"The automated daily disaster recovery pipeline encountered an error: `{e}`",
                    severity="critical",
                    category="backup_daily_failed",
                )
            except Exception:
                pass

    @daily_backup_loop.before_loop
    async def before_daily_backup_loop(self):
        await self.bot.wait_until_ready()

    @app_commands.command(
        name="admin_backup_now",
        description="Trigger an immediate encrypted disaster recovery backup to Cloudflare R2 (Officers only).",
    )
    @app_commands.describe(dry_run="If True, verifies snapshot generation without writing final archives.")
    @app_commands.default_permissions(manage_guild=True)
    async def admin_backup_now(self, interaction: discord.Interaction, dry_run: bool = False):
        """Allows officers to trigger an instantaneous encrypted database backup."""
        if not is_officer(interaction):
            await interaction.response.send_message(
                "❌ Access Denied: Only Guild Officers can trigger disaster recovery backups.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        try:
            result = await asyncio.to_thread(backup_service.execute_full_backup, dry_run=dry_run)
            if not result.get("success"):
                await interaction.followup.send(
                    f"❌ **Backup Operation Failed**: An error occurred during pipeline execution.",
                    ephemeral=True,
                )
                return

            embed = discord.Embed(
                title="🛡️ LUNARIS Disaster Recovery · Backup Status",
                color=discord.Color.gold() if dry_run else discord.Color.green(),
                timestamp=datetime.now(timezone.utc),
            )

            if dry_run:
                embed.description = "🔍 **Dry-Run Completed**: Verified snapshot generation without creating permanent archives."
                embed.add_field(name="SQLite Snapshot Size", value=f"`{result.get('sqlite_size_bytes', 0):,} bytes`", inline=True)
                embed.add_field(name="Supabase Tables Exported", value=f"`{result.get('supabase_tables_exported', 0)} tables`", inline=True)
                embed.add_field(name="Supabase Rows Exported", value=f"`{result.get('supabase_total_rows', 0):,} rows`", inline=True)
                embed.add_field(name="Execution Time", value=f"`{result.get('duration_seconds')}s`", inline=True)
            else:
                r2_status = "🟢 Uploaded to Cloudflare R2" if result.get("r2_uploaded") else "🟡 Saved Locally (/app/backups/)"
                embed.description = f"✅ **Encrypted Snapshot Successfully Generated**\nDestination: **{r2_status}**"
                embed.add_field(name="Archive File", value=f"`{result.get('archive_name')}`", inline=False)
                embed.add_field(name="Encryption Cipher", value="`AES-256-GCM (PBKDF2-100k)`", inline=True)
                embed.add_field(name="Archive Size", value=f"`{result.get('archive_size_bytes', 0):,} bytes`", inline=True)
                embed.add_field(name="Execution Time", value=f"`{result.get('duration_seconds')}s`", inline=True)
                embed.add_field(name="SHA-256 Checksum", value=f"`{result.get('sha256', '')[:24]}...`", inline=False)
                embed.add_field(name="SQLite DB Size", value=f"`{result.get('sqlite_size_bytes', 0):,} bytes`", inline=True)
                embed.add_field(name="Supabase Total Rows", value=f"`{result.get('supabase_total_rows', 0):,} rows`", inline=True)

                if result.get("r2_uploaded"):
                    try:
                        import scripts.restore_from_r2 as restore_engine
                        drill_res = await asyncio.to_thread(
                            restore_engine.execute_restore_drill,
                            backup_file_or_key="latest",
                            verify_only=True,
                            latest=True,
                        )
                        if drill_res.get("success"):
                            drill_val = f"✅ 100% Certified ({drill_res.get('tables_verified')} tables, PRAGMA OK, {drill_res.get('duration_seconds')}s)"
                        else:
                            drill_val = f"⚠️ Verification warning: {drill_res.get('error')}"
                    except Exception as drill_err:
                        drill_val = f"⚠️ Drill error: {drill_err}"
                    embed.add_field(name="🛡️ DR Restore Drill", value=drill_val, inline=False)

            embed.set_footer(text="LUNARIS Automated Disaster Recovery System · Zero-Knowledge Security")
            await interaction.followup.send(embed=embed, ephemeral=True)
        except Exception as err:
            logger.error(f"Error in /admin_backup_now slash command: {err}", exc_info=True)
            await interaction.followup.send(
                f"❌ **Backup Failed**: Unexpected error during execution: `{err}`",
                ephemeral=True,
            )

    @app_commands.command(
        name="admin_outbox_status",
        description="Inspect Supabase dual-write outbox queue and error diagnostics (Officers only).",
    )
    @app_commands.default_permissions(manage_guild=True)
    async def admin_outbox_status(self, interaction: discord.Interaction):
        """Displays real-time outbox queue counts and failure diagnostics."""
        if not is_officer(interaction):
            await interaction.response.send_message(
                "❌ Access Denied: Only Guild Officers can view outbox diagnostics.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        try:
            from db.outbox import get_outbox_stats
            stats = await asyncio.to_thread(get_outbox_stats)

            embed = discord.Embed(
                title="🔄 LUNARIS Outbox Queue & Dual-Write Status",
                color=discord.Color.green() if stats.get("FAILED", 0) == 0 else discord.Color.red(),
                timestamp=datetime.now(timezone.utc),
            )
            embed.add_field(name="⏳ Pending Events", value=f"`{stats.get('PENDING', 0):,}`", inline=True)
            embed.add_field(name="✅ Completed Events", value=f"`{stats.get('COMPLETED', 0):,}`", inline=True)
            embed.add_field(name="🚨 Failed (Dead Letters)", value=f"`{stats.get('FAILED', 0):,}`", inline=True)
            embed.add_field(name="📊 Total Logged Events", value=f"`{stats.get('TOTAL', 0):,}`", inline=True)

            latest_fail = stats.get("latest_failure")
            if latest_fail:
                embed.add_field(
                    name="⚠️ Most Recent Failure",
                    value=(
                        f"**Event #{latest_fail.get('id')}** (`{latest_fail.get('event_type')}`)\n"
                        f"Time: `{latest_fail.get('updated_at')}`\n"
                        f"Error: `{str(latest_fail.get('error', ''))[:200]}`"
                    ),
                    inline=False,
                )
            else:
                embed.add_field(name="✨ Queue Health", value="No dead-letter events detected.", inline=False)

            embed.set_footer(text="LUNARIS Transactional Outbox Daemon · Dual-Write Resilience")
            await interaction.followup.send(embed=embed, ephemeral=True)
        except Exception as err:
            logger.error(f"Error in /admin_outbox_status slash command: {err}", exc_info=True)
            await interaction.followup.send(f"❌ Failed to fetch outbox status: `{err}`", ephemeral=True)

    @app_commands.command(
        name="admin_outbox_retry",
        description="Re-queue failed dead-letter outbox events back into PENDING queue (Officers only).",
    )
    @app_commands.describe(max_age_hours="Maximum age in hours of failed events to retry (default: 48).")
    @app_commands.default_permissions(manage_guild=True)
    async def admin_outbox_retry(self, interaction: discord.Interaction, max_age_hours: int = 48):
        """Allows officers to revive failed events after cloud/database outages."""
        if not is_officer(interaction):
            await interaction.response.send_message(
                "❌ Access Denied: Only Guild Officers can trigger outbox retries.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        try:
            from services.outbox_worker import get_outbox_worker
            replayed = await get_outbox_worker().replay_dead_letters(max_age_hours=max_age_hours)

            embed = discord.Embed(
                title="🔄 LUNARIS Outbox Dead-Letter Replay",
                color=discord.Color.green() if replayed > 0 else discord.Color.blue(),
                timestamp=datetime.now(timezone.utc),
            )
            if replayed > 0:
                embed.description = f"✅ Successfully re-queued **{replayed}** failed event(s) back into the active processing queue."
            else:
                embed.description = "ℹ️ No failed events found within the specified time window to re-queue."

            embed.add_field(name="Window Checked", value=f"`Last {max_age_hours} hours`", inline=True)
            embed.set_footer(text="LUNARIS Transactional Outbox Daemon · Dual-Write Resilience")
            await interaction.followup.send(embed=embed, ephemeral=True)
        except Exception as err:
            logger.error(f"Error in /admin_outbox_retry slash command: {err}", exc_info=True)
            await interaction.followup.send(f"❌ Failed to replay outbox events: `{err}`", ephemeral=True)

    @app_commands.command(
        name="admin_r2_prune",
        description="Prune old Cloudflare R2 backup archives older than the newest keep_count (Officers only).",
    )
    @app_commands.describe(keep_count="Number of newest daily snapshots to preserve (default: 30).")
    @app_commands.default_permissions(manage_guild=True)
    async def admin_r2_prune(self, interaction: discord.Interaction, keep_count: int = 30):
        """Allows officers to manually prune stale remote Cloudflare R2 database archives."""
        if not is_officer(interaction):
            await interaction.response.send_message(
                "❌ Access Denied: Only Guild Officers can prune disaster recovery archives.",
                ephemeral=True,
            )
            return

        if keep_count < 1:
            await interaction.response.send_message(
                "❌ `keep_count` must be at least 1.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        try:
            res = await asyncio.to_thread(backup_service.prune_r2_backups, keep_count=keep_count, prefix="daily/")
            if not res.get("success"):
                await interaction.followup.send(
                    f"❌ **R2 Pruning Failed**: `{res.get('error', 'Unknown error')}`",
                    ephemeral=True,
                )
                return

            embed = discord.Embed(
                title="🛡️ Cloudflare R2 Disaster Recovery · Retention Pruning",
                color=discord.Color.green(),
                timestamp=datetime.now(timezone.utc),
            )
            embed.description = "✅ Cloudflare R2 snapshot retention check complete."
            embed.add_field(name="Pruned Snapshots", value=f"`{res.get('pruned', 0)} deleted`", inline=True)
            embed.add_field(name="Active Preserved Snapshots", value=f"`{res.get('remaining', 0)} retained`", inline=True)
            embed.add_field(name="Retention Policy Target", value=f"`Newest {keep_count} snapshots`", inline=True)
            embed.set_footer(text="LUNARIS Disaster Recovery · Cloudflare R2 Zero-Egress Storage")
            await interaction.followup.send(embed=embed, ephemeral=True)
        except Exception as err:
            logger.error(f"Error in /admin_r2_prune slash command: {err}", exc_info=True)
            await interaction.followup.send(f"❌ Failed to prune R2 backups: `{err}`", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(BackupMaintenanceCog(bot))
