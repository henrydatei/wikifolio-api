"""Optional, throttled request queue for wikifolio-api.

The Wikifolio README asks every user to pause between API actions, because the
platform blocks clients that hammer it. This module makes that pause a built-in
option instead of something every caller has to hand-roll with time.sleep().

Design
------
* Opt-in. ``Wikifolio(..., request_delay=None)`` keeps the old behaviour: no
  worker thread, no delay, no change.
* One FIFO queue and ONE worker thread per client, so at most one request is in
  flight even when the caller is multi-threaded.
* Each gap is drawn uniformly from ``[min_delay_s, max_delay_s]`` and measured
  from the END of the previous response, so the spacing is real.
* ``submit()`` returns a ``concurrent.futures.Future``; the synchronous wrapper
  in ``wikifolio.py`` simply blocks on it, so the public API is unchanged.
* Only idempotent methods (GET/HEAD) are ever retried; a retried order placement
  could duplicate a fill.
* Standard library only (queue, threading, random, time, concurrent.futures).
"""

from __future__ import annotations

import queue
import random
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any, Callable, Optional

import requests

# HTTP statuses worth another attempt. 429 is the platform telling us directly.
RETRYABLE_STATUS = frozenset({429, 502, 503, 504})

# Only these may be retried automatically. A POST that places an order must
# never be replayed by the transport layer.
IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@dataclass(frozen=True)
class RequestPolicy:
    """Timing and retry rules for one request queue.

    Args:
        min_delay_s: lower bound of the randomised gap between requests.
        max_delay_s: upper bound. Set equal to ``min_delay_s`` for a fixed gap.
        burst_calls: optional bucket size; at most this many requests per window.
        burst_window_s: window length of the burst bucket, required with it.
        max_retries: extra attempts for idempotent methods (0 = none).
        retry_backoff_s: base of the exponential backoff for connection errors.
        retry_after_cap_s: cap on a ``Retry-After`` header value.
        max_queue_size: 0 means unbounded; a positive value applies back-pressure.
    """

    min_delay_s: float = 2.0
    max_delay_s: float = 5.0
    burst_calls: Optional[int] = None
    burst_window_s: Optional[float] = None
    max_retries: int = 0
    retry_backoff_s: float = 1.0
    retry_after_cap_s: float = 60.0
    max_queue_size: int = 0

    def __post_init__(self) -> None:
        if self.min_delay_s < 0:
            raise ValueError("min_delay_s must be >= 0")
        if self.max_delay_s < self.min_delay_s:
            raise ValueError("max_delay_s must be >= min_delay_s")
        if (self.burst_calls is None) != (self.burst_window_s is None):
            raise ValueError("burst_calls and burst_window_s must be given together")
        if self.burst_calls is not None and self.burst_calls < 1:
            raise ValueError("burst_calls must be >= 1")
        if self.burst_window_s is not None and self.burst_window_s <= 0:
            raise ValueError("burst_window_s must be > 0")
        if self.max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        if self.max_queue_size < 0:
            raise ValueError("max_queue_size must be >= 0")


def build_policy(
    request_delay: Any = None,
    request_burst: Optional[tuple[int, float]] = None,
    request_retries: int = 0,
) -> Optional[RequestPolicy]:
    """Translate the user-facing constructor arguments into a policy.

    Returns ``None`` when nothing was requested, which tells the client to stay
    on the direct, unqueued path (the historical behaviour).
    """
    if request_delay is None and request_burst is None and not request_retries:
        return None
    if request_delay is None:
        min_delay = max_delay = 0.0
    elif isinstance(request_delay, (int, float)):
        min_delay = max_delay = float(request_delay)
    else:
        try:
            min_delay, max_delay = (float(value) for value in request_delay)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "request_delay must be a number or a (min_s, max_s) pair"
            ) from exc
    burst_calls = burst_window = None
    if request_burst is not None:
        burst_calls, burst_window = int(request_burst[0]), float(request_burst[1])
    return RequestPolicy(
        min_delay_s=min_delay,
        max_delay_s=max_delay,
        burst_calls=burst_calls,
        burst_window_s=burst_window,
        max_retries=int(request_retries),
    )


class _Job:
    __slots__ = ("method", "url", "kwargs", "future")

    def __init__(
        self,
        method: str,
        url: str,
        kwargs: dict[str, Any],
        future: Optional[Future],
    ) -> None:
        self.method = method
        self.url = url
        self.kwargs = kwargs
        self.future = future


_STOP = _Job("", "", {}, None)


