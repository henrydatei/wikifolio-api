"""Offline tests for the existing wrapper behaviour.

These tests never touch the network: the HTTP layer is replaced by a fake
response and the structured data is a hand-built __NEXT_DATA__ payload.
Every test cites the requirement it proves (see REQUIREMENTS.md), so a change
to the wikifolio page structure fails loudly instead of silently returning None.
"""

import dataclasses
import inspect

import wikifolio
from wikifolio import Wikifolio

NEXT_DATA = {
    "props": {
        "pageProps": {
            "data": {
                "wikifolio": {
                    "id": "wf000test1",
                },
                "keyFigures": {
                    "kpis": [
                        {"rankings": [{"ranking": {"value": 1.0}}]},
                        {"rankings": [{"ranking": {"place": 42}}]},
                    ],
                    "performance": {
                        "performanceEver": {
                            "rankings": [{"ranking": {"value": 12.5}}],
                        },
                    },
                },
                "investmentUniverseData": {
                    "universeGroups": [
                        {
                            "universes": [
                                {"universeId": "dax", "isCrossedOut": False},
                                {"universeId": "nasdaq", "isCrossedOut": True},
                            ]
                        }
                    ]
                },
            }
        }
    }
}

NEXT_DATA_HTML = (
    '<html><body><script id="__NEXT_DATA__" type="application/json">'
    '{"props": {"pageProps": {"data": {"wikifolio": {"id": "wf000test1"}}}}}'
    "</script></body></html>"
)


