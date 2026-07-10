"""Provider parsing tests using canned API payloads (no network)."""
import pytest

from stock_tracker.domain.errors import ProviderError, SymbolNotFoundError, ThrottledError
from stock_tracker.domain.models import AssetType, Instrument
from stock_tracker.providers.binance import BinanceProvider, BinanceSearchProvider
from stock_tracker.providers.yahoo import YahooFinanceProvider, YahooSearchProvider


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.ok = 200 <= status < 300

    def json(self):
        return self._payload

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    """Routes GET calls to a handler keyed by URL substring."""

    def __init__(self, routes):
        self._routes = routes
        self.headers = {}

    def get(self, url, params=None, timeout=None):
        for needle, handler in self._routes.items():
            if needle in url:
                return handler(url, params or {})
        raise AssertionError(f"Unexpected URL: {url}")


# -- Yahoo ------------------------------------------------------------------
class _FakeGate:
    def __init__(self, allow=True):
        self.allow = allow

    def allowed(self):
        return self.allow

    def note_success(self):
        pass

    def note_throttled(self, *args):
        pass


class FakeYahooClient:
    """Stands in for YahooClient; routes get_json by URL substring to a handler."""

    def __init__(self, routes, allow=True):
        self.routes = routes  # list of (url_substring, handler(params) -> dict | raises)
        self.gate = _FakeGate(allow)
        self.calls = []

    def get_json(self, url, params, need_crumb=False):
        if not self.gate.allowed():
            raise ThrottledError()
        self.calls.append((url, dict(params), need_crumb))
        for needle, handler in self.routes:
            if needle in url:
                return handler(params)
        raise AssertionError(f"Unexpected URL: {url}")


def _v7(result):
    return {"quoteResponse": {"result": result, "error": None}}


def test_yahoo_v7_batch_parses_change_percent():
    client = FakeYahooClient([("/v7/finance/quote", lambda p: _v7([
        {"symbol": "AAPL", "regularMarketPrice": 313.39,
         "regularMarketChangePercent": 0.8787, "currency": "USD", "shortName": "Apple Inc."},
    ]))])
    provider = YahooFinanceProvider(client=client)
    quotes = provider.fetch([Instrument("AAPL", AssetType.STOCK)])
    assert len(quotes) == 1
    assert quotes[0].price == pytest.approx(313.39)
    assert quotes[0].change_percent == pytest.approx(0.8787)
    assert quotes[0].currency == "USD"
    assert quotes[0].source == "yahoo"


def test_yahoo_falls_back_to_chart_when_v7_errors():
    def v7_boom(_p):
        raise ProviderError("v7 unavailable")

    chart = {"chart": {"result": [{"meta": {
        "symbol": "AAPL", "currency": "USD",
        "regularMarketPrice": 100.0, "chartPreviousClose": 95.0}}]}}
    client = FakeYahooClient([("/v7/finance/quote", v7_boom),
                              ("/v8/finance/chart/", lambda p: chart)])
    provider = YahooFinanceProvider(client=client)
    quotes = provider.fetch([Instrument("AAPL", AssetType.STOCK)])
    assert len(quotes) == 1
    assert quotes[0].change_percent == pytest.approx((100.0 - 95.0) / 95.0 * 100)


def test_yahoo_price_throttled_returns_empty():
    provider = YahooFinanceProvider(client=FakeYahooClient([], allow=False))
    assert provider.fetch([Instrument("AAPL", AssetType.STOCK)]) == []


_YAHOO_SEARCH = {
    "quotes": [
        {"symbol": "AAPL", "shortname": "Apple Inc.", "quoteType": "EQUITY", "exchDisp": "NASDAQ"},
        {"symbol": "APLE", "shortname": "Apple Hospitality", "quoteType": "EQUITY", "exchDisp": "NYSE"},
        {"symbol": "X", "quoteType": "NEWS"},
    ]
}


def test_yahoo_search_filters_types():
    client = FakeYahooClient([("/v1/finance/search", lambda p: _YAHOO_SEARCH)])
    provider = YahooSearchProvider(client=client)
    results = provider.search("apple")
    assert [r.symbol for r in results] == ["AAPL", "APLE"]  # NEWS filtered out


def test_yahoo_search_symbol_fallback_to_direct_quote():
    # Search index returns nothing; a ticker-shaped query falls back to a quote.
    client = FakeYahooClient([
        ("/v1/finance/search", lambda p: {"quotes": []}),
        ("/v7/finance/quote", lambda p: _v7([{"symbol": "UUUU", "shortName": "Energy Fuels Inc."}])),
    ])
    provider = YahooSearchProvider(client=client)
    results = provider.search("UUUU")
    assert len(results) == 1
    assert results[0].symbol == "UUUU" and "Energy Fuels" in results[0].name


def test_yahoo_validate_uses_direct_lookup():
    client = FakeYahooClient([
        ("/v1/finance/search", lambda p: {"quotes": []}),
        ("/v7/finance/quote", lambda p: _v7([{"symbol": "CCJ", "shortName": "Cameco"}])),
    ])
    provider = YahooSearchProvider(client=client)
    assert provider.validate("CCJ").symbol == "CCJ"


def test_yahoo_validate_throttled_raises_provider_error():
    provider = YahooSearchProvider(client=FakeYahooClient([], allow=False))
    with pytest.raises(ProviderError):
        provider.validate("AAPL")


def test_yahoo_search_throttled_returns_empty():
    provider = YahooSearchProvider(client=FakeYahooClient([], allow=False))
    assert provider.search("apple") == []


# -- _quote_from_v7 extended-hours change (regression for the null-change bug) --
from stock_tracker.providers.yahoo import _quote_from_v7, YahooClient, _QUOTE_URL  # noqa: E402


