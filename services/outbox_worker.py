"""
services/outbox_worker.py
Asynchronous Outbox Dispatcher & Dual-Write Replay Daemon.
Consumes durable outbox events from SQLite and executes idempotent sync operations
against Supabase PostgreSQL with exponential backoff, jitter, and dead-letter alerting.
"""

import asyncio
import logging
import random
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, Optional

from db.outbox import (
    fetch_pending_outbox_events,
    mark_outbox_event_completed,
    mark_outbox_event_retry,
    mark_outbox_event_failed,
    prune_completed_outbox_events,
    get_outbox_stats,
    replay_failed_outbox_events,
)
from services import supabase_service
from services.alert_service import send_officer_alert

logger = logging.getLogger("OutboxWorker")


def _dispatch_event_sync(event_type: str, payload: Dict[str, Any]) -> None:
    """Executes the matching Supabase sync operation synchronously inside a worker thread."""
    if event_type == "LOA_SYNC":
        supabase_service.sync_member_loa_to_supabase(
            discord_id=payload.get("discord_id"),
            ign=payload.get("ign"),
            date_events_map=payload.get("date_events_map", {}),
            status=payload.get("status", "EXCUSED"),
            reason=payload.get("reason", "")
        )
    elif event_type == "AUCTION_REQUEST_SYNC":
        supabase_service.sync_auction_requests_to_supabase(
            payload.get("units", []),
            raise_on_error=True
        )
    elif event_type == "AUCTION_STATUS_SYNC":
        supabase_service.update_auction_request_status_in_supabase(
            payload.get("request_id"),
            payload.get("status"),
            raise_on_error=True
        )
    elif event_type == "AUCTION_CANCEL_ITEM":
        supabase_service.cancel_single_auction_item_in_supabase(
            payload.get("message_id"),
            payload.get("item_name"),
            raise_on_error=True
        )
    elif event_type == "AUCTION_CANCEL_ALL":
        supabase_service.cancel_auction_requests_in_supabase(
            payload.get("message_id"),
            raise_on_error=True
        )
    elif event_type == "MEMBER_PROFILE_SYNC":
        supabase_service.sync_member_profile(**payload)
    elif event_type == "MEMBER_IGN_SYNC":
        supabase_service.update_member_ign_in_supabase(
            old_ign=payload.get("old_ign", ""),
            new_ign=payload.get("new_ign", ""),
            discord_id=payload.get("discord_id"),
            raise_on_error=True,
        )
    else:
        raise ValueError(f"Unknown outbox event_type: {event_type}")


async def process_single_outbox_event(event: Dict[str, Any]) -> bool:
    """
    Processes one outbox event in a background thread.
    Returns True if succeeded, False if retried or permanently failed.
    """
    event_id = event["id"]
    event_type = event["event_type"]
    payload = event["payload"]
    retry_count = event.get("retry_count", 0)
    max_retries = event.get("max_retries", 10)

    try:
        await asyncio.to_thread(_dispatch_event_sync, event_type, payload)
        mark_outbox_event_completed(event_id)
        logger.debug(f"[Outbox] Successfully synced event #{event_id} ({event_type}) to Supabase.")
        return True
    except Exception as exc:
        next_count = retry_count + 1
        err_msg = str(exc)
        logger.warning(f"[Outbox] Error syncing event #{event_id} ({event_type}) [attempt {next_count}/{max_retries}]: {err_msg}")

        if next_count >= max_retries:
            mark_outbox_event_failed(event_id, err_msg)
            logger.error(f"[Outbox] Event #{event_id} ({event_type}) exceeded max retries ({max_retries}). Marked FAILED.")
            try:
                await send_officer_alert(
                    title="🚨 Supabase Dual-Write Outbox Failure",
                    description=f"Event #{event_id} (`{event_type}`) failed permanently after {max_retries} retries.\nError: `{err_msg[:250]}`",
                    severity="critical",
                    category=f"outbox_dead_letter_{event_id}"
                )
            except Exception as alert_err:
                logger.debug(f"Failed to dispatch outbox failure alert: {alert_err}")
        else:
            delay = min(300.0, (2 ** retry_count) * 3.0 + random.uniform(0.5, 3.0))
            next_retry_at = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
            mark_outbox_event_retry(event_id, err_msg, next_retry_at, next_count)

        return False


