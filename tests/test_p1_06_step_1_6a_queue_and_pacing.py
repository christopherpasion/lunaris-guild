"""
Focused regression tests for TASK-P1-06 Step 1.6A:
- B05-F01: Per-identity/per-field monotonic queue versioning & stale-retry suppression
- B05-F02: Graceful drain_and_stop, stop/start recovery, shielded in-flight handling & failure tracking
- B05-F03: Coalesced & direct M:P percentages, Q:Y PvP modifiers, aliases, explicit zero vs OCR omission, no-op False
- B05-F23: Request-level HTTP pacing, single-batch DB consolidation, 429 cooldown/backoff & 5v5 export capacity limits
"""

import asyncio
import threading
import time
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest

from services import sheets as sheets_service
from services.sheets_queue import (
    SheetWriteQueue,
    SheetsRequestPacer,
    classify_sheets_exception,
    pacer_execution_context,
)


class _FakeHttpResponse:
    def __init__(self, status_code: int, headers: Dict[str, str] | None = None, text: str = ""):
        self.status_code = status_code
        self.headers = headers or {}
        self.text = text


class _FakeGspreadAPIError(Exception):
    def __init__(self, status_code: int, message: str, retry_after: str | None = None):
        super().__init__(message)
        headers = {"Retry-After": retry_after} if retry_after is not None else {}
        self.response = _FakeHttpResponse(status_code=status_code, headers=headers, text=message)


def _make_mock_db_client(member_ign: str = "TestHero"):
    """Creates a mocked gspread client + DB worksheet with row 3 matching `member_ign`."""
    db_ws = MagicMock()
    db_ws.title = "DB"
    db_ws.get_all_values.return_value = [
        ["IGN", "CLASS", "GEAR"],
        ["OtherMember", "Paladin", "400000"],
        [member_ign, "Sniper", "500000"],
    ]

    sh = MagicMock()
    sh.worksheets.return_value = [db_ws]

    client = MagicMock()
    client.open_by_key.return_value = sh
    return client, sh, db_ws


def _make_mock_5v5_client():
    """Creates a mocked gspread client + 5v5_PvP worksheet."""
    pvp_ws = MagicMock()
    pvp_ws.title = "5v5_PvP"

    sh = MagicMock()
    sh.worksheets.return_value = [pvp_ws]

    client = MagicMock()
    client.open_by_key.return_value = sh
    return client, sh, pvp_ws


# ---------------------------------------------------------------------------
# B05-F01: Monotonic Queue Versioning, Concurrent Enqueue & Stale Retry Drops
# ---------------------------------------------------------------------------


def test_b05_f01_concurrent_enqueue_dedups_tokens_and_preserves_latest():
    async def _run():
        pacer = SheetsRequestPacer(min_interval_seconds=0.0)
        q = SheetWriteQueue(
            min_interval_seconds=0.0,
            request_pacer=pacer,
            base_backoff_seconds=0.01,
        )
        written: Dict[str, Dict[str, Any]] = {}
        call_counts: Dict[str, int] = {}

        def _fake_exec(ign: str, data: dict) -> bool:
            key = ign.lower()
            call_counts[key] = call_counts.get(key, 0) + 1
            written.setdefault(key, {}).update(data)
            return True

        with patch("services.sheets.execute_coalesced_member_update", side_effect=_fake_exec):
            # Hold worker lock briefly by enqueuing before start so concurrent enqueues coalesce cleanly
            await asyncio.gather(
                *(q.enqueue("HeroAlpha", "stats", {f"field_{i}": i, "hp": 1000 + i}) for i in range(15)),
                *(q.enqueue("HeroBeta", "stats", {"base_atk": 500 + j}) for j in range(10)),
            )
            written.clear()
            call_counts.clear()

            q2 = SheetWriteQueue(
                min_interval_seconds=0.0,
                request_pacer=SheetsRequestPacer(min_interval_seconds=0.0),
                base_backoff_seconds=0.01,
            )
            gate = threading.Event()

            def _gated_exec(ign: str, data: dict) -> bool:
                if ign.lower() == "blocker":
                    gate.wait(timeout=1.0)
                key = ign.lower()
                call_counts[key] = call_counts.get(key, 0) + 1
                written.setdefault(key, {}).update(data)
                return True

            with patch("services.sheets.execute_coalesced_member_update", side_effect=_gated_exec):
                q2.start()
                await q2.enqueue("Blocker", "stats", {"hp": 1})
                await asyncio.sleep(0.01)

                # Concurrently enqueue 20 rapid updates for HeroAlpha while worker is occupied on Blocker
                results = await asyncio.gather(
                    *(q2.enqueue("HeroAlpha", "stats", {f"k_{i}": i}) for i in range(20))
                )
                assert all(results)
                # Only 1 queue token must exist for HeroAlpha despite 20 concurrent enqueues
                assert q2.get_status()["queue_size"] == 1

                gate.set()
                drain_res = await q2.drain_and_stop(timeout=2.0)
                assert drain_res["drained"] is True
                assert call_counts["heroalpha"] == 1
                assert len(written["heroalpha"]) == 20

    asyncio.run(_run())


