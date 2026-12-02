"""Offline tests for the existing wrapper behaviour.

These tests never touch the network: the HTTP layer is replaced by a fake
response and the structured data is a hand-built __NEXT_DATA__ payload.
They pin the parsing helpers and the public surface, so a change to the
Wikifolio page structure fails loudly instead of silently returning None.
"""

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
    return client


# -- public surface ---------------------------------------------------


def test_the_module_exposes_the_client_class():
    assert inspect.isclass(wikifolio.Wikifolio)


def test_the_constructor_still_accepts_the_two_factor_key():
    parameters = inspect.signature(Wikifolio.__init__).parameters

    assert "twoFA_key" in parameters


def test_the_documented_order_methods_exist():
    for name in (
        "buy_limit",
        "sell_limit",
        "buy_quote",
        "sell_quote",
        "trade_execution_status",
        "remove_order",
    ):
        assert callable(getattr(Wikifolio, name)), name


def test_the_documented_read_methods_exist():
    for name in (
        "get_content",
        "get_trade_history",
        "get_portfolio_details",
        "get_price_information",
        "search",
        "is_in_portfolio",
    ):
        assert callable(getattr(Wikifolio, name)), name


def test_the_performance_properties_are_properties():
    for name in (
        "performance_ever",
        "performance_since_emission",
        "performance_one_year",
        "volatility_one_year",
        "ranking_place",
        "ranking_points",
    ):
        assert isinstance(getattr(Wikifolio, name, None), property), name


# -- structure parsing ------------------------------------------------


def test_the_wikifolio_id_is_read_from_next_data(monkeypatch):
    client = offline_client()
    client.rawData = {}

    def fake_http(*args, **kwargs):
        return FakeResponse(text=NEXT_DATA_HTML)

    # request_delay is off in this release, so the wrapper calls
    # requests.get directly; patching request too keeps this test valid for
    # the queued variant of the client.
    monkeypatch.setattr(wikifolio.requests, "get", fake_http)
    monkeypatch.setattr(wikifolio.requests, "request", fake_http, raising=False)

    client._get_wikifolio_id("wf000test1")

    assert client.wikifolio_id == "wf000test1"
    assert client.rawData["props"]["pageProps"]["data"]["wikifolio"]["id"] == "wf000test1"


def test_a_missing_next_data_block_is_a_clear_error(monkeypatch):
    client = offline_client()

    def fake_http(*args, **kwargs):
        return FakeResponse(text="<html><body>no data</body></html>")

    monkeypatch.setattr(wikifolio.requests, "get", fake_http)
    monkeypatch.setattr(wikifolio.requests, "request", fake_http, raising=False)

    try:
        client._get_wikifolio_id("wf000test1")
    except IndexError:
        pass
    else:  # pragma: no cover - the assertion message is the evidence
        raise AssertionError("a page without __NEXT_DATA__ must not parse silently")


def test_an_http_error_is_raised(monkeypatch):
    client = offline_client()

    def fake_http(*args, **kwargs):
        return FakeResponse(status_code=403)

    monkeypatch.setattr(wikifolio.requests, "get", fake_http)
    monkeypatch.setattr(wikifolio.requests, "request", fake_http, raising=False)

    try:
        client._get_wikifolio_id("wf000test1")
    except RuntimeError as exc:
        assert "403" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("raise_for_status must propagate")


# -- key figures ------------------------------------------------------


def test_a_ranking_metric_reads_its_value():
    client = offline_client()

    assert client._get_wikifolio_key_figure("performanceEver", section="performance") == 12.5


def test_a_total_metric_reads_the_ranking_block():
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
    client = offline_client()

    assert client._get_wikifolio_key_figure("rankingPlace") == 42


def test_a_missing_metric_returns_none_instead_of_raising():
    client = offline_client({"props": {"pageProps": {"data": {"keyFigures": {}}}}})

    assert client._get_wikifolio_key_figure("doesNotExist", section="kpis") is None


# -- data accessors ---------------------------------------------------


def test_wikifolio_data_reads_the_page_payload():
    client = offline_client()

    assert client._get_wikifolio_data("id") == "wf000test1"


def test_a_missing_data_key_returns_none():
    client = offline_client()

    assert client._get_wikifolio_data("missing") is None


def test_an_available_universe_is_true():
    client = offline_client()

    assert client._get_wikifolio_universes("dax") is True


def test_a_crossed_out_universe_is_false():
    client = offline_client()

    assert client._get_wikifolio_universes("nasdaq") is False


def test_an_unknown_universe_is_false():
    client = offline_client()

    assert client._get_wikifolio_universes("unknown") is False