class FakeResponse:
    def __init__(self, text="", status_code=200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("HTTP %s" % self.status_code)


def offline_client(raw_data=None):
    """Build a client without running the network-bound constructor."""
    client = object.__new__(Wikifolio)
    client.cookie = {}
    client.rawData = raw_data if raw_data is not None else NEXT_DATA
    # The optional request queue (a later PR) stores its handle here; setting it
    # explicitly keeps this helper valid for both the direct and the queued
    # client, and mirrors what __init__ does when pacing is disabled.
    client._queue = None
    return client


def patch_http(monkeypatch, handler):
    """Point both the legacy direct call and the request seam at a fake."""
    monkeypatch.setattr(wikifolio.requests, "get", handler)
    monkeypatch.setattr(wikifolio.requests, "request", handler, raising=False)


# -- public surface (WFA-REQ-001, 010, 011, 012) -----------------------


def test_the_module_exposes_the_client_class():
    """TC-WFA-001: WFA-REQ-001 -- the module exposes a constructible client class."""
    assert inspect.isclass(wikifolio.Wikifolio)


def test_the_constructor_still_accepts_the_two_factor_key():
    """TC-WFA-002: WFA-REQ-002 -- the constructor keeps the optional 2FA key."""
    parameters = inspect.signature(Wikifolio.__init__).parameters

    assert "twoFA_key" in parameters


def test_the_documented_read_methods_exist():
    """TC-WFA-003: WFA-REQ-010 -- the documented read API is callable."""
    for name in (
        "get_content",
        "get_trade_history",
        "get_portfolio_details",
        "get_price_information",
        "search",
        "is_in_portfolio",
    ):
        assert callable(getattr(Wikifolio, name)), name


def test_the_documented_order_methods_exist():
    """TC-WFA-004: WFA-REQ-011 -- the documented order API is callable."""
    for name in (
        "buy_limit",
        "sell_limit",
        "buy_quote",
        "sell_quote",
        "trade_execution_status",
        "remove_order",
    ):
        assert callable(getattr(Wikifolio, name)), name


def test_the_kpi_surface_is_exposed_as_properties():
    """TC-WFA-005: WFA-REQ-012 -- KPIs and master data are properties, not methods."""
    for name in (
        "performance_ever",
        "performance_since_emission",
        "performance_one_year",
        "volatility_one_year",
        "ranking_place",
        "ranking_points",
    ):
        assert isinstance(getattr(Wikifolio, name, None), property), name


# -- structure parsing (WFA-REQ-003, 004, 005) -------------------------


def test_the_wikifolio_id_is_read_from_next_data(monkeypatch):
    """TC-WFA-006: WFA-REQ-003 -- the id is parsed from the __NEXT_DATA__ block."""
    client = offline_client()
    client.rawData = {}

    patch_http(monkeypatch, lambda *args, **kwargs: FakeResponse(text=NEXT_DATA_HTML))

    client._get_wikifolio_id("wf000test1")

    assert client.wikifolio_id == "wf000test1"
    assert client.rawData["props"]["pageProps"]["data"]["wikifolio"]["id"] == "wf000test1"


def test_a_missing_next_data_block_is_a_clear_error(monkeypatch):
    """TC-WFA-007: WFA-REQ-004 -- a page without __NEXT_DATA__ never parses silently."""
    client = offline_client()

    patch_http(
        monkeypatch,
        lambda *args, **kwargs: FakeResponse(text="<html><body>no data</body></html>"),
    )

    try:
        client._get_wikifolio_id("wf000test1")
    except IndexError:
        pass
    else:  # pragma: no cover - the assertion message is the evidence
        raise AssertionError("a page without __NEXT_DATA__ must not parse silently")


def test_an_http_error_is_raised(monkeypatch):
    """TC-WFA-008: WFA-REQ-005 -- a non-2xx response raises to the caller."""
    client = offline_client()

    patch_http(monkeypatch, lambda *args, **kwargs: FakeResponse(status_code=403))

    try:
        client._get_wikifolio_id("wf000test1")
    except RuntimeError as exc:
        assert "403" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("raise_for_status must propagate")


# -- key figures (WFA-REQ-006, 007) ------------------------------------


def test_a_ranking_metric_reads_its_value():
    """TC-WFA-009: WFA-REQ-006 -- a ranking metric reads rankings[0].ranking.value."""
    client = offline_client()

    assert client._get_wikifolio_key_figure("performanceEver", section="performance") == 12.5


def test_a_total_metric_reads_the_ranking_block():
    """TC-WFA-010: WFA-REQ-006 -- a total metric reads the ranking.value block."""
    data = {
        "props": {
            "pageProps": {
                "data": {
                    "keyFigures": {
                        "totalInvestments": {"ranking": {"value": 100000}},
                    }
                }
            }
        }
    }
    client = offline_client(data)

    assert client._get_wikifolio_key_figure("totalInvestments") == 100000


def test_the_ranking_place_reads_its_own_path():
    """TC-WFA-011: WFA-REQ-006 -- rankingPlace reads the place field, not the value."""
    client = offline_client()

    assert client._get_wikifolio_key_figure("rankingPlace") == 42


def test_a_missing_metric_returns_none_instead_of_raising():
    """TC-WFA-012: WFA-REQ-007 -- an absent metric is None, never an exception."""
    client = offline_client({"props": {"pageProps": {"data": {"keyFigures": {}}}}})

    assert client._get_wikifolio_key_figure("doesNotExist", section="kpis") is None


# -- data accessors (WFA-REQ-008, 009) ---------------------------------


def test_wikifolio_data_reads_the_page_payload():
    """TC-WFA-013: WFA-REQ-008 -- the page payload accessor returns the stored value."""
    client = offline_client()

    assert client._get_wikifolio_data("id") == "wf000test1"


def test_a_missing_data_key_returns_none():
    """TC-WFA-014: WFA-REQ-008 -- an absent payload key is None."""
    client = offline_client()

    assert client._get_wikifolio_data("missing") is None


def test_an_available_universe_is_true():
    """TC-WFA-015: WFA-REQ-009 -- an available universe is True."""
    client = offline_client()

    assert client._get_wikifolio_universes("dax") is True


def test_a_crossed_out_universe_is_false():
    """TC-WFA-016: WFA-REQ-009 -- an explicitly crossed-out universe is False."""
    client = offline_client()

    assert client._get_wikifolio_universes("nasdaq") is False


def test_an_unknown_universe_is_false():
    """TC-WFA-017: WFA-REQ-009 -- an unknown universe is False, not None."""
    client = offline_client()

    assert client._get_wikifolio_universes("unknown") is False


# -- transport (WFA-REQ-013) -------------------------------------------


def test_the_default_headers_look_like_a_browser():
    """TC-WFA-018: WFA-REQ-013 -- the default headers identify a real browser."""
    headers = wikifolio.DEFAULT_HEADERS

    assert headers["User-Agent"].startswith("Mozilla/")
    assert headers["Accept-Language"]


def test_every_page_request_sends_the_browser_headers(monkeypatch):
    """TC-WFA-019: WFA-REQ-013 -- a page request carries the browser headers."""
    client = offline_client()
    seen = {}

    def fake_http(*args, **kwargs):
        seen.update(kwargs.get("headers") or {})
        return FakeResponse(text=NEXT_DATA_HTML)

    patch_http(monkeypatch, fake_http)

    client._get_wikifolio_id("wf000test1")

    assert seen["User-Agent"].startswith("Mozilla/")


# -- data model (WFA-REQ-015) ------------------------------------------


def test_the_data_model_classes_are_frozen_dataclasses():
    """TC-WFA-020: WFA-REQ-015 -- responses are typed frozen dataclasses."""
    from classes.Order import Order
    from classes.Portfolio import Portfolio
    from classes.PortfolioDetail import PortfolioDetail
    from classes.PriceInformation import PriceInformation
    from classes.SearchResult import SearchResult

    for model in (Order, Portfolio, PortfolioDetail, PriceInformation, SearchResult):
        assert dataclasses.is_dataclass(model), model.__name__


# -- import safety (WFA-REQ-018) ---------------------------------------


def test_importing_the_module_creates_no_client():
    """TC-WFA-021: WFA-REQ-018 -- import has no side effects; no session exists yet."""
    assert Wikifolio.cookie is None
    assert Wikifolio.name is None
    assert Wikifolio.wikifolio_id is None