def test_b05_f01_stale_retry_never_overwrites_newer_committed_or_pending_or_inflight_revision():
    async def _run():
        # Scenario 1 & 4: A (hp=100, role='DPS') fails -> during backoff B (hp=200) succeeds ->
        # delayed retry of A MUST drop stale hp=100 while STILL delivering disjoint role='DPS'!
        q = SheetWriteQueue(
            min_interval_seconds=0.0,
            request_pacer=SheetsRequestPacer(min_interval_seconds=0.0),
            base_backoff_seconds=0.06,
            max_backoff_seconds=0.1,
        )
        sheet_state: Dict[str, Any] = {}
        observed_payloads: List[Dict[str, Any]] = []
        attempt_num = 0

        def _fake_exec(ign: str, data: dict) -> bool:
            nonlocal attempt_num
            attempt_num += 1
            observed_payloads.append(dict(data))
            if attempt_num == 1:
                # Revision A fails transiently
                raise _FakeGspreadAPIError(503, "Service Unavailable")
            sheet_state.update(data)
            return True

        with patch("services.sheets.execute_coalesced_member_update", side_effect=_fake_exec):
            q.start()
            # Enqueue Revision A: hp=100 + disjoint role='DPS'
            await q.enqueue("Valkyrie", "stats", {"hp": 100, "role": "DPS"})
            await asyncio.sleep(0.02)  # Attempt 1 fails and enters 60ms backoff

            # Enqueue Revision B while A is in backoff: updates hp=200 only
            await q.enqueue("Valkyrie", "stats", {"hp": 200})

            drain_res = await q.drain_and_stop(timeout=2.0)
            assert drain_res["drained"] is True

        # Final state MUST have hp=200 (never overwritten by stale 100) AND role='DPS' preserved!
        assert sheet_state["hp"] == 200
        assert sheet_state["role"] == "DPS"
        # Verify the retry payload after B succeeded did NOT contain hp=100
        assert observed_payloads[0] == {"hp": 100, "role": "DPS"}
        for later_payload in observed_payloads[1:]:
            assert later_payload.get("hp") != 100

        # Scenario 2: Full field superseding (A has hp=100 only, fails -> B has hp=200 while A is IN-FLIGHT)
        q_inflight = SheetWriteQueue(
            min_interval_seconds=0.0,
            request_pacer=SheetsRequestPacer(min_interval_seconds=0.0),
            base_backoff_seconds=0.02,
        )
        inflight_started = threading.Event()
        release_inflight = threading.Event()
        inflight_calls: List[Dict[str, Any]] = []
        final_hp: Dict[str, Any] = {}

        def _inflight_exec(ign: str, data: dict) -> bool:
            inflight_calls.append(dict(data))
            if data.get("hp") == 100:
                inflight_started.set()
                release_inflight.wait(timeout=1.0)
                raise _FakeGspreadAPIError(503, "Transient failure on A")
            final_hp.update(data)
            return True

        with patch("services.sheets.execute_coalesced_member_update", side_effect=_inflight_exec):
            q_inflight.start()
            await q_inflight.enqueue("InflightHero", "stats", {"hp": 100})
            await asyncio.to_thread(inflight_started.wait, 1.0)

            # Enqueue newer revision B (hp=200) while A (hp=100) is still executing in thread
            await q_inflight.enqueue("InflightHero", "stats", {"hp": 200})
            release_inflight.set()

            res2 = await q_inflight.drain_and_stop(timeout=2.0)
            assert res2["drained"] is True

        assert final_hp["hp"] == 200
        assert q_inflight.total_superseded >= 1
        assert inflight_calls == [{"hp": 100}, {"hp": 200}]

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# B05-F02: Graceful Drain, Stop/Start Recovery, Timeout & Failure Tracking
# ---------------------------------------------------------------------------


