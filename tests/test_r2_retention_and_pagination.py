import unittest
from unittest.mock import MagicMock, AsyncMock, patch
from datetime import datetime, timezone, timedelta
import discord
from discord import app_commands
import services.backup_service as backup_service
import scripts.restore_from_r2 as restore_engine
from cogs.backup_maintenance import BackupMaintenanceCog


class TestR2RetentionAndPagination(unittest.IsolatedAsyncioTestCase):

    def test_list_all_r2_backup_objects_multi_page_pagination(self):
        """Verifies S3 paginator enumerates all objects across multiple pages beyond 1,000 keys."""
        mock_client = MagicMock()
        mock_paginator = MagicMock()

        # Page 1: 1000 items from 2025
        t1 = datetime(2025, 1, 1, 4, 0, 0, tzinfo=timezone.utc)
        page1_contents = [{"Key": f"daily/backup_2025_{i}.enc", "LastModified": t1} for i in range(1000)]

        # Page 2: 2 items from 2026 (newest)
        t2 = datetime(2026, 11, 7, 4, 0, 0, tzinfo=timezone.utc)
        page2_contents = [
            {"Key": "daily/lunaris_backup_20261106_040000.enc", "LastModified": t2 - timedelta(days=1)},
            {"Key": "daily/lunaris_backup_20261107_040000.enc", "LastModified": t2},
        ]

        mock_paginator.paginate.return_value = [
            {"Contents": page1_contents},
            {"Contents": page2_contents},
        ]
        mock_client.get_paginator.return_value = mock_paginator

        objects = restore_engine.list_all_r2_backup_objects(mock_client, "lunaris-backups", prefix="daily/")
        self.assertEqual(len(objects), 1002)

        latest_key = restore_engine.get_latest_r2_backup_key(mock_client, "lunaris-backups", prefix="daily/")
        self.assertEqual(latest_key, "daily/lunaris_backup_20261107_040000.enc")

    def test_get_latest_r2_backup_key_empty(self):
        """Returns None safely when R2 bucket prefix has no objects."""
        mock_client = MagicMock()
        mock_paginator = MagicMock()
        mock_paginator.paginate.return_value = [{"Contents": []}]
        mock_client.get_paginator.return_value = mock_paginator

        latest_key = restore_engine.get_latest_r2_backup_key(mock_client, "lunaris-backups", prefix="daily/")
        self.assertIsNone(latest_key)

    def test_prune_r2_backups_below_threshold(self):
        """When total backups are <= keep_count, prune_r2_backups performs zero deletes."""
        mock_client = MagicMock()
        mock_paginator = MagicMock()

        base_time = datetime(2026, 11, 1, 4, 0, 0, tzinfo=timezone.utc)
        mock_objects = [
            {"Key": f"daily/backup_{i}.enc", "LastModified": base_time + timedelta(days=i)}
            for i in range(10)
        ]
        mock_paginator.paginate.return_value = [{"Contents": mock_objects}]
        mock_client.get_paginator.return_value = mock_paginator

        with patch("services.backup_service.get_r2_client", return_value=mock_client):
            res = backup_service.prune_r2_backups(keep_count=30, prefix="daily/")

        self.assertTrue(res["success"])
        self.assertEqual(res["pruned"], 0)
        self.assertEqual(res["remaining"], 10)
        mock_client.delete_objects.assert_not_called()

    def test_prune_r2_backups_above_threshold(self):
        """When total backups exceed keep_count, deletes exactly the oldest excess snapshots."""
        mock_client = MagicMock()
        mock_paginator = MagicMock()

        base_time = datetime(2026, 10, 1, 4, 0, 0, tzinfo=timezone.utc)
        mock_objects = [
            {"Key": f"daily/backup_{i:02d}.enc", "LastModified": base_time + timedelta(days=i)}
            for i in range(35)
        ]
        mock_paginator.paginate.return_value = [{"Contents": mock_objects}]
        mock_client.get_paginator.return_value = mock_paginator

        with patch("services.backup_service.get_r2_client", return_value=mock_client):
            res = backup_service.prune_r2_backups(keep_count=30, prefix="daily/")

        self.assertTrue(res["success"])
        self.assertEqual(res["pruned"], 5)
        self.assertEqual(res["remaining"], 30)
        mock_client.delete_objects.assert_called_once()
        args, kwargs = mock_client.delete_objects.call_args
        deleted_keys = [o["Key"] for o in kwargs["Delete"]["Objects"]]
        self.assertEqual(len(deleted_keys), 5)
        # Oldest 5 (days 0 to 4) must be the ones deleted
        expected_deleted = {f"daily/backup_{i:02d}.enc" for i in range(5)}
        self.assertEqual(set(deleted_keys), expected_deleted)

    def test_prune_r2_backups_unconfigured(self):
        """Returns error result gracefully if Cloudflare R2 credentials are missing."""
        with patch("services.backup_service.get_r2_client", return_value=None):
            res = backup_service.prune_r2_backups(keep_count=30)
        self.assertFalse(res["success"])
        self.assertEqual(res["pruned"], 0)
        self.assertIn("unconfigured", res["error"])

    async def test_admin_r2_prune_slash_command(self):
        """Tests /admin_r2_prune officer slash command execution."""
        bot = MagicMock()
        cog = BackupMaintenanceCog(bot)

        interaction = MagicMock(spec=discord.Interaction)
        interaction.response = MagicMock()
        interaction.response.defer = AsyncMock()
        interaction.followup = MagicMock()
        interaction.followup.send = AsyncMock()

        with patch("cogs.backup_maintenance.is_officer", return_value=True), \
             patch("services.backup_service.prune_r2_backups", return_value={"success": True, "pruned": 8, "remaining": 30}):
            await cog.admin_r2_prune.callback(cog, interaction, keep_count=30)

        interaction.response.defer.assert_called_once_with(ephemeral=True)
        interaction.followup.send.assert_called_once()
        args, kwargs = interaction.followup.send.call_args
        embed = kwargs.get("embed")
        self.assertIsNotNone(embed)
        self.assertIn("Retention Pruning", embed.title)

    async def test_admin_commands_have_manage_guild_default_permissions(self):
        """Ensures admin slash commands have native Discord manage_guild permissions."""
        bot = MagicMock()
        cog = BackupMaintenanceCog(bot)

        for cmd in (cog.admin_backup_now, cog.admin_outbox_status, cog.admin_outbox_retry, cog.admin_r2_prune):
            self.assertIsNotNone(cmd.default_permissions)
            perms = cmd.default_permissions
            self.assertTrue(perms.manage_guild)
