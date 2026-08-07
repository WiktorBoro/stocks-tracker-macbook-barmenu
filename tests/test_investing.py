"""Investing.com provider: parsing, pacing, caching and fallback behaviour.

Everything here is offline — the client is replaced by fakes, so the suite never
touches investing.com (which is also the point: the real thing must be polled
sparingly).
"""
import json

import pytest

from stock_tracker.domain.errors import ProviderError, SymbolNotFoundError, ThrottledError, ValidationError
from stock_tracker.domain.models import AppSettings, AssetType, Instrument, InvestingLink
from stock_tracker.providers.investing import (
    InvestingClient,
    InvestingPriceProvider,
    InvestingResolver,
    PolitePacer,
    parse_instrument_page,
    quote_from_candles,
)

UBI = Instrument("UBI.PA", AssetType.STOCK, display_name="Ubisoft")
LINK = InvestingLink(pair_id="6984", name="Ubisoft Entertainment SA", currency="EUR",
                     exchange="Paris", url="/equities/ubisoft")


def _candles(*closes):
    return {"data": [[i * 86400000, c, c, c, c, 100, 0] for i, c in enumerate(closes)]}


# -- candle parsing ---------------------------------------------------------

def test_quote_uses_last_candle_as_price_and_previous_as_baseline():
    rows = _candles(5.15, 5.28)["data"]
    quote = quote_from_candles(rows, UBI, LINK, now=1234.0)
    assert quote.price == pytest.approx(5.28)
    assert quote.change_percent == pytest.approx((5.28 - 5.15) / 5.15 * 100)
    assert quote.currency == "EUR"
    assert quote.source == "investing"
    assert quote.timestamp == 1234.0


def test_quote_needs_two_candles():
    assert quote_from_candles(_candles(5.15)["data"], UBI, LINK, now=0.0) is None
    assert quote_from_candles([], UBI, LINK, now=0.0) is None


def test_quote_rejects_zero_or_unparseable_closes():
    assert quote_from_candles(_candles(0, 5.28)["data"], UBI, LINK, now=0.0) is None
    assert quote_from_candles(_candles(5.15, 0)["data"], UBI, LINK, now=0.0) is None
    rows = [[0, 1, 1, 1, "n/a", 1], [0, 1, 1, 1, None, 1]]
    assert quote_from_candles(rows, UBI, LINK, now=0.0) is None


# -- page parsing -----------------------------------------------------------

def _page(state, extra_html=""):
    payload = {"props": {"pageProps": {"state": state}}}
    return (
        '<html><body>%s<script id="__NEXT_DATA__" type="application/json">%s</script></body></html>'
        % (extra_html, json.dumps(payload))
    )


def test_parse_instrument_page_reads_next_data():
    html = _page({
        "equityStore": {"instrument": {
            "price": {"instrumentId": "6984", "last": 5.25, "currency": "EUR",
                      "long_name": "Ubisoft Entertainment SA"},
            "relatives": {"relatives": [
                {"id": "6984", "symbol": "UBIP", "exchangeName": "Paryż"},
                {"id": "948854", "symbol": "0NVL", "exchangeName": "Londyn"},
            ]},
        }},
    })
    facts = parse_instrument_page(html)
    assert facts["pair_id"] == "6984"
    assert facts["currency"] == "EUR"
    assert facts["name"] == "Ubisoft Entertainment SA"
    assert facts["symbol"] == "UBIP" and facts["exchange"] == "Paryż"


def test_parse_instrument_page_falls_back_to_regex():
    facts = parse_instrument_page('<div data-x="1">"instrumentId":"12345"</div>')
    assert facts["pair_id"] == "12345"


def test_parse_instrument_page_survives_broken_json():
    html = '<script id="__NEXT_DATA__" type="application/json">{not json</script>'
    assert parse_instrument_page(html) == {}


# -- pacer ------------------------------------------------------------------