def test_b05_f02_stop_and_restart_preserves_pending_and_backoff_items():
    async def _run():
        q = SheetWriteQueue(
            min_interval_seconds=0.0,
            request_pacer=SheetsRequestPacer(min_interval_seconds=0.0),
            base_backoff_seconds=0.5,  # Long backoff so stop() interrupts during backoff
        )
        committed_rows: Dict[str, Dict[str, Any]] = {}
        should_fail = True

        def _exec(ign: str, data: dict) -> bool:
            if should_fail:
                raise _FakeGspreadAPIError(503, "Temporary outage")
            committed_rows.setdefault(ign.lower(), {}).update(data)
            return True

        with patch("services.sheets.execute_coalesced_member_update", side_effect=_exec):
            q.start()
            await q.enqueue("BackoffMember", "stats", {"hp": 777, "base_atk": 333})
            await asyncio.sleep(0.03)  # Fails attempt 1 and enters 0.5s backoff sleep

            # Enqueue another item right before synchronous stop()
            q._pending_coalesce["queuedmember"] = {
                "ign_key": "queuedmember",
                "ign_display": "QueuedMember",
                "types": {"stats"},
                "data": {"hp": 555},
                "field_versions": {"hp": 99},
                "attempts": 0,
                "enqueued_at": time.monotonic(),
            }
            q._latest_field_versions["queuedmember"] = {"hp": 99}

            # Immediate stop() cancels worker + retry timer, retaining uncommitted state
            q.stop()
            await asyncio.sleep(0.02)

            snap = q.get_pending_snapshot()
            assert "backoffmember" in snap
            assert "queuedmember" in snap

            # Restart queue and enqueue an additional field for BackoffMember (verifies _queued_keys isn't wedged!)
            should_fail = False
            q.start()
            ok_re = await q.enqueue("BackoffMember", "role", {"role": "UTILITY"})
            assert ok_re is True

            drain_res = await q.drain_and_stop(timeout=2.0)
            assert drain_res["drained"] is True
            assert drain_res["durable"] is False

        assert committed_rows["backoffmember"] == {"hp": 777, "base_atk": 333, "role": "UTILITY"}
        assert committed_rows["queuedmember"] == {"hp": 555}

    asyncio.run(_run())


def test_b05_f02_drain_timeout_reports_inflight_uncertain_and_recovers_failed_thread():
    async def _run():
        q = SheetWriteQueue(
            min_interval_seconds=0.0,
            request_pacer=SheetsRequestPacer(min_interval_seconds=0.0),
            base_backoff_seconds=0.01,
        )
        started_evt = threading.Event()
        release_evt = threading.Event()
        fail_slow = True
        saved: Dict[str, Dict[str, Any]] = {}

        def _slow_exec(ign: str, data: dict) -> bool:
            if ign.lower() == "slowhero" and fail_slow:
                started_evt.set()
                release_evt.wait(timeout=1.0)
                raise _FakeGspreadAPIError(503, "Slow timeout error")
            saved.setdefault(ign.lower(), {}).update(data)
            return True

        with patch("services.sheets.execute_coalesced_member_update", side_effect=_slow_exec):
            q.start()
            await q.enqueue("SlowHero", "stats", {"hp": 9999})
            await asyncio.to_thread(started_evt.wait, 1.0)
            await q.enqueue("WaitingHero", "stats", {"hp": 1111})

            # Drain with tight timeout while SlowHero is blocked inside run_in_executor
            res = await q.drain_and_stop(timeout=0.04)
            assert res["timed_out"] is True
            assert res["drained"] is False
            assert res["durable"] is False
            assert "slowhero" in res["inflight_uncertain"]
            assert "waitinghero" in res["pending_remaining"]

            # Now let the detached thread finish with failure, then restart and drain cleanly
            release_evt.set()
            await asyncio.sleep(0.05)

            fail_slow = False
            q.start()
            res_after = await q.drain_and_stop(timeout=2.0)
            assert res_after["drained"] is True

        assert saved["slowhero"] == {"hp": 9999}
        assert saved["waitinghero"] == {"hp": 1111}

    asyncio.run(_run())


