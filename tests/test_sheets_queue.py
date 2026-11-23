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


def test_pace_sheets_api_call_clones_batch_update_dicts_across_429_retries(monkeypatch):
    """
    Regression test for LUNARIS-BOT-9: gspread.Worksheet.batch_update mutates
    each dict's 'range' key in-place (d['range'] = f\"'{self.title}'!{d['range']}\").
    Ensure pace_sheets_api_call clones list-of-dict arguments before each attempt
    so retries never receive double-prefixed ranges like \"'DB'!'DB'!H123\".
    """
    from services.sheets_queue import SheetsTransientError, pace_sheets_api_call

    monkeypatch.setattr("time.sleep", lambda _s: None)
    seen_ranges = []
    attempts = {"count": 0}

    def fake_gspread_batch_update(data, value_input_option="USER_ENTERED"):
        attempts["count"] += 1
        for d in data:
            d["range"] = f"'DB'!{d['range']}"
        seen_ranges.append([d["range"] for d in data])
        if attempts["count"] < 3:
            raise SheetsTransientError("APIError: [429]: Quota exceeded", status_code=429, retry_after=0.01)
        return {"totalUpdatedCells": len(data)}

    original_payload = [{"range": "H123", "values": [[158635]]}, {"range": "AC123:AD123", "values": [[True, "YES"]]}]
    result = pace_sheets_api_call(fake_gspread_batch_update, original_payload, value_input_option="USER_ENTERED")

    assert result == {"totalUpdatedCells": 2}
    assert attempts["count"] == 3
    # Every attempt must see a single 'DB'! prefix (never 'DB'!'DB'!H123)
    assert seen_ranges == [
        ["'DB'!H123", "'DB'!AC123:AD123"],
        ["'DB'!H123", "'DB'!AC123:AD123"],
        ["'DB'!H123", "'DB'!AC123:AD123"],
    ]
    # Caller's original payload must also remain unmutated
    assert original_payload[0]["range"] == "H123"

