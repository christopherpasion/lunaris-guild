import unittest
from unittest.mock import MagicMock, patch
import scripts.remediation.remediate_floor_discord_id_placeholder as rem

class TestFloorRemediationGuard(unittest.TestCase):
    def test_remediation_dry_run_success_with_assertions(self):
        """Verifies remediation script runs assertions and rolls back by default."""
        mock_cur = MagicMock()
        mock_cur.rowcount = 1
        # 1. Pre-remediation snapshot row
        mock_cur.fetchone.side_effect = [
            (
                "1833915b-3cbb-4d31-867b-5d87151c9a90", "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
                "Floor", "High Priest", "DPS", "Active", "Member", 0.0, 0.0, 0.0,
                "888899991111222233", "Leaf", "2026-11-03 08:59:18", "2026-11-03 11:24:11"
            ),
            # 2. Slot row
            (39, "OCCUPIED"),
            # 3. Post-update returning row
            (
                "1833915b-3cbb-4d31-867b-5d87151c9a90", "Floor", None, None, "High Priest", "DPS", "Active", "2026-11-03 12:00:00"
            )
        ]
        # 4. Available slots row
        mock_cur.fetchall.return_value = [(78,), (142,)]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        with patch("psycopg2.connect", return_value=mock_conn), \
             patch.dict("os.environ", {"DATABASE_URL": "postgresql://mock:mock@localhost:5432/db"}):
            rem.run_remediation(dry_run=True)
            mock_conn.rollback.assert_called_once()
            mock_conn.commit.assert_not_called()

    def test_remediation_fails_closed_on_unexpected_placeholder(self):
        """If discord_id is NOT the proven placeholder, it aborts immediately."""
        mock_cur = MagicMock()
        mock_cur.fetchone.return_value = (
            "1833915b-3cbb-4d31-867b-5d87151c9a90", "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
            "Floor", "High Priest", "DPS", "Active", "Member", 0.0, 0.0, 0.0,
            "111122223333444455", "Different", "2026-11-03 08:59:18", "2026-11-03 11:24:11"
        )
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        with patch("psycopg2.connect", return_value=mock_conn), \
             patch.dict("os.environ", {"DATABASE_URL": "postgresql://mock:mock@localhost:5432/db"}):
            with self.assertRaises(AssertionError) as ctx:
                rem.run_remediation(dry_run=True)
            self.assertIn("Expected placeholder discord_id", str(ctx.exception))
            mock_conn.rollback.assert_called()

    def test_remediation_fails_closed_if_slot_is_not_39(self):
        """If Floor is not in Slot 39, remediation aborts immediately."""
        mock_cur = MagicMock()
        mock_cur.fetchone.side_effect = [
            (
                "1833915b-3cbb-4d31-867b-5d87151c9a90", "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
                "Floor", "High Priest", "DPS", "Active", "Member", 0.0, 0.0, 0.0,
                "888899991111222233", "Leaf", "2026-11-03 08:59:18", "2026-11-03 11:24:11"
            ),
            (79, "OCCUPIED")  # Unexpected slot
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        with patch("psycopg2.connect", return_value=mock_conn), \
             patch.dict("os.environ", {"DATABASE_URL": "postgresql://mock:mock@localhost:5432/db"}):
            with self.assertRaises(AssertionError) as ctx:
                rem.run_remediation(dry_run=True)
            self.assertIn("Expected Slot 39 OCCUPIED", str(ctx.exception))
            mock_conn.rollback.assert_called()

if __name__ == '__main__':
    unittest.main()