def test_b05_f02_permanent_error_and_retry_exhaustion_recorded_in_failed_entries():
    async def _run():
        q = SheetWriteQueue(
            min_interval_seconds=0.0,
            request_pacer=SheetsRequestPacer(min_interval_seconds=0.0),
            max_retries=2,
            base_backoff_seconds=0.01,
        )
        calls: Dict[str, int] = {}

        def _failing_exec(ign: str, data: dict) -> bool:
            key = ign.lower()
            calls[key] = calls.get(key, 0) + 1
            if key == "bad404":
                raise _FakeGspreadAPIError(404, "Requested entity was not found")
            raise _FakeGspreadAPIError(503, "Backend unavailable")

        with patch("services.sheets.execute_coalesced_member_update", side_effect=_failing_exec):
            q.start()
            await q.enqueue("Bad404", "stats", {"hp": 10})
            await q.enqueue("RetryExhaust", "stats", {"hp": 20})
            res = await q.drain_and_stop(timeout=2.0)

        # Permanent 404 must NOT retry (1 attempt only); transient 503 runs initial + max_retries (3 attempts)
        assert calls["bad404"] == 1
        assert calls["retryexhaust"] == 3
        failed = q.get_failed_entries()
        assert "bad404" in failed
        assert failed["bad404"]["retryable"] is False
        assert "retryexhaust" in failed
        assert failed["retryexhaust"]["attempts"] == 3
        assert set(res["failed_keys"]) == {"bad404", "retryexhaust"}

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# B05-F03: Coalesced & Direct M:P Percentages, Q:Y Modifiers, Aliases & Zero/No-Op
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field_key,input_val,expected_col,expected_cell",
    [
        # M:P primary percentages & atk_percent alias
        ("pdmg_bonus", 18.5, "M3", "18.50%"),
        ("mdmg_bonus", "22.1%", "N3", "22.10%"),
        ("patk_percent", 14.25, "O3", "14.25%"),
        ("atk_percent", 9.75, "O3", "9.75%"),
        ("matk_percent", "31.0", "P3", "31.00%"),
        # Q:Y secondary PvP modifiers
        ("demi_human_dmg", 35.5, "Q3", "35.50%"),
        ("medium_dmg", 12, "R3", "12.00%"),
        ("reduction_druid", 8.5, "S3", "8.50%"),
        ("reduction_merchant", 7.25, "T3", "7.25%"),
        ("reduction_mage", "15%", "U3", "15.00%"),
        ("pdmg_reduction", 19.0, "V3", "19.00%"),
        ("mdmg_reduction", 11.4, "W3", "11.40%"),
        ("medium_reduction", 25.0, "X3", "25.00%"),
        ("demi_human_reduction", 40.2, "Y3", "40.20%"),
        # Aliases for combat stats, gear & enhancements
        ("def", 1450, "K3", 1450),
        ("mdef", 980, "L3", 980),
        ("gear", 612345, "C3", 612345),
        ("enh_weapon", "85", "Z3", 85),
        ("enh_accessories", "70 / 70", "AA3", "70 / 70"),
        ("enh_armor", "65 / 65 / 65", "AB3", "65 / 65 / 65"),
    ],
)
def test_b05_f03_individual_percentages_modifiers_and_aliases_write_via_direct_and_coalesced(
    field_key: str,
    input_val: Any,
    expected_col: str,
    expected_cell: Any,
):
    for fn in (
        sheets_service.update_sheet_member_stats,
        sheets_service.execute_coalesced_member_update,
    ):
        client, _sh, db_ws = _make_mock_db_client("TestHero")
        with (
            patch.object(sheets_service, "get_gspread_client", return_value=client),
            patch("services.supabase_service.sync_member_profile_to_supabase"),
            pacer_execution_context(SheetsRequestPacer(min_interval_seconds=0.0)),
        ):
            ok = fn("TestHero", {field_key: input_val})
            assert ok is True, f"{fn.__name__} failed for {field_key}={input_val!r}"
            assert db_ws.batch_update.call_count == 1
            batch_payload = db_ws.batch_update.call_args[0][0]
            range_map = {item["range"]: item["values"][0][0] for item in batch_payload}
            assert range_map == {expected_col: expected_cell}


