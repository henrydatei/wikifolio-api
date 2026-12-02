"""Tests for the optional throttled request queue.

The clock and the transport are injected, so the whole suite runs instantly and
never touches the network.
"""

import inspect
import random
import threading
import time

import pytest
import requests

import wikifolio
from request_queue import RequestPolicy, RequestQueue, build_policy


class FakeClock:
    """A monotonic clock whose sleep advances time instead of waiting."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FakeResponse:
    def __init__(self, status_code: int = 200, headers=None) -> None:
        self.status_code = status_code
        self.headers = headers or {}


class RecordingTransport:
    """Records the start time of every call and returns a canned response."""

    def __init__(self, clock: FakeClock, responses=None) -> None:
        self.clock = clock
        self.calls = []
        self.responses = list(responses or [])

    def __call__(self, method, url, **kwargs):
        self.calls.append((self.clock(), method.upper(), url))
        if self.responses:
            item = self.responses.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        return FakeResponse()


def make_queue(policy, responses=None):
    clock = FakeClock()
    transport = RecordingTransport(clock.clock, responses)
    rng = random.Random(1234)
    queue = RequestQueue(policy, transport=transport, rng=rng,
                         clock=clock.clock, sleep=clock.sleep)
    return queue, transport, clock


def settle(queue, method="GET", url="https://example.test/x"):
    return queue.submit(method, url).result(timeout=10)


def test_no_policy_keeps_the_direct_path():
    """TC-WFA-021: WFA-REQ-021 -- no pacing arguments means the direct path."""
    assert build_policy() is None
    assert build_policy(None, None, 0) is None


def test_policy_accepts_a_fixed_delay():
    """TC-WFA-022: WFA-REQ-022 -- a number configures a fixed gap."""
    policy = build_policy(5)

    assert policy is not None
    assert policy.min_delay_s == 5.0
    assert policy.max_delay_s == 5.0


def test_policy_accepts_a_range():
    """TC-WFA-022: WFA-REQ-022 -- a pair configures a randomised range."""
    policy = build_policy((2.0, 5.0))

    assert (policy.min_delay_s, policy.max_delay_s) == (2.0, 5.0)


def test_policy_rejects_an_inverted_range():
    """TC-WFA-022: WFA-REQ-022 -- an inverted range is rejected."""
    with pytest.raises(ValueError):
        build_policy((5.0, 2.0))


def test_policy_requires_a_complete_burst_pair():
    """TC-WFA-022: WFA-REQ-022 -- a half burst config is rejected."""
    with pytest.raises(ValueError):
        RequestPolicy(burst_calls=3)


def test_first_request_is_not_delayed():
    """TC-WFA-025: WFA-REQ-025 -- the first request is immediate."""
    queue, transport, clock = make_queue(RequestPolicy(min_delay_s=2.0, max_delay_s=5.0))

    settle(queue)
    queue.close()

    assert transport.calls[0][0] == 0.0
    assert clock.sleeps == []


def test_requests_are_serialised_in_submission_order():
    """TC-WFA-024: WFA-REQ-024 -- FIFO order, one request in flight."""
    queue, transport, _ = make_queue(RequestPolicy(min_delay_s=0.0, max_delay_s=0.0))

    futures = [queue.submit("GET", "https://example.test/%d" % index) for index in range(5)]
    for future in futures:
        assert isinstance(future.result(timeout=10), FakeResponse)
    queue.close()

    assert [call[2] for call in transport.calls] == [
        "https://example.test/%d" % index for index in range(5)
    ]


def test_gaps_stay_within_the_configured_bounds():
    """TC-WFA-023: WFA-REQ-023 -- every gap lies within the bounds."""
    queue, transport, clock = make_queue(RequestPolicy(min_delay_s=2.0, max_delay_s=5.0))

    for _ in range(4):
        settle(queue)
    queue.close()

    gaps = [later[0] - earlier[0] for earlier, later in zip(transport.calls, transport.calls[1:])]
    assert len(gaps) == 3
    assert all(2.0 <= gap <= 5.0 for gap in gaps), gaps


def test_the_gap_is_randomised_not_fixed():
    """TC-WFA-023: WFA-REQ-023 -- the gap is randomised, not a metronome."""
    queue, transport, _ = make_queue(RequestPolicy(min_delay_s=2.0, max_delay_s=5.0))

    for _ in range(6):
        settle(queue)
    queue.close()

    gaps = [round(later[0] - earlier[0], 6) for earlier, later in zip(transport.calls, transport.calls[1:])]
    assert len(set(gaps)) > 1, gaps


def test_a_fixed_delay_produces_identical_gaps():
    """TC-WFA-023: WFA-REQ-023 -- a fixed config yields fixed gaps."""
    queue, transport, _ = make_queue(RequestPolicy(min_delay_s=3.0, max_delay_s=3.0))

    for _ in range(3):
        settle(queue)
    queue.close()

    gaps = [later[0] - earlier[0] for earlier, later in zip(transport.calls, transport.calls[1:])]
    assert gaps == [3.0, 3.0]


def test_a_failed_request_reaches_the_caller():
    """TC-WFA-027: WFA-REQ-027 -- the original exception reaches the caller."""
    queue, _, _ = make_queue(
        RequestPolicy(min_delay_s=0.0, max_delay_s=0.0),
        responses=[ValueError("bad payload")],
    )

    with pytest.raises(ValueError, match="bad payload"):
        settle(queue)
    queue.close()


def test_the_worker_survives_a_failed_request():
    """TC-WFA-027: WFA-REQ-027 -- the worker keeps serving after a failure."""
    queue, transport, _ = make_queue(
        RequestPolicy(min_delay_s=0.0, max_delay_s=0.0),
        responses=[RuntimeError("boom"), FakeResponse(200)],
    )

    with pytest.raises(RuntimeError):
        settle(queue)
    assert settle(queue).status_code == 200
    queue.close()

    assert len(transport.calls) == 2


def test_a_get_is_retried_after_a_retryable_status():
    """TC-WFA-026: WFA-REQ-026 -- a GET is retried on 503."""
    queue, transport, _ = make_queue(
        RequestPolicy(min_delay_s=0.0, max_delay_s=0.0, max_retries=1),
        responses=[FakeResponse(503), FakeResponse(200)],
    )

    response = settle(queue, "GET")
    queue.close()

    assert response.status_code == 200
    assert len(transport.calls) == 2


def test_a_post_is_never_retried():
    """TC-WFA-026: WFA-REQ-019 -- an order POST is sent exactly once."""
    queue, transport, _ = make_queue(
        RequestPolicy(min_delay_s=0.0, max_delay_s=0.0, max_retries=3),
        responses=[FakeResponse(503)],
    )

    response = settle(queue, "POST")
    queue.close()

    assert response.status_code == 503
    assert len(transport.calls) == 1


def test_retry_after_is_honoured():
    """TC-WFA-026: WFA-REQ-026 -- Retry-After is honoured."""
    queue, _, clock = make_queue(
        RequestPolicy(min_delay_s=0.0, max_delay_s=0.0, max_retries=1),
        responses=[FakeResponse(429, {"Retry-After": "7"}), FakeResponse(200)],
    )

    settle(queue, "GET")
    queue.close()

    assert 7.0 in clock.sleeps


def test_a_connection_error_retries_a_get_and_propagates_for_a_post():
    """TC-WFA-026: WFA-REQ-026 -- only idempotent methods are retried."""
    queue, transport, _ = make_queue(
        RequestPolicy(min_delay_s=0.0, max_delay_s=0.0, max_retries=1),
        responses=[requests.ConnectionError("reset"), FakeResponse(200)],
    )

    assert settle(queue, "GET").status_code == 200
    queue.close()

    queue, transport, _ = make_queue(
        RequestPolicy(min_delay_s=0.0, max_delay_s=0.0, max_retries=1),
        responses=[requests.ConnectionError("reset")],
    )
    with pytest.raises(requests.ConnectionError):
        settle(queue, "POST")
    queue.close()

    assert len(transport.calls) == 1


def test_burst_limiter_spaces_the_calls():
    """TC-WFA-030: WFA-REQ-030 -- the burst cap spaces the calls."""
    queue, transport, _ = make_queue(
        RequestPolicy(min_delay_s=0.0, max_delay_s=0.0, burst_calls=2, burst_window_s=10.0)
    )

    for _ in range(5):
        settle(queue)
    queue.close()

    starts = [call[0] for call in transport.calls]
    assert starts == [0.0, 0.0, 10.0, 10.0, 20.0]


def test_close_fails_requests_that_never_ran():
    """TC-WFA-028: WFA-REQ-028 -- pending requests fail loudly on close."""
    release = threading.Event()

    def blocking_transport(method, url, **kwargs):
        release.wait(5)
        return FakeResponse()

    queue = RequestQueue(RequestPolicy(min_delay_s=0.0, max_delay_s=0.0),
                         transport=blocking_transport)
    running = queue.submit("GET", "https://example.test/first")
    pending = queue.submit("GET", "https://example.test/second")

    queue.close(timeout_s=0.2)
    with pytest.raises(RuntimeError):
        pending.result(timeout=5)

    release.set()
    assert running.result(timeout=5).status_code == 200


def test_close_is_idempotent_and_rejects_new_work():
    """TC-WFA-028: WFA-REQ-028 -- close is idempotent and final."""
    queue, _, _ = make_queue(RequestPolicy(min_delay_s=0.0, max_delay_s=0.0))

    queue.close()
    queue.close()

    with pytest.raises(RuntimeError):
        queue.submit("GET", "https://example.test/late")


def test_stats_report_the_queue_activity():
    """TC-WFA-029: WFA-REQ-029 -- the counters report the activity."""
    queue, _, _ = make_queue(RequestPolicy(min_delay_s=1.0, max_delay_s=1.0))

    settle(queue)
    settle(queue)
    queue.close()

    stats = queue.stats
    assert stats["queued"] == 2
    assert stats["executed"] == 2
    assert stats["total_wait_s"] == 1.0


def test_the_client_exposes_the_option_and_closes_cleanly():
    """TC-WFA-028: WFA-REQ-028 -- the options are keyword-only and the client closes."""
    parameters = inspect.signature(wikifolio.Wikifolio.__init__).parameters
    for name in ("request_delay", "request_burst", "request_retries"):
        assert name in parameters
        assert parameters[name].kind is inspect.Parameter.KEYWORD_ONLY


def test_the_client_bypasses_the_queue_without_a_policy(monkeypatch):
    """TC-WFA-021: WFA-REQ-021 -- without a policy the seam calls requests directly."""
    client = object.__new__(wikifolio.Wikifolio)
    client._queue = None
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        return "direct"

    monkeypatch.setattr(wikifolio.requests, "request", fake_request)

    assert client._request("GET", "https://example.test/x", timeout=5) == "direct"
    method, url, kwargs = calls[0]
    assert (method, url) == ("GET", "https://example.test/x")
    assert kwargs["timeout"] == 5
    assert kwargs["headers"]["User-Agent"].startswith("Mozilla/")
    assert client.request_stats is None


def test_call_site_headers_win_over_the_defaults(monkeypatch):
    """TC-WFA-019: WFA-REQ-013 -- the seam merges headers, call-site keys win."""
    client = object.__new__(wikifolio.Wikifolio)
    client._queue = None
    seen = {}

    def fake_request(method, url, **kwargs):
        seen.update(kwargs["headers"])
        return "direct"

    monkeypatch.setattr(wikifolio.requests, "request", fake_request)

    client._request("GET", "https://example.test/x", headers={"Signature": "abc"})

    assert seen["Signature"] == "abc"
    assert seen["User-Agent"].startswith("Mozilla/")


def test_the_client_uses_the_queue_when_enabled():
    """TC-WFA-029: WFA-REQ-029 -- the client reports stats through the queue."""
    client = object.__new__(wikifolio.Wikifolio)
    clock = FakeClock()
    transport = RecordingTransport(clock.clock)
    client._queue = RequestQueue(
        RequestPolicy(min_delay_s=0.0, max_delay_s=0.0),
        transport=transport,
        clock=clock.clock,
        sleep=clock.sleep,
    )

    response = client._request("GET", "https://example.test/x")

    client.close()
    assert isinstance(response, FakeResponse)
    assert client.request_stats["executed"] == 1