async def drain_outbox_batch(batch_size: int = 25) -> Dict[str, int]:
    """Fetches and executes a single batch of pending outbox events."""
    events = await asyncio.to_thread(fetch_pending_outbox_events, batch_size)
    counts = {"processed": len(events), "succeeded": 0, "failed": 0}

    for event in events:
        success = await process_single_outbox_event(event)
        if success:
            counts["succeeded"] += 1
        else:
            counts["failed"] += 1

    return counts


class OutboxWorker:
    """Background daemon managing periodic outbox processing, self-healing, and shutdown draining."""

    def __init__(self, poll_interval_seconds: float = 10.0, scavenge_interval_seconds: float = 21600.0):
        self.poll_interval = poll_interval_seconds
        self.scavenge_interval = scavenge_interval_seconds
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._last_prune_time: float = 0.0
        self._last_scavenge_time: float = 0.0

    def start(self) -> None:
        if self._running or self._task is not None:
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop(), name="outbox_worker_loop")
        logger.info(f"🔄 OutboxWorker started (polling every {self.poll_interval}s).")

    async def _run_loop(self) -> None:
        while self._running:
            try:
                await drain_outbox_batch()

                now_mono = asyncio.get_running_loop().time()

                # Periodic pruning once every 24 hours
                if now_mono - self._last_prune_time > 86400.0:
                    pruned = await asyncio.to_thread(prune_completed_outbox_events, 48)
                    if pruned:
                        logger.info(f"🧹 Pruned {pruned} old completed outbox events.")
                    self._last_prune_time = now_mono

                # Periodic dead-letter scavenging (every 6 hours)
                if now_mono - self._last_scavenge_time > self.scavenge_interval:
                    self._last_scavenge_time = now_mono
                    await self._scavenge_dead_letters()

            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error(f"[OutboxWorker] Unexpected loop error: {exc}", exc_info=True)

            try:
                await asyncio.sleep(self.poll_interval)
            except asyncio.CancelledError:
                break

    async def _scavenge_dead_letters(self) -> int:
        """Inspects for failed outbox events and attempts recovery if Supabase is healthy."""
        try:
            stats = await asyncio.to_thread(get_outbox_stats)
            failed_count = stats.get("FAILED", 0)
            if failed_count == 0:
                return 0

            # Verify Supabase database connectivity before waking dead letters
            is_healthy = await asyncio.to_thread(self._check_supabase_health)
            if not is_healthy:
                logger.warning(
                    f"⚠️ [Outbox Scavenger] Found {failed_count} dead-letter events, but Supabase connection is currently unhealthy. Deferring replay."
                )
                return 0

            replayed = await asyncio.to_thread(replay_failed_outbox_events, 48, 100)
            if replayed:
                logger.info(f"🔄 [Outbox Scavenger] Successfully replayed {replayed} dead-letter events back into PENDING queue.")
            return replayed
        except Exception as scavenge_err:
            logger.warning(f"[Outbox Scavenger] Error during dead-letter scavenging: {scavenge_err}")
            return 0

    def _check_supabase_health(self) -> bool:
        """Synchronously checks if Supabase PostgreSQL is reachable."""
        try:
            conn = supabase_service.get_pg_connection()
            if not conn:
                return False
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
            conn.close()
            return True
        except Exception:
            return False

    async def replay_dead_letters(self, max_age_hours: int = 48, limit: int = 100) -> int:
        """Public method to manually or programmatically trigger dead-letter replay."""
        return await asyncio.to_thread(replay_failed_outbox_events, max_age_hours, limit)

    async def stop(self) -> None:
        """Gracefully cancels the worker loop and executes a final drain."""
        if not self._running:
            return
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

        logger.info("🛑 OutboxWorker stopped. Performing final shutdown drain...")
        try:
            summary = await drain_outbox_batch(batch_size=50)
            logger.info(f"🏁 Outbox final drain completed: {summary}")
        except Exception as drain_err:
            logger.warning(f"Error during outbox final drain: {drain_err}")


_global_outbox_worker: Optional[OutboxWorker] = None


def get_outbox_worker() -> OutboxWorker:
    global _global_outbox_worker
    if _global_outbox_worker is None:
        _global_outbox_worker = OutboxWorker()
    return _global_outbox_worker