def test_b05_f03_legacy_dmg_and_atk_matk_fallbacks_Explicit_zero_ocr_omission_and_noop_false():
    # 1. Explicit zero values write exact 0 / 0.00% without leaking unrequested legacy fallbacks
    client, _sh, db_ws = _make_mock_db_client("TestHero")
    with (
        patch.object(sheets_service, "get_gspread_client", return_value=client),
        patch("services.supabase_service.sync_member_profile_to_supabase"),
        pacer_execution_context(SheetsRequestPacer(min_interval_seconds=0.0)),
    ):
        ok = sheets_service.execute_coalesced_member_update(
            "TestHero",
            {
                "hp": 0,
                "gear": 0,
                "pdmg_bonus": 0,
                "demi_human_dmg": "0%",
                "enh_weapon": 0,
                "mdmg_bonus": None,
                "matk_percent": "",
            },
        )
        assert ok is True
        batch_payload = db_ws.batch_update.call_args[0][0]
        range_map = {item["range"]: item["values"][0][0] for item in batch_payload}
        assert range_map == {
            "H3": 0,
            "C3": 0,
            "M3": "0.00%",
            "Q3": "0.00%",
            "Z3": 0,
        }

    # 2. Legacy dmg_bonus / atk_matk_percent route properly when explicitly provided
    client_leg, _, db_ws_leg = _make_mock_db_client("TestHero")
    with (
        patch.object(sheets_service, "get_gspread_client", return_value=client_leg),
        patch("services.supabase_service.sync_member_profile_to_supabase"),
        pacer_execution_context(SheetsRequestPacer(min_interval_seconds=0.0)),
    ):
        ok_leg = sheets_service.execute_coalesced_member_update(
            "TestHero",
            {"class": "High Wizard", "dmg_bonus": 27.5, "atk_matk_percent": 33.0},
        )
        assert ok_leg is True
        leg_map = {item["range"]: item["values"][0][0] for item in db_ws_leg.batch_update.call_args[0][0]}
        assert leg_map == {"M3": "0.00%", "N3": "27.50%", "O3": "0.00%", "P3": "33.00%"}

    # 3. Deliberate OCR omission: Enhance-only OCR screen (0 defaults + model_used) does NOT wipe existing H:Y columns
    client_ocr, _, db_ws_ocr = _make_mock_db_client("TestHero")
    with (
        patch.object(sheets_service, "get_gspread_client", return_value=client_ocr),
        patch("services.supabase_service.sync_member_profile_to_supabase"),
        pacer_execution_context(SheetsRequestPacer(min_interval_seconds=0.0)),
    ):
        ok_ocr = sheets_service.execute_coalesced_member_update(
            "TestHero",
            {
                "model_used": "gemini-2.5-flash",
                "is_refine_screen": True,
                "hp": 0,
                "base_atk": 0,
                "pdmg_bonus": 0.0,
                "demi_human_dmg": 0.0,
                "enhancement_weapon": "90",
            },
        )
        assert ok_ocr is True
        ocr_map = {item["range"]: item["values"][0][0] for item in db_ws_ocr.batch_update.call_args[0][0]}
        assert ocr_map == {"Z3": 90}

    # 4. Empty, unsupported, or invalid-only payloads MUST return False with 0 Google Sheets calls
    client_noop, _, db_ws_noop = _make_mock_db_client("TestHero")
    with patch.object(sheets_service, "get_gspread_client", return_value=client_noop):
        for bad_payload in (
            {},
            {"completely_unknown_key": 123},
            {"role": "INVALID_ROLE"},
            {"title": "NotARealTitle"},
            {"card_census": "invalid_card"},
            {"hp": None, "pdmg_bonus": ""},
        ):
            assert sheets_service.update_sheet_member_stats("TestHero", bad_payload) is False
            assert sheets_service.execute_coalesced_member_update("TestHero", bad_payload) is False
        assert client_noop.open_by_key.call_count == 0
        assert db_ws_noop.batch_update.call_count == 0