class RequestQueue:
    """A single-worker FIFO that spaces out HTTP calls.

    Args:
        policy: timing and retry rules.
        transport: callable ``(method, url, **kwargs) -> Response``; defaults to
            ``requests.request`` and is injectable for tests.
        rng: random source for the gap; defaults to a private ``random.Random``.
        clock: monotonic clock; injectable for tests.
        sleep: sleep function; injectable for tests.
    """

    def __init__(
        self,
        policy: RequestPolicy,
        transport: Optional[Callable[..., Any]] = None,
        rng: Optional[random.Random] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._policy = policy
        self._transport = transport or requests.request
        self._rng = rng or random.Random()
        self._clock = clock
        self._sleep = sleep
        self._jobs: queue.Queue[_Job] = queue.Queue(maxsize=policy.max_queue_size)
        self._lock = threading.Lock()
        self._closed = False
        self._last_finished_at: Optional[float] = None
        self._window_started_at: Optional[float] = None
        self._window_count = 0
        self._stats = {
            "queued": 0,
            "executed": 0,
            "retried": 0,
            "failed": 0,
            "total_wait_s": 0.0,
            "last_gap_s": 0.0,
        }
        self._worker = threading.Thread(
            target=self._run,
            name="wikifolio-request-queue",
            daemon=True,
        )
        self._worker.start()

    # -- public surface -------------------------------------------------

    def submit(self, method: str, url: str, **kwargs: Any) -> Future:
        """Enqueue one request and return its future.

        Raises:
            RuntimeError: when the queue is closed, its worker is gone, or the
                bounded queue is full.
        """
        if self._closed or not self._worker.is_alive():
            raise RuntimeError("request queue is closed")
        future: Future = Future()
        try:
            self._jobs.put_nowait(_Job(method.upper(), url, kwargs, future))
        except queue.Full as exc:
            raise RuntimeError("request queue is full") from exc
        self._bump("queued")
        return future

    def close(self, timeout_s: float = 10.0) -> None:
        """Stop the worker and fail every request that never ran.

        Idempotent; safe to call from ``atexit`` or a context manager.
        """
        with self._lock:
            if self._closed:
                return
            self._closed = True
        if self._worker.is_alive():
            try:
                self._jobs.put_nowait(_STOP)
            except queue.Full:
                self._fail_pending("request queue closed while full")
                return
            self._worker.join(timeout_s)
        self._fail_pending("request queue closed")

    @property
    def stats(self) -> dict[str, Any]:
        """Snapshot of the queue counters."""
        with self._lock:
            return dict(self._stats)

    # -- worker ---------------------------------------------------------

    def _run(self) -> None:
        while True:
            job = self._jobs.get()
            if job is _STOP:
                return
            try:
                if job.future is not None and job.future.set_running_or_notify_cancel():
                    self._execute(job)
            except BaseException as exc:  # noqa: BLE001 - a job must never kill the worker
                if job.future is not None and not job.future.done():
                    job.future.set_exception(exc)

    def _execute(self, job: _Job) -> None:
        try:
            response = self._call_with_retries(job)
        except BaseException as exc:
            self._bump("failed")
            job.future.set_exception(exc)
        else:
            self._bump("executed")
            job.future.set_result(response)

    def _call_with_retries(self, job: _Job) -> Any:
        attempts = 0
        retryable_method = job.method in IDEMPOTENT_METHODS
        while True:
            self._wait_for_slot()
            try:
                response = self._transport(job.method, job.url, **job.kwargs)
            except requests.RequestException:
                self._last_finished_at = self._clock()
                if not retryable_method or attempts >= self._policy.max_retries:
                    raise
                attempts += 1
                self._bump("retried")
                self._sleep(self._backoff_seconds(attempts))
                continue
            else:
                # Spacing is measured from the end of the previous response.
                self._last_finished_at = self._clock()
            if (
                retryable_method
                and attempts < self._policy.max_retries
                and getattr(response, "status_code", None) in RETRYABLE_STATUS
            ):
                attempts += 1
                self._bump("retried")
                self._sleep(self._retry_after_seconds(response, attempts))
                continue
            return response

    def _wait_for_slot(self) -> None:
        waited = 0.0
        if self._last_finished_at is not None:
            gap = self._next_gap()
            now = self._clock()
            delay = max(0.0, (self._last_finished_at + gap) - now)
            if delay > 0:
                self._sleep(delay)
                waited += delay
                self._stats["last_gap_s"] = delay
        if self._policy.burst_calls is not None:
            waited += self._wait_for_window()
        if waited:
            with self._lock:
                self._stats["total_wait_s"] += waited

    def _next_gap(self) -> float:
        low, high = self._policy.min_delay_s, self._policy.max_delay_s
        if high <= low:
            return low
        return self._rng.uniform(low, high)

    def _wait_for_window(self) -> float:
        """Enforce at most ``burst_calls`` per ``burst_window_s``."""
        waited = 0.0
        now = self._clock()
        if (
            self._window_started_at is None
            or (now - self._window_started_at) >= self._policy.burst_window_s
        ):
            self._window_started_at = now
            self._window_count = 0
        if self._window_count >= self._policy.burst_calls:
            remaining = self._policy.burst_window_s - (now - self._window_started_at)
            if remaining > 0:
                self._sleep(remaining)
                waited += remaining
            self._window_started_at = self._clock()
            self._window_count = 0
        self._window_count += 1
        return waited

    def _backoff_seconds(self, attempt: int) -> float:
        return self._policy.retry_backoff_s * (2 ** (attempt - 1))

    def _retry_after_seconds(self, response: Any, attempt: int) -> float:
        header = None
        headers = getattr(response, "headers", None)
        if headers:
            header = headers.get("Retry-After") or headers.get("retry-after")
        if header:
            try:
                return min(float(header), self._policy.retry_after_cap_s)
            except (TypeError, ValueError):
                pass
        return self._backoff_seconds(attempt)

    # -- helpers --------------------------------------------------------

    def _bump(self, key: str) -> None:
        with self._lock:
            self._stats[key] = self._stats.get(key, 0) + 1

    def _fail_pending(self, reason: str) -> None:
        while True:
            try:
                job = self._jobs.get_nowait()
            except queue.Empty:
                return
            if job is _STOP or job.future is None:
                continue
            if not job.future.done():
                job.future.set_exception(RuntimeError(reason))