def test_pacer_spaces_requests_and_adds_jitter():
    clock = {"t": 0.0}
    slept = []

    def sleep(d):
        slept.append(d)
        clock["t"] += d

    pacer = PolitePacer(min_interval=1.0, jitter=1.0, sleep=sleep,
                        now=lambda: clock["t"], rand=lambda: 0.5)
    pacer.wait()                      # first call is free
    assert slept == []
    pacer.wait()
    assert slept == [pytest.approx(1.5)]   # min + jitter*0.5
    clock["t"] += 10.0                # a long idle period must not bank credit
    pacer.wait()
    assert len(slept) == 1


# -- client -----------------------------------------------------------------

class _Resp:
    def __init__(self, status=200, payload=None, text="", headers=None):
        self.status_code = status
        self._payload = payload
        self.text = text
        self.headers = headers or {}

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class _Session:
    def __init__(self, *responses):
        self._responses = list(responses)
        self.calls = []

    def request(self, method, url, params=None, data=None, headers=None, timeout=None):
        self.calls.append({"method": method, "url": url, "params": params,
                           "data": data, "headers": headers})
        return self._responses.pop(0) if self._responses else _Resp(200, {})


class _NoWait:
    def wait(self):
        pass


def _client(*responses, **kwargs):
    return InvestingClient(session=_Session(*responses), pacer=_NoWait(), **kwargs)


def test_client_sends_edition_headers():
    client = _client(_Resp(200, {"ok": True}), edition="de")
    client.get_json("https://api.investing.com/x", {"a": 1}, referer="/equities/foo")
    call = client._session.calls[0]
    assert call["headers"]["domain-id"] == "de"
    assert call["headers"]["Referer"] == "https://de.investing.com/equities/foo"
    assert call["headers"]["Origin"] == "https://de.investing.com"
    assert call["headers"]["Accept-Language"].startswith("de-DE")


def test_api_calls_carry_xhr_fetch_metadata_not_navigation_metadata():
    # curl_cffi merges our headers over the impersonated browser's, whose
    # defaults describe a top-level navigation. Leaving those on a JSON XHR that
    # also carries an Origin is a combination no browser produces — and is what
    # got us 403'd. ``None`` means "drop the header curl would have added".
    client = _client(_Resp(200, {}))
    client.get_json("https://api.investing.com/x", referer="/equities/ubisoft")
    headers = client._session.calls[0]["headers"]
    assert headers["Sec-Fetch-Mode"] == "cors"
    assert headers["Sec-Fetch-Dest"] == "empty"
    assert headers["Sec-Fetch-Site"] == "same-site"   # …investing.com → api.investing.com
    assert headers["Sec-Fetch-User"] is None
    assert headers["Upgrade-Insecure-Requests"] is None


def test_search_posts_are_same_origin():
    client = _client(_Resp(200, {"quotes": []}))
    client.post_json("https://pl.investing.com/search/service/searchTopBar", {"search_text": "x"})
    assert client._session.calls[0]["headers"]["Sec-Fetch-Site"] == "same-origin"


def test_page_fetches_stay_a_plain_navigation():
    # A navigation must not carry a Referer or an Origin: the impersonated
    # profile announces ``Sec-Fetch-Site: none``, and a referred navigation
    # would contradict it. We also leave its Accept alone — theirs is the real
    # browser string, ours would only be a worse approximation.
    client = _client(_Resp(200, text="<html></html>"))
    client.get_html("/equities/ubisoft")
    headers = client._session.calls[0]["headers"]
    assert "Referer" not in headers
    assert "Origin" not in headers
    assert "Accept" not in headers
    assert "Sec-Fetch-Mode" not in headers            # keep the navigation default
    assert "domain-id" not in headers                 # that one is for api.investing.com
    assert headers["Accept-Language"].startswith("pl-PL")


def test_client_form_posts_look_like_the_page_s_own_xhr():
    # Without these the site answers 403 — see _headers().
    client = _client(_Resp(200, {"quotes": []}))
    client.post_json("https://pl.investing.com/search/service/searchTopBar",
                     {"search_text": "ubisoft"})
    headers = client._session.calls[0]["headers"]
    assert headers["X-Requested-With"] == "XMLHttpRequest"
    assert headers["Content-Type"] == "application/x-www-form-urlencoded"
    assert "domain-id" not in headers          # that one is for api.investing.com