# ---------------------------------------------------------------------------
# B05-F23: Request-Level Rate Pacing, Single-Batch Consolidation & 5v5 Caps
# ---------------------------------------------------------------------------


def test_b05_f23_consolidated_db_batch_and_request_level_pacing():
    client, sh, db_ws = _make_mock_db_client("TestHero")
    pacer = SheetsRequestPacer(min_interval_seconds=0.025)

    combined_payload = {
        "hp": 450000,
        "pdmg_bonus": 24.5,
        "demi_human_dmg": 38.0,
        "enh_weapon": 95,
        "role": "DPS",
        "class": "lk",
        "update_class": True,
        "build": " Spear Pierce ",
        "has_ultimate": True,
        "card_census": "both",
    }

    t0 = time.monotonic()
    with (
        patch.object(sheets_service, "get_gspread_client", return_value=client),
        patch.object(sheets_service, "sync_gl_lineup_icons"),
        patch("services.supabase_service.sync_member_profile_to_supabase"),
        patch("services.supabase_service.update_member_role_in_supabase"),
        patch("services.supabase_service.update_member_class_in_supabase"),
        patch("services.supabase_service.update_member_build_in_supabase"),
        pacer_execution_context(pacer),
    ):
        ok = sheets_service.execute_coalesced_member_update("TestHero", combined_payload)
    elapsed = time.monotonic() - t0

    assert ok is True
    # Consolidated into ONE open_by_key + ONE worksheets + ONE get_all_values + ONE batch_update = 4 HTTP calls!
    assert client.open_by_key.call_count == 1
    assert sh.worksheets.call_count == 1
    assert db_ws.get_all_values.call_count == 1
    assert db_ws.batch_update.call_count == 1
    assert pacer.total_requests == 4
    # 4 paced HTTP calls -> 3 intervals of >= 0.025s (~0.075s), NOT paced per cell range (9 cell ranges would take >=0.20s)
    assert elapsed >= 0.065

    batch_payload = db_ws.batch_update.call_args[0][0]
    by_range = {item["range"]: item["values"] for item in batch_payload}
    assert by_range["H3"] == [[450000]]
    assert by_range["M3"] == [["24.50%"]]
    assert by_range["Q3"] == [["38.00%"]]
    assert by_range["Z3"] == [[95]]
    assert by_range["G3"] == [["DPS"]]
    assert by_range["B3"] == [["Lord Knight"]]
    assert by_range["D3"] == [["Spear Pierce"]]
    assert by_range["AC3:AD3"] == [[True, "YES"]]
    assert by_range["AE3:AH3"] == [[True, True, True, False]]


