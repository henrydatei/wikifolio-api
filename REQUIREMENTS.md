# Software requirements: wikifolio-api

Status: proposal, written against the code on `main` (38098e9, after PR #22
`logoUrl` and PR #23 browser headers). Section 1.5 specifies the optional
request pacing that the follow-up request-queue pull request delivers; every
other requirement describes `main`.

This document states **what the package must do**, in a form that a test can
check. Requirement IDs are stable: they are cited in test docstrings, so a
requirement without a test is visible, and a test without a requirement is
visible too.

Scope: the `Wikifolio` client in `wikifolio.py`, its parsing helpers, the
`classes/` data model, and the HTTP/WebSocket transport it owns. Out of scope:
the wikifolio platform itself, the website structure beyond what the client
parses, and any caller's trading policy.

Conventions:

- `WFA-REQ-<nnn>` is one requirement. The number never changes; a withdrawn
  requirement keeps its number and is marked `Withdrawn`.
- `TC-WFA-<nnn>` is one test case, cited in the test's docstring as
  `"""TC-WFA-013: WFA-REQ-013 -- <what it proves>"""`.
- Status is one of:
  - **Verified** -- a test in `tests/` proves it offline.
  - **Implemented, unverified** -- the code does it, but no offline test can
    prove it (needs the live platform).
  - **Planned** -- belongs to an open pull request, not yet on `main`.

## 1. Functional requirements

### 1.1 Authentication and identity

| ID | Requirement | Status |
|---|---|---|
| WFA-REQ-001 | The constructor authenticates with e-mail, password and `keepLoggedIn`, stores the returned cookies on the instance and raises on an HTTP failure. It must not return a half-initialised client. | Verified (TC-WFA-001) |
| WFA-REQ-002 | When a TOTP key is supplied, the client verifies the second factor via `/api/totp/verify` and keeps the session cookie returned by that call. Without a key, no 2FA call is made. | Implemented, unverified |
| WFA-REQ-003 | The wikifolio id is resolved from the public page's `__NEXT_DATA__` JSON block for the given wikifolio name, and stored as `wikifolio_id` (and in `rawData`). | Verified (TC-WFA-006) |
| WFA-REQ-004 | A page without a parseable `__NEXT_DATA__` block is a **loud** error. The client must never silently continue with an empty or `None` payload. | Verified (TC-WFA-007) |

### 1.2 Transport

| ID | Requirement | Status |
|---|---|---|
| WFA-REQ-005 | Every response is checked with `raise_for_status()`; a non-2xx status raises to the caller and is never converted into a `None` value. | Verified (TC-WFA-008) |
| WFA-REQ-013 | Every HTTP request carries the browser-shaped `DEFAULT_HEADERS` (a Chrome `User-Agent` and an `Accept-Language`). A call-site header mapping is merged **on top** of them, so a call-site key wins. | Verified (TC-WFA-018, TC-WFA-019) |
| WFA-REQ-014 | The WebSocket handshake for the quote stream sends the same browser headers, because the platform rejects a bare client there as well. | Implemented, unverified |
| WFA-REQ-016 | No runtime dependency outside `requirements.txt` (`lxml`, `pyotp`, `requests`, `websocket_client`). A feature that needs another library is a documented decision, not an import. | Process |

### 1.3 Reading data

| ID | Requirement | Status |
|---|---|---|
| WFA-REQ-006 | Scalar key figures are read from their own JSON paths: a ranking metric from `rankings[0].ranking.value`, a total metric from the `ranking.value` block, and `rankingPlace` from `rankings[0].ranking.place`. | Verified (TC-WFA-009..011) |
| WFA-REQ-007 | A metric that does not exist yields `None`. A missing metric is data absence, not an error. | Verified (TC-WFA-012) |
| WFA-REQ-008 | Page payload accessors (`_get_wikifolio_data`, `_get_wikifolio_master_data`, `_get_wikifolio_certificates`) read their value from the stored page payload and yield `None` for an absent key. | Verified (TC-WFA-013, TC-WFA-014) |
| WFA-REQ-009 | Investment-universe membership is tri-state at the source and boolean here: an explicitly crossed-out universe is `False`, an unknown universe is `False`, an available universe is `True`. | Verified (TC-WFA-015..017) |
| WFA-REQ-010 | The public read API exists with its documented return types: `get_content() -> Portfolio`, `get_trade_history(page, page_size) -> List[Order]`, `get_portfolio_details() -> List[PortfolioDetail]`, `get_price_information() -> PriceInformation`, `search(term) -> List[SearchResult]`, `is_in_portfolio(isin) -> (bool, int)`. | Verified (TC-WFA-003) |
| WFA-REQ-012 | The KPI and master-data surface is exposed as **properties** (not methods), each returning `Optional[...]`: performance, volatility, risk, ranking, identity, fees, currency, universes. Renaming one is a breaking change. | Verified (TC-WFA-005) |

### 1.4 Trading

| ID | Requirement | Status |
|---|---|---|
| WFA-REQ-011 | The order API exists: `buy_limit`, `sell_limit`, `buy_quote`, `sell_quote`, `remove_order`, and `trade_execution_status(order_uuid) -> ExecutionStatusResponse`. | Verified (TC-WFA-004) |
| WFA-REQ-019 | An order call never retries itself at the transport layer. A duplicated placement could duplicate a fill, so a retry is the caller's decision, never the library's. | Planned (request-queue PR) |

### 1.5 Request pacing (optional)

The README asks every user to pause between API actions. The pacing requirement
group makes that a built-in option instead of caller-side `time.sleep()` calls.
These requirements are specified here and delivered by the request-queue pull
request, so the behaviour is agreed before the code exists.

| ID | Requirement | Status |
|---|---|---|
| WFA-REQ-021 | Pacing is **opt-in** and enabled with keyword-only constructor arguments. With none of them supplied, the client must behave exactly as before: no worker thread, no delay, the direct request path. | Planned (request-queue PR) |
| WFA-REQ-022 | The delay is configured as a number (fixed gap) or a `(min, max)` pair (randomised gap). An inverted range, a negative delay or an incomplete burst pair is rejected with `ValueError` at construction time. | Planned (request-queue PR) |
| WFA-REQ-023 | Each gap is drawn uniformly from the configured range, is measured from the **end of the previous response**, and never lies outside the bounds. A fixed configuration produces identical gaps. | Planned (request-queue PR) |
| WFA-REQ-024 | At most one request is in flight per client, even when the caller is multi-threaded, and requests execute in submission order. | Planned (request-queue PR) |
| WFA-REQ-025 | The first request after construction (the login) is not delayed: an idle client pays no artificial latency. | Planned (request-queue PR) |
| WFA-REQ-026 | Only idempotent methods (GET, HEAD, OPTIONS) are retried. A `Retry-After` header is honoured and capped, a connection error backs off exponentially, and every retry passes through the same randomised gap. A non-idempotent request is sent exactly once. | Planned (request-queue PR) |
| WFA-REQ-027 | A failed request reaches the caller with its original exception type, and the queue keeps serving: the next request still executes. The worker never dies on a job error. | Planned (request-queue PR) |
| WFA-REQ-028 | `close()` (or the context manager) stops the worker, fails every request that never ran with a clear `RuntimeError`, is idempotent, and rejects new work afterwards. | Planned (request-queue PR) |
| WFA-REQ-029 | The queue exposes counters (`queued`, `executed`, `retried`, `failed`, `total_wait_s`) so a caller can see how much time pacing cost. No logging configuration is required. | Planned (request-queue PR) |
| WFA-REQ-030 | A configured burst cap (`calls` per `window_s`) limits how many requests leave within a window, in addition to the per-request gap. | Planned (request-queue PR) |

### 1.6 Data model

| ID | Requirement | Status |
|---|---|---|
| WFA-REQ-015 | Each response shape has a typed model in `classes/`: a frozen dataclass with named fields, not a bare dict. Unknown extra fields in a payload must not break the parse. | Verified (TC-WFA-020) |

## 2. Non-functional requirements

| ID | Requirement | Status |
|---|---|---|
| WFA-REQ-017 | The test suite runs offline with an injected HTTP layer and completes in a few seconds. No test may reach the network, and no test may depend on a live wikifolio account. | Verified (the suite itself) |
| WFA-REQ-018 | Importing the module has no side effects: no login, no socket, no file write. A client exists only after the caller constructs one. | Verified (TC-WFA-021) |
| WFA-REQ-020 | The public method signatures are backward compatible within a major version: new options are keyword-only with defaults that reproduce the previous behaviour. | Process |

## 3. Traceability

| Requirement | Test case(s) | File |
|---|---|---|
| WFA-REQ-001 | TC-WFA-001 | `tests/test_wikifolio_smoke.py` |
| WFA-REQ-002 | -- (implemented, unverified) | -- |
| WFA-REQ-003 | TC-WFA-006 | `tests/test_wikifolio_smoke.py` |
| WFA-REQ-004 | TC-WFA-007 | `tests/test_wikifolio_smoke.py` |
| WFA-REQ-005 | TC-WFA-008 | `tests/test_wikifolio_smoke.py` |
| WFA-REQ-006 | TC-WFA-009, TC-WFA-010, TC-WFA-011 | `tests/test_wikifolio_smoke.py` |
| WFA-REQ-007 | TC-WFA-012 | `tests/test_wikifolio_smoke.py` |
| WFA-REQ-008 | TC-WFA-013, TC-WFA-014 | `tests/test_wikifolio_smoke.py` |
| WFA-REQ-009 | TC-WFA-015, TC-WFA-016, TC-WFA-017 | `tests/test_wikifolio_smoke.py` |
| WFA-REQ-010 | TC-WFA-003 | `tests/test_wikifolio_smoke.py` |
| WFA-REQ-011 | TC-WFA-004 | `tests/test_wikifolio_smoke.py` |
| WFA-REQ-012 | TC-WFA-005 | `tests/test_wikifolio_smoke.py` |
| WFA-REQ-013 | TC-WFA-018, TC-WFA-019 | `tests/test_wikifolio_smoke.py` |
| WFA-REQ-014 | -- (implemented, unverified) | -- |
| WFA-REQ-015 | TC-WFA-020 | `tests/test_wikifolio_smoke.py` |
| WFA-REQ-016 | -- (process) | -- |
| WFA-REQ-017 | the suite | `tests/` |
| WFA-REQ-018 | TC-WFA-021 | `tests/test_wikifolio_smoke.py` |
| WFA-REQ-019 | Planned (request-queue PR) | -- | -- |
| WFA-REQ-020 | -- (process) | -- |
| WFA-REQ-021 | Planned: TC-WFA-021 | `tests/test_request_queue.py` |
| WFA-REQ-022 | Planned: TC-WFA-022 | `tests/test_request_queue.py` |
| WFA-REQ-023 | Planned: TC-WFA-023 | `tests/test_request_queue.py` |
| WFA-REQ-024 | Planned: TC-WFA-024 | `tests/test_request_queue.py` |
| WFA-REQ-025 | Planned: TC-WFA-025 | `tests/test_request_queue.py` |
| WFA-REQ-026 | Planned: TC-WFA-026 | `tests/test_request_queue.py` |
| WFA-REQ-027 | Planned: TC-WFA-027 | `tests/test_request_queue.py` |
| WFA-REQ-028 | Planned: TC-WFA-028 | `tests/test_request_queue.py` |
| WFA-REQ-029 | Planned: TC-WFA-029 | `tests/test_request_queue.py` |
| WFA-REQ-030 | Planned: TC-WFA-030 | `tests/test_request_queue.py` |

## 4. Known gaps

Recorded so they are not mistaken for coverage:

1. **2FA (WFA-REQ-002)** and the **WebSocket handshake (WFA-REQ-014)** need a
   live account; only a manual check can prove them today.
2. The order methods are surface-checked only. Their request/response handling
   is not covered offline, because the payloads are produced by the live
   platform.
3. `_get_wikifolio_master_data()` and `_get_wikifolio_certificates()` have no
   dedicated test yet; they share the accessor path covered by TC-WFA-013.
4. The pacing group (WFA-REQ-021 .. WFA-REQ-030) is specified but not
   implemented on `main`. It is delivered by the request-queue pull request,
   which also turns each row from Planned to Verified and adds the tests named
   in the traceability table. Until that PR lands, `request_delay` does not
   exist.