def test_client_edition_is_callable_and_falls_back_when_unknown():
    edition = {"value": "pl"}
    client = _client(_Resp(200, {}), _Resp(200, {}), edition=lambda: edition["value"])
    assert client.edition == "pl"
    edition["value"] = "not-an-edition"
    assert client.edition == "pl"


@pytest.mark.parametrize("status", [401, 403, 429, 503])
def test_client_treats_refusals_as_throttling(status):
    client = _client(_Resp(status, headers={"Retry-After": "120"}))
    with pytest.raises(ThrottledError):
        client.get_json("https://api.investing.com/x")
    assert not client.gate.allowed()               # gate closed…
    assert client.gate.retry_after() > 100         # …for the advertised window


def test_client_other_errors_do_not_close_the_gate():
    client = _client(_Resp(404))
    with pytest.raises(ProviderError):
        client.get_json("https://api.investing.com/x")
    assert client.gate.allowed()


def test_client_skips_the_request_entirely_while_backing_off():
    client = _client(_Resp(429), _Resp(200, {"ok": True}))
    with pytest.raises(ThrottledError):
        client.get_json("https://api.investing.com/x")
    with pytest.raises(ThrottledError):
        client.get_json("https://api.investing.com/x")
    assert len(client._session.calls) == 1  # the second attempt never left the process


def test_client_rejects_non_json():
    client = _client(_Resp(200, None, text="<html>"))
    with pytest.raises(ProviderError):
        client.get_json("https://api.investing.com/x")


# -- resolver ---------------------------------------------------------------

_SEARCH_PAYLOAD = {"quotes": [
    {"pairId": 6984, "name": "Ubisoft Entertainment SA", "symbol": "UBIP",
     "exchange": "Paryż", "flag": "France", "link": "/equities/ubisoft",
     "pair_type": "equities", "isCrypto": False},
    {"pairId": 1, "name": "Bitcoin", "symbol": "BTC", "pair_type": "crypto",
     "isCrypto": True, "link": "/crypto/bitcoin"},
    {"pairId": 2, "name": "Some Article", "pair_type": "articles", "link": "/x"},
]}


class _OpenGate:
    def allowed(self):
        return True


class _FakeClient:
    """Stands in for InvestingClient: routes by URL substring."""

    def __init__(self, json_routes=None, html=""):
        self._json = json_routes or {}
        self._html = html
        self.calls = []
        self.gate = _OpenGate()

    def site_url(self, path="/"):
        if path.startswith("http"):
            return path
        return "https://pl.investing.com" + ("/" + path.lstrip("/") if path else "/")

    def _route(self, url):
        for needle, value in self._json.items():
            if needle in url:
                return value() if callable(value) else value
        raise AssertionError("Unexpected URL: %s" % url)

    def get_json(self, url, params=None, referer=None):
        self.calls.append(("GET", url, params))
        return self._route(url)

    def post_json(self, url, data, referer=None):
        self.calls.append(("POST", url, data))
        return self._route(url)

    def get_html(self, url, referer=None):
        self.calls.append(("HTML", url, None))
        return self._html


def test_resolver_search_keeps_only_linkable_listings():
    resolver = InvestingResolver(_FakeClient({"searchTopBar": _SEARCH_PAYLOAD}))
    matches = resolver.search("ubisoft")
    assert [m.pair_id for m in matches] == ["6984"]   # crypto + articles dropped
    assert matches[0].symbol == "UBIP" and matches[0].exchange == "Paryż"


def test_resolver_rejects_empty_reference():
    resolver = InvestingResolver(_FakeClient())
    with pytest.raises(ValidationError):
        resolver.resolve("   ")


