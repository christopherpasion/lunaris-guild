import unittest
from unittest.mock import MagicMock, patch
import psycopg2
import services.supabase_service as supabase_service
from services.outbox_worker import process_single_outbox_event
from db.outbox import init_outbox_tables, enqueue_outbox_event, fetch_pending_outbox_events, get_outbox_stats
from db.connection import get_sqlite_connection


class TestPostgresDeadlockElimination(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        init_outbox_tables()
        # Clean outbox table
        conn = get_sqlite_connection()
        try:
            conn.execute("DELETE FROM outbox_events;")
            conn.commit()
        finally:
            conn.close()

    def test_cancel_auction_requests_sql_has_deterministic_lock_ordering(self):
        """Verifies multi-row auction cancellation orders locks by id ASC FOR UPDATE."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_cur.rowcount = 3

        @patch("services.supabase_service.get_pg_connection", return_value=mock_conn)
        @patch("services.supabase_service._db_transaction")
        def _run(mock_tx, mock_get_conn):
            mock_tx.return_value.__enter__.return_value = mock_cur
            res = supabase_service.cancel_auction_requests_in_supabase(12345)
            self.assertTrue(res)
            mock_cur.execute.assert_called_once()
            sql, params = mock_cur.execute.call_args[0]
            self.assertIn("ORDER BY id ASC", sql)
            self.assertIn("FOR UPDATE", sql)
            self.assertIn("WHERE id IN (", sql)
            self.assertEqual(params, ("12345-%",))

        _run()

    def test_cancel_single_auction_item_sql_has_deterministic_lock_ordering(self):
        """Verifies single-item cancellation orders locks by id ASC FOR UPDATE."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_cur.rowcount = 1

        @patch("services.supabase_service.get_pg_connection", return_value=mock_conn)
        @patch("services.supabase_service._db_transaction")
        def _run(mock_tx, mock_get_conn):
            mock_tx.return_value.__enter__.return_value = mock_cur
            res = supabase_service.cancel_single_auction_item_in_supabase(12345, "Gladiator Sword")
            self.assertTrue(res)
            mock_cur.execute.assert_called_once()
            sql, params = mock_cur.execute.call_args[0]
            self.assertIn("ORDER BY id ASC", sql)
            self.assertIn("FOR UPDATE", sql)
            self.assertIn("WHERE id IN (", sql)
            self.assertEqual(params, ("12345-%", "Gladiator Sword", "Gladiator Sword"))

        _run()

    def test_sync_auction_requests_sorts_records_by_request_id(self):
        """Verifies batch upserts are sorted by request_id ascending to prevent cross-batch deadlocks."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()

        unsorted_units = [
            {"request_id": "req-99", "item": "Bow", "status": "Pending"},
            {"request_id": "req-01", "item": "Sword", "status": "Pending"},
            {"request_id": "req-45", "item": "Shield", "status": "Pending"},
        ]

        @patch("services.supabase_service.get_pg_connection", return_value=mock_conn)
        @patch("services.supabase_service._db_transaction")
        @patch("psycopg2.extras.execute_batch")
        def _run(mock_batch, mock_tx, mock_get_conn):
            mock_tx.return_value.__enter__.return_value = mock_cur
            res = supabase_service.sync_auction_requests_to_supabase(unsorted_units)
            self.assertTrue(res)
            mock_batch.assert_called_once()
            cur, sql, records = mock_batch.call_args[0]
            sorted_ids = [r[0] for r in records]
            self.assertEqual(sorted_ids, ["req-01", "req-45", "req-99"])

        _run()

    def test_raise_on_error_behavior(self):
        """Verifies raise_on_error=True re-raises exceptions while False returns False."""
        db_err = psycopg2.OperationalError("Simulated database outage")

        with patch("services.supabase_service.get_pg_connection", side_effect=db_err):
            # 1. cancel_auction_requests_in_supabase
            self.assertFalse(supabase_service.cancel_auction_requests_in_supabase(12345, raise_on_error=False))
            with self.assertRaises(psycopg2.OperationalError):
                supabase_service.cancel_auction_requests_in_supabase(12345, raise_on_error=True)

            # 2. cancel_single_auction_item_in_supabase
            self.assertFalse(supabase_service.cancel_single_auction_item_in_supabase(12345, "ItemA", raise_on_error=False))
            with self.assertRaises(psycopg2.OperationalError):
                supabase_service.cancel_single_auction_item_in_supabase(12345, "ItemA", raise_on_error=True)

            # 3. update_auction_request_status_in_supabase
            self.assertFalse(supabase_service.update_auction_request_status_in_supabase("req-01", "Awarded", raise_on_error=False))
            with self.assertRaises(psycopg2.OperationalError):
                supabase_service.update_auction_request_status_in_supabase("req-01", "Awarded", raise_on_error=True)

            # 4. sync_auction_requests_to_supabase
            self.assertFalse(supabase_service.sync_auction_requests_to_supabase([{"request_id": "req-01"}], raise_on_error=False))
            with self.assertRaises(psycopg2.OperationalError):
                supabase_service.sync_auction_requests_to_supabase([{"request_id": "req-01"}], raise_on_error=True)

    async def test_outbox_worker_catches_propagated_error_and_retries(self):
        """Ensures OutboxWorker genuinely receives exceptions when dual-write fails and retries."""
        ev_id = enqueue_outbox_event("AUCTION_CANCEL_ALL", {"message_id": 99999}, max_retries=5)
        events = fetch_pending_outbox_events(limit=1)
        event = [e for e in events if e["id"] == ev_id][0]

        with patch("services.supabase_service.cancel_auction_requests_in_supabase", side_effect=psycopg2.OperationalError("Deadlock detected")):
            success = await process_single_outbox_event(event)

        # Must report False so event stays in retry queue rather than falsely marking COMPLETED
        self.assertFalse(success)

        stats = get_outbox_stats()
        self.assertEqual(stats["PENDING"], 1)
        self.assertEqual(stats["COMPLETED"], 0)
