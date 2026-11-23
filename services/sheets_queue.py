"""
services/sheets_queue.py
Asynchronous Write-Behind Queue & Request-Level Rate-Limit Shield for Google Sheets.

Protects against Google Sheets API 429 quota exhaustion (RESOURCE_EXHAUSTED)
by coalescing rapid successive updates per member with per-field monotonic
sequence numbers (preventing stale retries from overwriting newer state),
providing bounded graceful drain/shutdown semantics, and enforcing shared
HTTP-request-level pacing with exponential backoff and jitter.

Note: This queue buffers accepted revisions in process memory only (`durable=False`);
it is not a persistent cross-process outbox.
"""

import asyncio
import contextvars
import functools
import logging
import random
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Dict, Optional, Set, Tuple

logger = logging.getLogger("SheetsWriteQueue")


class SheetsTransientError(RuntimeError):
    """Represents a temporary/retryable Google Sheets transport or quota error."""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        retry_after: Optional[float] = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


class SheetsPermanentError(RuntimeError):
    """Represents a non-retryable Google Sheets error (e.g. 400/404 or invalid payload)."""

    def __init__(self, message: str, *, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


def _parse_retry_after(headers: Any) -> Optional[float]:
    if not headers or not hasattr(headers, "get"):
        return None
    raw = headers.get("Retry-After") or headers.get("retry-after")
    if raw is None:
        return None
    try:
        val = float(str(raw).strip())
        return val if val >= 0.0 else None
    except (ValueError, TypeError):
        return None


def classify_sheets_exception(
    exc: BaseException,
) -> Tuple[bool, Optional[int], Optional[float]]:
    """
    Classifies a Google Sheets / gspread exception into:
        (is_retryable, status_code, retry_after_seconds)
    """
    if isinstance(exc, SheetsPermanentError):
        return False, exc.status_code, None
    if isinstance(exc, SheetsTransientError):
        return True, exc.status_code, exc.retry_after

    status_code: Optional[int] = None
    retry_after: Optional[float] = None
    body_text = ""

    resp = getattr(exc, "response", None)
    if resp is not None:
        raw_status = getattr(resp, "status_code", None) or getattr(resp, "status", None)
        if isinstance(raw_status, int):
            status_code = raw_status
        retry_after = _parse_retry_after(getattr(resp, "headers", None))
        body_text = str(getattr(resp, "text", "") or "")

    if status_code is None:
        raw_code = getattr(exc, "code", None)
        if isinstance(raw_code, int):
            status_code = raw_code

    combined_msg = f"{exc} {body_text}".lower()

    if status_code == 429:
        return True, 429, retry_after

    if status_code == 403 and any(
        tok in combined_msg
        for tok in ("ratelimit", "rate_limit", "rate limit", "quota", "resource_exhausted")
    ):
        return True, 429, retry_after

    if status_code in (408, 500, 502, 503, 504):
        return True, status_code, retry_after

    if status_code in (400, 401, 403, 404, 422):
        return False, status_code, None

    if isinstance(exc, (TimeoutError, asyncio.TimeoutError, ConnectionError, OSError)):
        return True, status_code, retry_after

    if any(
        tok in combined_msg
        for tok in ("429", "resource_exhausted", "quota exceeded", "rate limit", "too many requests")
    ):
        return True, 429, retry_after

    if any(
        tok in combined_msg
        for tok in ("invalid_argument", "invalid argument", "worksheet not found", "404")
    ):
        return False, status_code or 400, None

    return True, status_code, retry_after


class SheetsRequestPacer:
    """
    Thread-safe and asyncio-compatible HTTP-request-level rate pacer.
    Budgets actual Google Sheets API calls (e.g. open_by_key, get_all_values,
    batch_update) rather than individual cell subranges inside a batch request.
    """

    def __init__(self, min_interval_seconds: float = 0.0):
        self.min_interval_seconds = max(0.0, float(min_interval_seconds))
        self._guard = threading.Lock()
        self._next_allowed_at = 0.0
        self.cooldown_until = 0.0
        self.last_request_time = 0.0
        self.total_requests = 0
        self.rate_limit_hits = 0

    def set_min_interval(self, min_interval_seconds: float) -> None:
        with self._guard:
            self.min_interval_seconds = max(0.0, float(min_interval_seconds))

    def reserve_delay(self) -> float:
        """Atomically reserves the next request slot and returns required sleep seconds."""
        with self._guard:
            now = time.monotonic()
            earliest = max(self._next_allowed_at, self.cooldown_until)
            scheduled_at = max(now, earliest)
            self._next_allowed_at = scheduled_at + self.min_interval_seconds
            self.last_request_time = scheduled_at
            self.total_requests += 1
            return max(0.0, scheduled_at - now)

    async def acquire_async(self) -> float:
        delay = self.reserve_delay()
        if delay > 0.0:
            await asyncio.sleep(delay)
        return delay

    def acquire_sync(self) -> float:
        delay = self.reserve_delay()
        if delay > 0.0:
            time.sleep(delay)
        return delay

    def notify_rate_limited(
        self,
        retry_after: Optional[float] = None,
        *,
        default_cooldown: float = 2.0,
        max_cooldown: float = 60.0,
    ) -> float:
        """Imposes a shared cooldown across all writers sharing this pacer upon HTTP 429."""
        with self._guard:
            self.rate_limit_hits += 1
            raw_cd = float(retry_after) if retry_after is not None else default_cooldown
            cooldown = min(max_cooldown, max(self.min_interval_seconds, raw_cd))
            until = time.monotonic() + cooldown
            if until > self.cooldown_until:
                self.cooldown_until = until
            if until > self._next_allowed_at:
                self._next_allowed_at = until
            return cooldown

    def reset_stats(self) -> None:
        with self._guard:
            self._next_allowed_at = 0.0
            self.cooldown_until = 0.0
            self.last_request_time = 0.0
            self.total_requests = 0
            self.rate_limit_hits = 0


_EXECUTION_CONTEXT: contextvars.ContextVar[Optional[Dict[str, Any]]] = contextvars.ContextVar(
    "sheets_pacer_execution_context",
    default=None,
)

# Shared module-level pacer (0.0s default when queue inactive; configured when global queue runs)
global_sheets_pacer = SheetsRequestPacer(min_interval_seconds=0.0)


@contextmanager
def pacer_execution_context(
    pacer: Optional[SheetsRequestPacer],
    *,
    preacquired_slots: int = 0,
    lease_check: Optional[Callable[[], bool]] = None,
):
    state = {
        "pacer": pacer,
        "preacquired": max(0, int(preacquired_slots)),
        "last_error": None,
        "lease_check": lease_check,
    }
    token = _EXECUTION_CONTEXT.set(state)
    try:
        yield state
    finally:
        _EXECUTION_CONTEXT.reset(token)


@contextmanager
def lease_fencing_context(check_fn: Optional[Callable[[], bool]]):
    """
    Context manager to bind a lease verification callback to all sheets API calls
    executed under this context.
    """
    ctx = _EXECUTION_CONTEXT.get()
    if ctx is not None:
        old_check = ctx.get("lease_check")
        ctx["lease_check"] = check_fn
        try:
            yield ctx
        finally:
            ctx["lease_check"] = old_check
    else:
        state = {
            "pacer": None,
            "preacquired": 0,
            "last_error": None,
            "lease_check": check_fn,
        }
        token = _EXECUTION_CONTEXT.set(state)
        try:
            yield state
        finally:
            _EXECUTION_CONTEXT.reset(token)


def record_coalesced_error(exc: BaseException) -> None:
    ctx = _EXECUTION_CONTEXT.get()
    if ctx is not None:
        ctx["last_error"] = exc


def consume_last_coalesced_error() -> Optional[BaseException]:
    ctx = _EXECUTION_CONTEXT.get()
    if ctx is None:
        return None
    err = ctx.get("last_error")
    ctx["last_error"] = None
    return err


def pace_sheets_api_call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """
    Executes a single underlying Google Sheets / gspread HTTP call under the
    active request-level rate pacer, classifying transient 429 quota responses.
    Supports lease fencing via `_lease_check` kwarg or `lease_fencing_context`.
    """
    lease_check = kwargs.pop("_lease_check", None)
    ctx = _EXECUTION_CONTEXT.get()
    if lease_check is None and ctx is not None:
        lease_check = ctx.get("lease_check")

    if lease_check is not None and not lease_check():
        raise SheetsPermanentError("Worker lease lost or expired before Google Sheets API call.")

    pacer: Optional[SheetsRequestPacer] = None
    if ctx is not None:
        pacer = ctx.get("pacer")
        if ctx.get("preacquired", 0) > 0:
            ctx["preacquired"] -= 1
            pacer_to_wait = None
        else:
            pacer_to_wait = pacer
    else:
        singleton_q = globals().get("sheet_write_queue")
        if singleton_q is not None and not singleton_q.is_running():
            global_sheets_pacer.set_min_interval(0.0)
        pacer = global_sheets_pacer if global_sheets_pacer.min_interval_seconds > 0.0 else None
        pacer_to_wait = pacer

    def _clone_arg(arg: Any) -> Any:
        if isinstance(arg, list) and arg and all(isinstance(item, dict) for item in arg):
            return [dict(item) for item in arg]
        return arg

    max_attempts = 4
    for attempt in range(max_attempts):
        if pacer_to_wait is not None:
            pacer_to_wait.acquire_sync()

        if lease_check is not None and not lease_check():
            raise SheetsPermanentError("Worker lease lost or expired before Google Sheets API attempt.")

        try:
            call_args = tuple(_clone_arg(a) for a in args)
            return fn(*call_args, **kwargs)
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            retryable, status_code, retry_after = classify_sheets_exception(exc)
            if status_code == 429 and pacer is not None:
                pacer.notify_rate_limited(retry_after)
            if ctx is not None:
                ctx["last_error"] = exc
                if ctx.get("pacer") is not None and ctx.get("lease_check") is None:
                    # Let SheetWriteQueue handle queue-level retries
                    raise
            if retryable and status_code in (429, 500, 502, 503) and attempt < max_attempts - 1:
                if retry_after is not None and retry_after > 0.0:
                    wait_sec = min(30.0, float(retry_after))
                else:
                    wait_sec = min(30.0, 3.0 * (2 ** attempt))
                logger.warning(
                    f"pace_sheets_api_call encountered {status_code} ({exc}). "
                    f"Backing off {wait_sec:.1f}s (attempt {attempt+1}/{max_attempts})..."
                )
                slept = 0.0
                while slept < wait_sec:
                    slice_sec = min(1.0, wait_sec - slept)
                    time.sleep(slice_sec)
                    slept += slice_sec
                    if lease_check is not None and not lease_check():
                        raise SheetsPermanentError("Worker lease lost or expired during Google Sheets API retry backoff.")
                continue
            raise


class SheetWriteQueue:
    def __init__(
        self,
        min_interval_seconds: float = 1.2,
        max_retries: int = 5,
        *,
        base_backoff_seconds: float = 1.0,
        max_backoff_seconds: float = 60.0,
        request_pacer: Optional[SheetsRequestPacer] = None,
    ):
        self._min_interval = max(0.0, float(min_interval_seconds))
        self._max_retries = max(0, int(max_retries))
        self._base_backoff = max(0.0, float(base_backoff_seconds))
        self._max_backoff = max(0.01, float(max_backoff_seconds))
        self.request_pacer = request_pacer or SheetsRequestPacer(self._min_interval)

        self._queue: Optional[asyncio.Queue] = None
        self._queued_keys: Set[str] = set()
        self._pending_coalesce: Dict[str, Dict[str, Any]] = {}
        self._scheduled_retries: Dict[str, Dict[str, Any]] = {}
        self._inflight_entries: Dict[str, Dict[str, Any]] = {}
        self._inflight_futures: Dict[str, asyncio.Future] = {}
        self._failed_entries: Dict[str, Dict[str, Any]] = {}
        self._drain_failed_keys: Set[str] = set()

        # Monotonic per-identity / per-field revision tracking (B05-F01)
        self._seq_counter: int = 0
        self._latest_member_version: Dict[str, int] = {}
        self._latest_field_versions: Dict[str, Dict[str, int]] = {}
        self._committed_field_versions: Dict[str, Dict[str, int]] = {}
        self._latest_ign_display: Dict[str, str] = {}

        self._worker_task: Optional[asyncio.Task] = None
        self._running = False
        self._draining = False
        self._lock: Optional[asyncio.Lock] = None
        self._idle_event: Optional[asyncio.Event] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._retry_tasks: Set[asyncio.Task] = set()
        self._state_guard = threading.RLock()

        # Queue statistics
        self.total_enqueued = 0
        self.total_processed = 0
        self.total_coalesced = 0
        self.total_retried = 0
        self.total_failed = 0
        self.total_superseded = 0
        self.last_write_time = 0.0

    # ------------------------------------------------------------------
    # Internal Version Filtering & Recovery Helpers
    # ------------------------------------------------------------------

    def _filter_active_fields_unlocked(
        self,
        ign_key: str,
        data: Dict[str, Any],
        field_versions: Dict[str, int],
    ) -> Tuple[Dict[str, Any], Dict[str, int]]:
        """
        Retains only fields whose sequence version has NOT been superseded by a
        newer enqueued update and has NOT already been committed to Sheets (B05-F01).
        """
        latest_map = self._latest_field_versions.get(ign_key, {})
        committed_map = self._committed_field_versions.get(ign_key, {})
        out_data: Dict[str, Any] = {}
        out_vers: Dict[str, int] = {}
        for k, v in data.items():
            ver = field_versions.get(k, 0)
            if ver < latest_map.get(k, 0):
                continue
            if ver <= committed_map.get(k, 0):
                continue
            out_data[k] = v
            out_vers[k] = ver

        # Strip orphan helper flag if 'class' itself was superseded or committed
        if "update_class" in out_data and "class" not in out_data:
            out_data.pop("update_class", None)
            out_vers.pop("update_class", None)

        return out_data, out_vers

    def _merge_recovered_entry_unlocked(self, ign_key: str, entry: Dict[str, Any]) -> bool:
        """
        Merges non-superseded, uncommitted fields from a retry or interrupted
        entry back into `_pending_coalesce` without overwriting newer pending fields.
        Returns True if active fields remain in `_pending_coalesce[ign_key]`.
        """
        active_data, active_vers = self._filter_active_fields_unlocked(
            ign_key,
            entry.get("data", {}),
            entry.get("field_versions", {}),
        )
        if not active_data:
            return ign_key in self._pending_coalesce

        if ign_key in self._pending_coalesce:
            cur = self._pending_coalesce[ign_key]
            cur_vers = cur.setdefault("field_versions", {})
            for k, v in active_data.items():
                ver = active_vers[k]
                if ver >= cur_vers.get(k, 0):
                    cur["data"][k] = v
                    cur_vers[k] = ver
            cur["types"].update(entry.get("types", set()))
            cur["attempts"] = max(int(cur.get("attempts", 0)), int(entry.get("attempts", 0)))
            cur["version"] = max(int(cur.get("version", 0)), max(active_vers.values()))
            cur["ign_display"] = self._latest_ign_display.get(ign_key, cur["ign_display"])
        else:
            self._pending_coalesce[ign_key] = {
                "ign_key": ign_key,
                "ign_display": self._latest_ign_display.get(ign_key, entry.get("ign_display", ign_key)),
                "types": set(entry.get("types", set())),
                "data": dict(active_data),
                "field_versions": dict(active_vers),
                "version": max(active_vers.values()),
                "attempts": int(entry.get("attempts", 0)),
                "enqueued_at": entry.get("enqueued_at", time.monotonic()),
            }
        return True

    def _enqueue_key_unlocked(self, ign_key: str) -> None:
        if self._queue is not None and ign_key not in self._queued_keys:
            self._queued_keys.add(ign_key)
            self._queue.put_nowait(ign_key)
        self._refresh_idle_event_unlocked()

    def _refresh_idle_event_unlocked(self) -> None:
        if self._idle_event is None:
            return
        is_idle = (
            not self._pending_coalesce
            and not self._queued_keys
            and not self._scheduled_retries
            and not self._inflight_entries
            and all(fut.done() for fut in self._inflight_futures.values())
        )
        if is_idle:
            self._idle_event.set()
        else:
            self._idle_event.clear()

    def _promote_scheduled_retries_unlocked(self, *, enqueue_into_worker: bool) -> int:
        promoted = 0
        for r_key, r_entry in list(self._scheduled_retries.items()):
            self._scheduled_retries.pop(r_key, None)
            if self._merge_recovered_entry_unlocked(r_key, r_entry):
                promoted += 1
                if enqueue_into_worker:
                    self._enqueue_key_unlocked(r_key)
        self._refresh_idle_event_unlocked()
        return promoted

    def _record_permanent_failure_unlocked(
        self,
        ign_key: str,
        entry: Dict[str, Any],
        error: Optional[BaseException],
        *,
        is_retryable: bool = False,
        status_code: Optional[int] = None,
    ) -> None:
        active_data, active_vers = self._filter_active_fields_unlocked(
            ign_key,
            entry.get("data", {}),
            entry.get("field_versions", {}),
        )
        if not active_data:
            self.total_superseded += 1
            return

        self.total_failed += 1
        self._failed_entries[ign_key] = {
            "ign_key": ign_key,
            "ign_display": self._latest_ign_display.get(ign_key, entry.get("ign_display", ign_key)),
            "types": sorted(entry.get("types", set())),
            "data": dict(active_data),
            "field_versions": dict(active_vers),
            "attempts": int(entry.get("attempts", 0)),
            "retryable": bool(is_retryable),
            "status_code": status_code,
            "error": str(error) if error is not None else "Write returned False",
            "failed_at": time.time(),
            "durable": False,
        }
        if self._draining:
            self._drain_failed_keys.add(ign_key)

    def _prune_superseded_failures_unlocked(self, ign_key: str, updated_fields: Set[str], new_seq: int) -> None:
        failed = self._failed_entries.get(ign_key)
        if not failed:
            return
        f_vers = failed.get("field_versions", {})
        f_data = failed.get("data", {})
        for k in list(f_data.keys()):
            if k in updated_fields and f_vers.get(k, 0) < new_seq:
                f_data.pop(k, None)
                f_vers.pop(k, None)
        if "update_class" in f_data and "class" not in f_data:
            f_data.pop("update_class", None)
            f_vers.pop("update_class", None)
        if not f_data:
            self._failed_entries.pop(ign_key, None)

    def _compute_backoff(self, attempts: int, retry_after: Optional[float] = None) -> float:
        jitter_hi = min(1.5, self._base_backoff) if self._base_backoff > 0.0 else 0.0
        jitter = random.uniform(0.0, jitter_hi) if jitter_hi > 0.0 else 0.0
        exp_delay = (self._base_backoff * (2 ** attempts)) + jitter
        if retry_after is not None and retry_after > exp_delay:
            exp_delay = float(retry_after)
        return min(self._max_backoff, max(0.0, exp_delay))

    # ------------------------------------------------------------------
    # Lifecycle: start, stop, drain_and_stop
    # ------------------------------------------------------------------

    def start(self, loop: Optional[asyncio.AbstractEventLoop] = None) -> None:
        """
        Starts (or restarts) the background write-behind worker task.
        Recovers and re-enqueues any uncommitted pending or backoff-interrupted
        entries retained from a previous stop() cycle (B05-F02).
        """
        if self._running and self._worker_task and not self._worker_task.done():
            logger.info("🛡️ SheetsWriteQueue worker is already running.")
            return

        if loop is not None:
            target_loop = loop
        else:
            try:
                target_loop = asyncio.get_running_loop()
            except RuntimeError:
                target_loop = asyncio.get_event_loop()

        with self._state_guard:
            self._loop = target_loop
            self._queue = asyncio.Queue()
            self._lock = asyncio.Lock()
            self._idle_event = asyncio.Event()
            self._queued_keys.clear()
            self._drain_failed_keys.clear()
            self.request_pacer.set_min_interval(self._min_interval)

            # Promote any leftover scheduled retries into _pending_coalesce
            self._promote_scheduled_retries_unlocked(enqueue_into_worker=False)

            # Reconstruct queue consistently from all retained pending entries (B05-F02)
            for ign_key in list(self._pending_coalesce.keys()):
                entry = self._pending_coalesce[ign_key]
                active_data, active_vers = self._filter_active_fields_unlocked(
                    ign_key,
                    entry.get("data", {}),
                    entry.get("field_versions", {}),
                )
                if not active_data:
                    self._pending_coalesce.pop(ign_key, None)
                    self.total_superseded += 1
                    continue
                entry["data"] = active_data
                entry["field_versions"] = active_vers
                self._enqueue_key_unlocked(ign_key)

            self._running = True
            self._draining = False
            self._refresh_idle_event_unlocked()
            self._worker_task = self._loop.create_task(
                self._worker_loop(),
                name="SheetsWriteQueue-Worker",
            )

        logger.info(
            f"🛡️ SheetsWriteQueue worker started (rate-limit: {self._min_interval}s delay, "
            f"max_retries: {self._max_retries}, recovered_pending: {len(self._queued_keys)})."
        )

    def stop(self) -> None:
        """
        Cancels the worker and scheduled retries without discarding
        uncommitted pending or backoff-scheduled entries in memory (B05-F02).
        Note: Cancelling the asyncio worker cannot terminate an already-running
        OS thread inside run_in_executor; in-flight futures remain tracked.
        """
        with self._state_guard:
            self._running = False
            self._draining = False
            for t in list(self._retry_tasks):
                if not t.done():
                    t.cancel()
            self._retry_tasks.clear()
            self._promote_scheduled_retries_unlocked(enqueue_into_worker=False)

            if self._worker_task and not self._worker_task.done():
                self._worker_task.cancel()
                logger.info("🛡️ SheetsWriteQueue worker stopped (in-memory pending state retained).")

            if self is globals().get("sheet_write_queue"):
                global_sheets_pacer.set_min_interval(0.0)
            self._refresh_idle_event_unlocked()

    async def drain_and_stop(self, timeout: Optional[float] = 10.0) -> Dict[str, Any]:
        """
        Gracefully drains accepted pending and retry-scheduled updates within a
        bounded timeout, then stops the worker without deadlocks or hangs (B05-F02).

        Returns an explicit delivery report. Always sets `durable=False` because
        accepted items exist only in process memory unless flushed before exit.
        """
        processed_before = self.total_processed
        timed_out = False

        if not self._running or self._worker_task is None or self._worker_task.done():
            with self._state_guard:
                self._running = False
                self._draining = False
                self._promote_scheduled_retries_unlocked(enqueue_into_worker=False)
                pending_keys = sorted(self._pending_coalesce.keys())
                inflight_keys = sorted(
                    k for k, fut in self._inflight_futures.items() if not fut.done()
                )
                failed_keys = sorted(self._failed_entries.keys())
            return {
                "drained": (not pending_keys and not inflight_keys),
                "timed_out": False,
                "processed_during_drain": 0,
                "pending_remaining": pending_keys,
                "inflight_uncertain": inflight_keys,
                "failed_keys": failed_keys,
                "durable": False,
            }

        assert self._lock is not None
        assert self._idle_event is not None

        deadline = (
            time.monotonic() + max(0.0, float(timeout))
            if timeout is not None
            else None
        )

        # Enter draining mode: reject new enqueues, cancel backoff timers, and flush immediately
        async with self._lock:
            with self._state_guard:
                self._draining = True
                self._drain_failed_keys.clear()
                retry_tasks_to_cancel = list(self._retry_tasks)
                self._retry_tasks.clear()
                for t in retry_tasks_to_cancel:
                    if not t.done():
                        t.cancel()
                self._promote_scheduled_retries_unlocked(enqueue_into_worker=True)
                self._refresh_idle_event_unlocked()

        if retry_tasks_to_cancel:
            await asyncio.gather(*retry_tasks_to_cancel, return_exceptions=True)

        try:
            if deadline is None:
                await self._idle_event.wait()
            else:
                remaining = max(0.0, deadline - time.monotonic())
                await asyncio.wait_for(self._idle_event.wait(), timeout=remaining)
        except asyncio.TimeoutError:
            timed_out = True
        finally:
            self._running = False
            self._draining = False
            for t in list(self._retry_tasks):
                if not t.done():
                    t.cancel()
            self._retry_tasks.clear()

            if self._worker_task and not self._worker_task.done():
                self._worker_task.cancel()
                await asyncio.gather(self._worker_task, return_exceptions=True)

            # Wait any remaining non-zero budget for shielded in-flight futures if not yet timed out
            active_futs = [fut for fut in self._inflight_futures.values() if not fut.done()]
            if active_futs and not timed_out:
                rem = None if deadline is None else max(0.0, deadline - time.monotonic())
                try:
                    await asyncio.wait_for(
                        asyncio.gather(*[asyncio.shield(f) for f in active_futs], return_exceptions=True),
                        timeout=rem,
                    )
                except asyncio.TimeoutError:
                    timed_out = True

            with self._state_guard:
                self._promote_scheduled_retries_unlocked(enqueue_into_worker=False)
                if self is globals().get("sheet_write_queue"):
                    global_sheets_pacer.set_min_interval(0.0)
                self._refresh_idle_event_unlocked()

        with self._state_guard:
            pending_remaining = sorted(self._pending_coalesce.keys())
            inflight_uncertain = sorted(
                k for k, fut in self._inflight_futures.items() if not fut.done()
            )
            failed_keys = sorted(set(self._failed_entries.keys()) | self._drain_failed_keys)
            drained = (
                not timed_out
                and not pending_remaining
                and not inflight_uncertain
                and not self._drain_failed_keys
            )

        if not drained:
            logger.warning(
                f"⚠️ SheetsWriteQueue drain incomplete (timed_out={timed_out}, "
                f"pending={pending_remaining}, inflight_uncertain={inflight_uncertain}, "
                f"failed={failed_keys}, durable=False)."
            )
        else:
            logger.info("🛡️ SheetsWriteQueue drained cleanly and stopped.")

        return {
            "drained": drained,
            "timed_out": timed_out,
            "processed_during_drain": self.total_processed - processed_before,
            "pending_remaining": pending_remaining,
            "inflight_uncertain": inflight_uncertain,
            "failed_keys": failed_keys,
            "durable": False,
        }

    async def stop_async(self, *, drain: bool = True, timeout: Optional[float] = 10.0) -> Dict[str, Any]:
        if drain:
            return await self.drain_and_stop(timeout=timeout)
        self.stop()
        return await self.drain_and_stop(timeout=0.0)

    # ------------------------------------------------------------------
    # Retry Scheduling & Enqueueing
    # ------------------------------------------------------------------

    async def _schedule_retry(
        self,
        ign_key: str,
        entry: Dict[str, Any],
        backoff: float,
    ) -> None:
        """Asynchronously waits for backoff and re-enqueues only non-superseded fields (B05-F01)."""
        try:
            await asyncio.sleep(backoff)
            if not self._running or self._lock is None or self._queue is None:
                with self._state_guard:
                    stored = self._scheduled_retries.pop(ign_key, entry)
                    self._merge_recovered_entry_unlocked(ign_key, stored)
                    self._refresh_idle_event_unlocked()
                return

            async with self._lock:
                with self._state_guard:
                    stored = self._scheduled_retries.pop(ign_key, entry)
                    active_data, active_vers = self._filter_active_fields_unlocked(
                        ign_key,
                        stored.get("data", {}),
                        stored.get("field_versions", {}),
                    )
                    if not active_data:
                        self.total_superseded += 1
                        self._refresh_idle_event_unlocked()
                        return

                    stored["data"] = active_data
                    stored["field_versions"] = active_vers
                    self._merge_recovered_entry_unlocked(ign_key, stored)
                    self._enqueue_key_unlocked(ign_key)
        except asyncio.CancelledError:
            with self._state_guard:
                stored = self._scheduled_retries.pop(ign_key, None)
                if stored is not None:
                    self._merge_recovered_entry_unlocked(ign_key, stored)
                self._refresh_idle_event_unlocked()
            raise
        except Exception as e:
            logger.error(f"Error during delayed retry for '{ign_key}': {e}")

    def is_running(self) -> bool:
        return (
            self._running
            and self._loop is not None
            and not self._loop.is_closed()
            and self._worker_task is not None
            and not self._worker_task.done()
        )

    async def enqueue(self, ign: str, update_type: str, data: Dict[str, Any]) -> bool:
        """
        Enqueues an update for a member with a monotonic revision stamp (B05-F01).
        Coalesces into any existing pending update for the same member without
        duplicating queue tokens. Rejects new work explicitly while draining.
        """
        if not ign or not str(ign).strip() or not isinstance(data, dict) or not data:
            return False

        if self._draining:
            logger.warning(f"Rejected enqueue for '{ign}' ({update_type}): queue is draining for shutdown.")
            return False

        ign_clean = str(ign).strip()
        ign_key = ign_clean.lower()
        payload = dict(data)
        if update_type == "class" and "class" in payload and "update_class" not in payload:
            payload["update_class"] = True

        # Fallback to direct paced execution when background worker is not active
        if not self.is_running() or self._queue is None or self._lock is None:
            logger.debug(
                f"SheetsWriteQueue not active; falling back to direct write for '{ign_clean}' ({update_type})."
            )
            from services import sheets as sheets_service

            with self._state_guard:
                self._seq_counter += 1
                seq = self._seq_counter
                latest_vers = self._latest_field_versions.setdefault(ign_key, {})
                for k in payload:
                    latest_vers[k] = seq
                self._latest_member_version[ign_key] = seq
                self._latest_ign_display[ign_key] = ign_clean
                self._prune_superseded_failures_unlocked(ign_key, set(payload.keys()), seq)

                retained = self._pending_coalesce.pop(ign_key, None)
                merged_data = dict(payload)
                merged_vers = {k: seq for k in payload}
                if retained:
                    r_data, r_vers = self._filter_active_fields_unlocked(
                        ign_key,
                        retained.get("data", {}),
                        retained.get("field_versions", {}),
                    )
                    for k, v in r_data.items():
                        if k not in merged_data:
                            merged_data[k] = v
                            merged_vers[k] = r_vers[k]

            await self.request_pacer.acquire_async()
            ctx = contextvars.copy_context()

            def _direct_call() -> bool:
                with pacer_execution_context(self.request_pacer, preacquired_slots=1):
                    return sheets_service.execute_coalesced_member_update(ign_clean, dict(merged_data))

            loop = asyncio.get_running_loop()
            ok = await loop.run_in_executor(None, functools.partial(ctx.run, _direct_call))
            self.last_write_time = time.time()
            with self._state_guard:
                if ok:
                    committed = self._committed_field_versions.setdefault(ign_key, {})
                    for k, v_seq in merged_vers.items():
                        committed[k] = max(committed.get(k, 0), v_seq)
                elif retained is not None:
                    self._merge_recovered_entry_unlocked(
                        ign_key,
                        {
                            "ign_key": ign_key,
                            "ign_display": ign_clean,
                            "types": set(retained.get("types", set())) | {update_type},
                            "data": merged_data,
                            "field_versions": merged_vers,
                            "attempts": retained.get("attempts", 0),
                            "enqueued_at": retained.get("enqueued_at", time.monotonic()),
                        },
                    )
            return bool(ok)

        async with self._lock:
            with self._state_guard:
                if self._draining:
                    return False

                self._seq_counter += 1
                seq = self._seq_counter
                self.total_enqueued += 1

                latest_vers = self._latest_field_versions.setdefault(ign_key, {})
                for k in payload:
                    latest_vers[k] = seq
                self._latest_member_version[ign_key] = seq
                self._latest_ign_display[ign_key] = ign_clean
                self._prune_superseded_failures_unlocked(ign_key, set(payload.keys()), seq)

                # Prune any superseded fields from a sleeping retry entry immediately
                sched = self._scheduled_retries.get(ign_key)
                if sched is not None:
                    s_data, s_vers = self._filter_active_fields_unlocked(
                        ign_key,
                        sched.get("data", {}),
                        sched.get("field_versions", {}),
                    )
                    sched["data"] = s_data
                    sched["field_versions"] = s_vers

                if ign_key in self._pending_coalesce:
                    self.total_coalesced += 1
                    current_entry = self._pending_coalesce[ign_key]
                    cur_vers = current_entry.setdefault("field_versions", {})
                    for k, v in payload.items():
                        current_entry["data"][k] = v
                        cur_vers[k] = seq
                    current_entry["types"].add(update_type)
                    current_entry["ign_display"] = ign_clean
                    current_entry["version"] = seq
                    logger.debug(
                        f"⚡ Coalesced pending update for '{ign_clean}' (seq={seq}, types={current_entry['types']})"
                    )
                else:
                    self._pending_coalesce[ign_key] = {
                        "ign_key": ign_key,
                        "ign_display": ign_clean,
                        "types": {update_type},
                        "data": dict(payload),
                        "field_versions": {k: seq for k in payload},
                        "version": seq,
                        "attempts": 0,
                        "enqueued_at": time.monotonic(),
                    }

                self._enqueue_key_unlocked(ign_key)

        return True

    # ------------------------------------------------------------------
    # Worker Loop
    # ------------------------------------------------------------------

    def _finalize_detached_future(
        self,
        ign_key: str,
        active_entry: Dict[str, Any],
        fut: asyncio.Future,
    ) -> None:
        """
        Completion callback for an executor future that continued running in a
        background OS thread after the asyncio worker was cancelled.
        """
        with self._state_guard:
            if self._inflight_futures.get(ign_key) is fut:
                self._inflight_futures.pop(ign_key, None)
            self._inflight_entries.pop(ign_key, None)

            ok = False
            try:
                if not fut.cancelled() and fut.exception() is None:
                    ok = bool(fut.result())
            except Exception:
                ok = False

            if ok:
                committed = self._committed_field_versions.setdefault(ign_key, {})
                for k, v_seq in active_entry["field_versions"].items():
                    committed[k] = max(committed.get(k, 0), v_seq)
                self.total_processed += 1
                self.last_write_time = time.time()
            else:
                if self._merge_recovered_entry_unlocked(ign_key, active_entry) and self._running:
                    self._enqueue_key_unlocked(ign_key)

            self._refresh_idle_event_unlocked()

    async def _worker_loop(self) -> None:
        """Main consumer loop that drains queue, respects request pacing, and guards versions."""
        from services import sheets as sheets_service

        if self is globals().get("sheet_write_queue"):
            global_sheets_pacer.set_min_interval(self._min_interval)

        while self._running:
            ign_key: Optional[str] = None
            active_entry: Optional[Dict[str, Any]] = None
            exec_future: Optional[asyncio.Future] = None
            task_marked_done = False

            try:
                assert self._queue is not None
                assert self._lock is not None
                try:
                    ign_key = await asyncio.wait_for(self._queue.get(), timeout=0.25)
                except asyncio.TimeoutError:
                    continue

                # If a previous detached thread for the SAME member is still running, serialize behind it
                prior_fut = self._inflight_futures.get(ign_key)
                if prior_fut is not None and not prior_fut.done():
                    await asyncio.gather(asyncio.shield(prior_fut), return_exceptions=True)

                async with self._lock:
                    with self._state_guard:
                        self._queued_keys.discard(ign_key)
                        raw_entry = self._pending_coalesce.pop(ign_key, None)
                        if not raw_entry:
                            self._queue.task_done()
                            task_marked_done = True
                            self._refresh_idle_event_unlocked()
                            continue

                        active_data, active_vers = self._filter_active_fields_unlocked(
                            ign_key,
                            raw_entry.get("data", {}),
                            raw_entry.get("field_versions", {}),
                        )
                        if not active_data:
                            self.total_superseded += 1
                            self._queue.task_done()
                            task_marked_done = True
                            self._refresh_idle_event_unlocked()
                            continue

                        active_entry = {
                            "ign_key": ign_key,
                            "ign_display": self._latest_ign_display.get(ign_key, raw_entry["ign_display"]),
                            "types": set(raw_entry.get("types", set())),
                            "data": active_data,
                            "field_versions": active_vers,
                            "version": max(active_vers.values()),
                            "attempts": int(raw_entry.get("attempts", 0)),
                            "enqueued_at": raw_entry.get("enqueued_at", time.monotonic()),
                        }
                        self._inflight_entries[ign_key] = active_entry
                        self._refresh_idle_event_unlocked()

                # Pre-acquire first HTTP request slot asynchronously (non-blocking to event loop)
                await self.request_pacer.acquire_async()

                ign_display = active_entry["ign_display"]
                data_snapshot = dict(active_entry["data"])
                loop = asyncio.get_running_loop()
                captured_error: Dict[str, Optional[BaseException]] = {"err": None}

                def _run_write() -> bool:
                    with pacer_execution_context(self.request_pacer, preacquired_slots=1) as p_ctx:
                        res = sheets_service.execute_coalesced_member_update(ign_display, data_snapshot)
                        captured_error["err"] = p_ctx.get("last_error")
                        return res

                ctx = contextvars.copy_context()
                exec_future = loop.run_in_executor(None, functools.partial(ctx.run, _run_write))
                with self._state_guard:
                    self._inflight_futures[ign_key] = exec_future

                success = False
                retry_error: Optional[BaseException] = None
                try:
                    success = bool(await asyncio.shield(exec_future))
                    self.last_write_time = time.time()
                    if not success and captured_error["err"] is not None:
                        retry_error = captured_error["err"]
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.last_write_time = time.time()
                    retry_error = exc

                async with self._lock:
                    with self._state_guard:
                        if self._inflight_futures.get(ign_key) is exec_future:
                            self._inflight_futures.pop(ign_key, None)
                        self._inflight_entries.pop(ign_key, None)

                        if success:
                            committed = self._committed_field_versions.setdefault(ign_key, {})
                            for k, v_seq in active_entry["field_versions"].items():
                                committed[k] = max(committed.get(k, 0), v_seq)
                            self.total_processed += 1
                            logger.info(
                                f"✅ [SheetsWriteQueue] Synchronized '{ign_display}' "
                                f"(seq={active_entry['version']}, types={sorted(active_entry['types'])}) to Google Sheet DB."
                            )
                        else:
                            # Filter out any fields already superseded while this write was in-flight (B05-F01)
                            rem_data, rem_vers = self._filter_active_fields_unlocked(
                                ign_key,
                                active_entry["data"],
                                active_entry["field_versions"],
                            )
                            if not rem_data:
                                self.total_superseded += 1
                            else:
                                active_entry["data"] = rem_data
                                active_entry["field_versions"] = rem_vers
                                is_retryable = True
                                status_code: Optional[int] = None
                                retry_after: Optional[float] = None
                                if retry_error is not None:
                                    is_retryable, status_code, retry_after = classify_sheets_exception(retry_error)
                                    if status_code == 429:
                                        self.request_pacer.notify_rate_limited(retry_after)

                                attempts = active_entry["attempts"] + 1
                                active_entry["attempts"] = attempts

                                if not is_retryable or attempts > self._max_retries:
                                    self._record_permanent_failure_unlocked(
                                        ign_key,
                                        active_entry,
                                        retry_error,
                                        is_retryable=is_retryable,
                                        status_code=status_code,
                                    )
                                    logger.error(
                                        f"❌ [SheetsWriteQueue] Permanent failure for '{ign_display}' "
                                        f"(attempt={attempts}/{self._max_retries}, retryable={is_retryable}, "
                                        f"fields={sorted(rem_data.keys())}, error={retry_error})."
                                    )
                                elif not self._running:
                                    # Worker already stopping: retain uncommitted entry for restart recovery
                                    self._drain_failed_keys.add(ign_key)
                                    self._merge_recovered_entry_unlocked(ign_key, active_entry)
                                else:
                                    self.total_retried += 1
                                    backoff = self._compute_backoff(attempts, retry_after=retry_after)
                                    self._scheduled_retries[ign_key] = active_entry
                                    logger.warning(
                                        f"⚠️ [SheetsWriteQueue] Sync failed for '{ign_display}' "
                                        f"(attempt {attempts}/{self._max_retries}, error: {retry_error}). "
                                        f"Scheduling versioned retry in {backoff:.2f}s..."
                                    )
                                    if self._loop:
                                        retry_task = self._loop.create_task(
                                            self._schedule_retry(ign_key, active_entry, backoff),
                                            name=f"SheetsRetry-{ign_key}",
                                        )
                                        self._retry_tasks.add(retry_task)
                                        retry_task.add_done_callback(self._retry_tasks.discard)

                        self._queue.task_done()
                        task_marked_done = True
                        self._refresh_idle_event_unlocked()

            except asyncio.CancelledError:
                with self._state_guard:
                    if ign_key is not None and active_entry is not None:
                        if exec_future is None:
                            # Cancelled before thread execution started: restore uncommitted entry immediately
                            self._inflight_entries.pop(ign_key, None)
                            self._merge_recovered_entry_unlocked(ign_key, active_entry)
                        elif exec_future.done():
                            self._finalize_detached_future(ign_key, active_entry, exec_future)
                        else:
                            # Thread is still executing in background: attach completion reconciler
                            exec_future.add_done_callback(
                                functools.partial(self._finalize_detached_future, ign_key, active_entry)
                            )
                    if ign_key is not None and not task_marked_done and self._queue is not None:
                        try:
                            self._queue.task_done()
                        except ValueError:
                            pass
                    self._refresh_idle_event_unlocked()
                break
            except Exception as e:
                logger.critical(f"🚨 [SheetsWriteQueue] Unexpected worker exception: {e}", exc_info=True)
                if ign_key is not None and not task_marked_done and self._queue is not None:
                    try:
                        self._queue.task_done()
                    except ValueError:
                        pass
                await asyncio.sleep(min(0.5, max(0.05, self._min_interval)))

    # ------------------------------------------------------------------
    # Inspection & Diagnostics
    # ------------------------------------------------------------------

    def get_pending_snapshot(self) -> Dict[str, Dict[str, Any]]:
        with self._state_guard:
            return {
                k: {
                    "ign_display": v["ign_display"],
                    "types": sorted(v.get("types", set())),
                    "data": dict(v.get("data", {})),
                    "field_versions": dict(v.get("field_versions", {})),
                    "version": v.get("version", 0),
                    "attempts": v.get("attempts", 0),
                }
                for k, v in self._pending_coalesce.items()
            }

    def get_failed_entries(self) -> Dict[str, Dict[str, Any]]:
        with self._state_guard:
            return {k: dict(v) for k, v in self._failed_entries.items()}

    def get_committed_versions(self, ign: str) -> Dict[str, int]:
        ign_key = str(ign or "").strip().lower()
        with self._state_guard:
            return dict(self._committed_field_versions.get(ign_key, {}))

    def get_status(self) -> Dict[str, Any]:
        with self._state_guard:
            return {
                "running": self.is_running(),
                "draining": self._draining,
                "durable": False,
                "seq_counter": self._seq_counter,
                "pending_count": len(self._pending_coalesce),
                "queued_count": len(self._queued_keys),
                "queue_size": self._queue.qsize() if self._queue is not None else 0,
                "scheduled_retry_count": len(self._scheduled_retries),
                "inflight_count": sum(1 for f in self._inflight_futures.values() if not f.done()),
                "failed_count": len(self._failed_entries),
                "total_enqueued": self.total_enqueued,
                "total_processed": self.total_processed,
                "total_coalesced": self.total_coalesced,
                "total_retried": self.total_retried,
                "total_failed": self.total_failed,
                "total_superseded": self.total_superseded,
                "pacer_total_requests": self.request_pacer.total_requests,
                "pacer_rate_limit_hits": self.request_pacer.rate_limit_hits,
            }


# Global singleton instance (shares global_sheets_pacer when started)
sheet_write_queue = SheetWriteQueue(request_pacer=global_sheets_pacer)
global_sheets_pacer.set_min_interval(0.0)