def test_resolver_from_url_scrapes_the_page_once():
    html = _page({"instrument": {"price": {
        "instrumentId": "6984", "last": 5.25, "currency": "EUR",
        "long_name": "Ubisoft Entertainment SA"}}})
    client = _FakeClient(html=html)
    link = InvestingResolver(client).resolve("https://pl.investing.com/equities/ubisoft-chart")
    assert link.pair_id == "6984" and link.currency == "EUR"
    assert link.url == "/equities/ubisoft-chart"   # stored edition-agnostically
    assert len(client.calls) == 1


def test_resolver_from_url_uses_cid_when_the_page_hides_the_id():
    client = _FakeClient(html="<html>nothing useful</html>")
    link = InvestingResolver(client).resolve("/equities/ubisoft?cid=948854")
    assert link.pair_id == "948854"


def test_resolver_from_bare_pair_id_verifies_it_returns_data():
    client = _FakeClient({"/historical/chart/": _candles(5.15, 5.28)})
    link = InvestingResolver(client).resolve("6984")
    assert link.pair_id == "6984"
    assert "6984" in client.calls[0][1]


def test_resolver_rejects_a_pair_id_with_no_data():
    client = _FakeClient({"/historical/chart/": {"data": []}})
    with pytest.raises(SymbolNotFoundError):
        InvestingResolver(client).resolve("999999999")


def test_resolver_falls_back_to_search_for_free_text():
    html = _page({"instrument": {"price": {
        "instrumentId": "6984", "last": 5.25, "currency": "EUR", "long_name": "Ubisoft SA"}}})
    client = _FakeClient({"searchTopBar": _SEARCH_PAYLOAD}, html=html)
    link = InvestingResolver(client).resolve("ubisoft")
    assert link.pair_id == "6984"
    assert link.symbol == "UBIP"        # from the search hit
    assert link.currency == "EUR"       # from the page


def test_resolver_free_text_without_matches_raises():
    client = _FakeClient({"searchTopBar": {"quotes": []}})
    with pytest.raises(SymbolNotFoundError):
        InvestingResolver(client).resolve("nothing at all")


# -- price provider ---------------------------------------------------------

class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _provider(client, links, **kwargs):
    clock = kwargs.pop("clock", _Clock())
    kwargs.setdefault("phase_fn", lambda instrument, now: "regular")
    return InvestingPriceProvider(client, links=lambda: links, clock=clock,
                                  monotonic=clock, **kwargs), clock


def test_provider_only_fetches_linked_instruments():
    client = _FakeClient({"/historical/chart/": _candles(5.15, 5.28)})
    provider, _ = _provider(client, {UBI.key(): LINK})
    aapl = Instrument("AAPL", AssetType.STOCK)
    quotes = provider.fetch([UBI, aapl])
    assert [q.instrument.symbol for q in quotes] == ["UBI.PA"]  # AAPL left to Yahoo
    assert len(client.calls) == 1


def test_provider_does_nothing_without_links():
    client = _FakeClient()
    provider, _ = _provider(client, {})
    assert provider.fetch([UBI]) == []
    assert client.calls == []


def test_provider_reuses_the_cache_inside_the_refresh_window():
    client = _FakeClient({"/historical/chart/": _candles(5.15, 5.28)})
    provider, clock = _provider(client, {UBI.key(): LINK}, min_interval_sec=15.0)
    provider.fetch([UBI])
    clock.t += 5
    provider.fetch([UBI])
    assert len(client.calls) == 1     # too soon to ask again
    clock.t += 20
    provider.fetch([UBI])
    assert len(client.calls) == 2


def test_provider_polls_a_closed_market_far_less_often():
    client = _FakeClient({"/historical/chart/": _candles(5.15, 5.28)})
    provider, clock = _provider(client, {UBI.key(): LINK}, min_interval_sec=15.0,
                                closed_interval_sec=300.0,
                                phase_fn=lambda instrument, now: "closed")
    provider.fetch([UBI])
    clock.t += 100
    provider.fetch([UBI])
    assert len(client.calls) == 1     # nothing can print while the exchange is shut
    clock.t += 250
    provider.fetch([UBI])
    assert len(client.calls) == 2