def test_v7_post_market_null_change_recomputes_vs_todays_close():
    # postMarketChangePercent present-but-null must NOT be treated as the value,
    # and the recompute must use today's regular close (148), not prev close (145).
    row = {"symbol": "AAPL", "marketState": "POST", "regularMarketPrice": 148.0,
           "regularMarketChangePercent": 2.0, "postMarketPrice": 150.0,
           "postMarketChangePercent": None, "regularMarketPreviousClose": 145.0, "currency": "USD"}
    q = _quote_from_v7(row, Instrument("AAPL", AssetType.STOCK), now=0.0)
    assert q.price == pytest.approx(150.0)
    assert q.change_percent == pytest.approx((150.0 - 148.0) / 148.0 * 100)  # +1.35%, not +3.45%


def test_v7_pre_market_uses_explicit_change_when_present():
    row = {"symbol": "AAPL", "marketState": "PRE", "regularMarketPrice": 148.0,
           "regularMarketChangePercent": 2.0, "preMarketPrice": 147.0,
           "preMarketChangePercent": -0.68, "currency": "USD"}
    q = _quote_from_v7(row, Instrument("AAPL", AssetType.STOCK), now=0.0)
    assert q.price == pytest.approx(147.0)
    assert q.change_percent == pytest.approx(-0.68)


# -- YahooClient crumb-expiry retry (regression for the 401 fall-through bug) ---
class _Resp:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code = status
        self._payload = payload
        self.text = text
        self.ok = 200 <= status < 300
        self.headers = {}

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class _FakeSession:
    def __init__(self, quote_responses, crumb="crumb123"):
        self.headers = {}
        self._crumb = crumb
        self._quote = list(quote_responses)
        self.quote_calls = 0

    def get(self, url, params=None, timeout=None):
        if "getcrumb" in url:
            return _Resp(200, text=self._crumb)
        if "fc.yahoo.com" in url:
            return _Resp(200, text="")
        if "/v7/finance/quote" in url:
            self.quote_calls += 1
            return self._quote.pop(0) if self._quote else _Resp(200, {"quoteResponse": {"result": []}})
        return _Resp(200, {})


def test_yahoo_client_retries_once_on_expired_crumb():
    err = _Resp(401, {"quoteResponse": {"result": None, "error": {"code": "Unauthorized"}}})
    ok = _Resp(200, {"quoteResponse": {"result": [{"symbol": "AAPL"}]}})
    sess = _FakeSession([err, ok])
    client = YahooClient(session=sess)
    data = client.get_json(_QUOTE_URL, {"symbols": "AAPL"}, need_crumb=True)
    assert data["quoteResponse"]["result"][0]["symbol"] == "AAPL"
    assert sess.quote_calls == 2          # retried once with a fresh crumb
    assert client.gate.allowed()          # success noted


def test_yahoo_client_persistent_auth_failure_raises():
    err = _Resp(401, {"quoteResponse": {"result": None, "error": {}}})
    client = YahooClient(session=_FakeSession([err, err]))
    with pytest.raises(ProviderError):
        client.get_json(_QUOTE_URL, {"symbols": "AAPL"}, need_crumb=True)


def test_yahoo_client_non_ok_raises_and_keeps_backoff():
    client = YahooClient(session=_FakeSession([_Resp(500, {"err": 1})]))
    with pytest.raises(ProviderError):
        client.get_json(_QUOTE_URL, {"symbols": "X"}, need_crumb=False)


# -- Binance ----------------------------------------------------------------
_BINANCE_TICKER = [
    {"symbol": "BTCUSDT", "lastPrice": "62778.50000000", "priceChangePercent": "1.547"},
    {"symbol": "ETHUSDT", "lastPrice": "1745.23000000", "priceChangePercent": "0.584"},
]


def test_binance_fetch_batch_parses():
    session = FakeSession({"/api/v3/ticker/24hr": lambda u, p: FakeResponse(_BINANCE_TICKER)})
    provider = BinanceProvider(session=session)
    btc = Instrument("BTC", AssetType.CRYPTO, quote_currency="USDT")
    eth = Instrument("ETH", AssetType.CRYPTO, quote_currency="USDT")
    quotes = {q.instrument.symbol: q for q in provider.fetch([btc, eth])}
    assert quotes["BTC"].price == pytest.approx(62778.5)
    assert quotes["BTC"].change_percent == pytest.approx(1.547)
    assert quotes["ETH"].currency == "USDT"
    assert quotes["BTC"].source == "binance"


_EXCHANGE_INFO = {
    "symbols": [
        {"symbol": "BTCUSDT", "status": "TRADING", "baseAsset": "BTC", "quoteAsset": "USDT"},
        {"symbol": "ETHUSDT", "status": "TRADING", "baseAsset": "ETH", "quoteAsset": "USDT"},
        {"symbol": "BTCEUR", "status": "TRADING", "baseAsset": "BTC", "quoteAsset": "EUR"},
        {"symbol": "OLDCOIN", "status": "BREAK", "baseAsset": "OLD", "quoteAsset": "USDT"},
    ]
}


def test_binance_search_and_validate():
    session = FakeSession({"/api/v3/exchangeInfo": lambda u, p: FakeResponse(_EXCHANGE_INFO)})
    provider = BinanceSearchProvider(session=session)
    results = provider.search("BT")
    assert results and results[0].symbol == "BTC"
    resolved = provider.validate("ETH", "USDT")
    assert resolved.symbol == "ETH" and resolved.quote_currency == "USDT"
    with pytest.raises(SymbolNotFoundError):
        provider.validate("DOGE")  # not in exchange info
    with pytest.raises(SymbolNotFoundError):
        provider.validate("OLD")   # not TRADING -> excluded
