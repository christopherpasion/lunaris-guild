import asyncio
import pytest
from unittest.mock import MagicMock, patch
from services.sheets_queue import SheetWriteQueue


def test_sheets_queue_non_blocking_retry():
    """
    Validates that a failing sync does not block subsequent valid queue items.
    Enqueues an invalid/failing row followed by 5 valid rows;
    all valid rows must process immediately while the failing row is scheduled for delayed retry.
    """
    async def _test():
        queue = SheetWriteQueue(min_interval_seconds=0.01, max_retries=3)
        loop = asyncio.get_running_loop()
        queue.start(loop=loop)

        processed_order = []

        def mock_execute(ign, data):
            if ign == "failing_user":
                return False
            processed_order.append(ign)
            return True

        with patch("services.sheets.execute_coalesced_member_update", side_effect=mock_execute):
            # Enqueue failing user first
            await queue.enqueue("failing_user", "test", {"field": 1})

            # Enqueue 5 valid users immediately
            for i in range(5):
                await queue.enqueue(f"valid_user_{i}", "test", {"field": i})

            # Wait briefly for worker to process all 5 valid items
            for _ in range(50):
                if len(processed_order) >= 5:
                    break
                await asyncio.sleep(0.02)

            # Assert all 5 valid users processed immediately without waiting for failing_user backoff
            assert processed_order == [f"valid_user_{i}" for i in range(5)]
            assert queue.total_retried >= 1

        queue.stop()

    asyncio.run(_test())