def test_b05_f23_429_rate_limit_classification_cooldown_and_retry_recovery():
    async def _run():
        err_429 = _FakeGspreadAPIError(429, "Quota exceeded for quota metric 'Write requests'", retry_after="0.04")
        retryable, code, retry_after = classify_sheets_exception(err_429)
        assert (retryable, code, retry_after) == (True, 429, 0.04)

        pacer = SheetsRequestPacer(min_interval_seconds=0.005)
        q = SheetWriteQueue(
            min_interval_seconds=0.005,
            request_pacer=pacer,
            base_backoff_seconds=0.02,
        )

        client, _sh, db_ws = _make_mock_db_client("TestHero")
        calls = 0

        def _flaky_batch(updates, value_input_option="USER_ENTERED"):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise err_429
            return {"totalUpdatedCells": len(updates)}

        db_ws.batch_update.side_effect = _flaky_batch

        with (
            patch.object(sheets_service, "get_gspread_client", return_value=client),
            patch("services.supabase_service.sync_member_profile_to_supabase"),
        ):
            q.start()
            await q.enqueue("TestHero", "stats", {"pdmg_bonus": 15.0})
            res = await q.drain_and_stop(timeout=2.0)

        assert res["drained"] is True
        assert calls == 2
        assert pacer.rate_limit_hits >= 1
        assert q.total_retried == 1
        assert q.total_processed == 1

    asyncio.run(_run())


def test_b05_f23_5v5_export_capacity_truthfulness_and_truncation_reporting():
    def _make_team(idx: int, starter_count: int = 5, reserve_count: int = 1) -> Dict[str, Any]:
        members = [
            {"ign": f"Starter_{idx}_{s}", "class_name": "Sniper", "role_type": "STARTER"}
            for s in range(starter_count)
        ] + [
            {"ign": f"Reserve_{idx}_{r}", "class_name": "High Priest", "role_type": "RESERVE"}
            for r in range(reserve_count)
        ]
        return {
            "team_name": f"Squad_{idx}",
            "status": "FULL",
            "captain_ign": f"Starter_{idx}_0",
            "members": members,
        }

    def _make_fa(idx: int) -> Dict[str, Any]:
        return {"ign": f"FA_{idx}", "class_name": "Paladin", "role_type": "FREE_MEMBER"}

    # 1. Exact capacity boundary (20 teams, 50 free agents, 5 starters + 1 reserve) -> True
    client_ok, _, ws_ok = _make_mock_5v5_client()
    pacer = SheetsRequestPacer(min_interval_seconds=0.0)
    with (
        patch.object(sheets_service, "get_gspread_client", return_value=client_ok),
        pacer_execution_context(pacer),
    ):
        ok = sheets_service.sync_5v5_pvp_to_sheet(
            [_make_team(i) for i in range(20)],
            [_make_fa(j) for j in range(50)],
        )
    assert ok is True
    assert ws_ok.batch_update.call_count == 1
    assert pacer.total_requests == 3  # open_by_key + worksheets + 1 batch_update
    rep_ok = sheets_service.get_last_5v5_export_report()
    assert rep_ok["ok"] is True
    assert rep_ok["truncated"] is False
    assert rep_ok["teams_exported"] == 20
    assert rep_ok["teams_omitted"] == 0
    assert rep_ok["free_agents_exported"] == 50
    assert rep_ok["free_agents_omitted"] == 0

    # 2. Exceeding 20 teams & 50 free agents & role slots -> writes available slots, returns False + exact omission report
    client_over, _, ws_over = _make_mock_5v5_client()
    over_teams = [_make_team(0, starter_count=6, reserve_count=2)] + [_make_team(i) for i in range(1, 22)]
    over_fas = [_make_fa(j) for j in range(53)]

    with (
        patch.object(sheets_service, "get_gspread_client", return_value=client_over),
        pacer_execution_context(SheetsRequestPacer(min_interval_seconds=0.0)),
    ):
        bool_res = sheets_service.sync_5v5_pvp_to_sheet(over_teams, over_fas)
        detail_res = sheets_service.sync_5v5_pvp_to_sheet(over_teams, over_fas, return_details=True)

    assert bool_res is False
    assert ws_over.batch_update.call_count == 2
    assert detail_res["ok"] is False
    assert detail_res["sheet_written"] is True
    assert detail_res["truncated"] is True
    assert detail_res["teams_total"] == 22
    assert detail_res["teams_exported"] == 20
    assert detail_res["teams_omitted"] == 2
    assert detail_res["free_agents_total"] == 53
    assert detail_res["free_agents_exported"] == 50
    assert detail_res["free_agents_omitted"] == 3
    assert detail_res["role_members_omitted"] == 2