def test_provider_serves_a_recent_cached_quote_when_a_fetch_fails():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            return _candles(5.15, 5.28)
        raise ProviderError("boom")

    client = _FakeClient({"/historical/chart/": flaky})
    provider, clock = _provider(client, {UBI.key(): LINK}, min_interval_sec=10.0)
    provider.fetch([UBI])
    clock.t += 15
    quotes = provider.fetch([UBI])
    assert quotes and quotes[0].price == pytest.approx(5.28)


def test_provider_hands_the_instrument_back_once_the_cache_goes_stale():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            return _candles(5.15, 5.28)
        raise ProviderError("boom")

    client = _FakeClient({"/historical/chart/": flaky})
    provider, clock = _provider(client, {UBI.key(): LINK}, min_interval_sec=10.0)
    provider.fetch([UBI])
    clock.t += 500                    # way past 4x the refresh interval
    # Dropping it is what lets the composite fall through to Yahoo instead of
    # showing a frozen price for ever.
    assert provider.fetch([UBI]) == []


def test_provider_mutes_a_link_that_keeps_failing():
    def boom():
        raise ProviderError("nope")

    client = _FakeClient({"/historical/chart/": boom})
    provider, clock = _provider(client, {UBI.key(): LINK}, min_interval_sec=1.0,
                                mute_after_failures=2, mute_sec=100.0)
    for _ in range(4):
        clock.t += 2
        provider.fetch([UBI])
    assert len(client.calls) == 2     # stopped asking after the mute kicked in
    clock.t += 200
    provider.fetch([UBI])
    assert len(client.calls) == 3     # and resumed once it expired


def test_provider_stops_the_cycle_when_throttled():
    def throttled():
        raise ThrottledError()

    client = _FakeClient({"/historical/chart/": throttled})
    other = Instrument("SAN.PA", AssetType.STOCK)
    links = {UBI.key(): LINK, other.key(): InvestingLink(pair_id="7000")}
    provider, _ = _provider(client, links)
    assert provider.fetch([UBI, other]) == []
    assert len(client.calls) == 1     # the second symbol was not even attempted


def test_provider_ignores_crypto():
    client = _FakeClient()
    btc = Instrument("BTC", AssetType.CRYPTO)
    provider, _ = _provider(client, {btc.key(): LINK})
    assert provider.fetch([btc]) == []
    assert client.calls == []


# -- settings integration ---------------------------------------------------

def test_disabled_setting_is_honoured_through_the_service_map():
    from stock_tracker.services.investing_service import InvestingLinkService

    class _Settings:
        def __init__(self, settings):
            self._settings = settings

        def get(self):
            return self._settings

    enabled = AppSettings(investing_map={UBI.key(): LINK}).clamped()
    service = InvestingLinkService(None, _Settings(enabled), None)
    assert set(service.links()) == {UBI.key()}

    off = AppSettings(investing_enabled=False, investing_map={UBI.key(): LINK}).clamped()
    service = InvestingLinkService(None, _Settings(off), None)
    assert service.links() == {}


def test_settings_drop_malformed_links_instead_of_crashing():
    settings = AppSettings(investing_map={
        "stock:UBI.PA": {"pair_id": "6984", "currency": "EUR"},
        "stock:BAD": {"pair_id": "not-a-number"},
        "stock:WORSE": "just a string",
        7: {"pair_id": "1"},
    }).clamped()
    assert set(settings.investing_map) == {"stock:UBI.PA"}
    assert settings.investing_map["stock:UBI.PA"].currency == "EUR"


def test_settings_map_is_copied_out_of_the_service():
    from stock_tracker.services.settings_service import SettingsService

    class _Store:
        def save_settings(self, settings):
            pass

    service = SettingsService(_Store(), AppSettings(investing_map={UBI.key(): LINK}))
    snapshot = service.get()
    snapshot.investing_map.clear()
    assert set(service.get().investing_map) == {UBI.key()}
