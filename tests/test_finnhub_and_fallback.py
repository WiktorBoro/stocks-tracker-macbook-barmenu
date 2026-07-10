import pytest

from stock_tracker.domain.errors import ProviderError, SymbolNotFoundError
from stock_tracker.domain.models import AssetType, Instrument, Quote, SearchResult
from stock_tracker.providers.base import InstrumentSearchProvider, PriceProvider
from stock_tracker.providers.fallback import FallbackPriceProvider, FallbackSearchProvider
from stock_tracker.providers.finnhub import FinnhubProvider, FinnhubSearchProvider


# -- Finnhub ----------------------------------------------------------------
class FakeFinnhubClient:
    def __init__(self, routes, configured=True):
        self.routes = routes
        self._configured = configured

    @property
    def configured(self):
        return self._configured

    def get_json(self, url, params):
        for needle, handler in self.routes:
            if needle in url:
                return handler(params)
        raise AssertionError(f"no route for {url}")


def test_finnhub_quote_parses_daily_percent():
    client = FakeFinnhubClient([("/quote", lambda p: {"c": 100.0, "d": 2.0, "dp": 2.04, "pc": 98.0})])
    provider = FinnhubProvider(client=client)
    quotes = provider.fetch([Instrument("AAPL", AssetType.STOCK)])
    assert len(quotes) == 1
    assert quotes[0].price == pytest.approx(100.0)
    assert quotes[0].change_percent == pytest.approx(2.04)
    assert quotes[0].source == "finnhub"


def test_finnhub_unknown_symbol_zeros_dropped():
    client = FakeFinnhubClient([("/quote", lambda p: {"c": 0, "pc": 0, "d": 0, "dp": 0})])
    provider = FinnhubProvider(client=client)
    assert provider.fetch([Instrument("NOPE", AssetType.STOCK)]) == []


def test_finnhub_inactive_without_key():
    client = FakeFinnhubClient([], configured=False)
    provider = FinnhubProvider(client=client)
    assert provider.fetch([Instrument("AAPL", AssetType.STOCK)]) == []


def test_finnhub_search_maps_and_skips_dotted():
    client = FakeFinnhubClient([("/search", lambda p: {"result": [
        {"symbol": "CCJ", "description": "CAMECO CORP", "type": "Common Stock"},
        {"symbol": "CCJ.TO", "description": "Cameco Toronto", "type": "Common Stock"},
    ]})])
    provider = FinnhubSearchProvider(client=client)
    results = provider.search("cameco")
    assert [r.symbol for r in results] == ["CCJ"]  # dotted foreign symbol skipped
    assert results[0].name == "CAMECO CORP"


def test_finnhub_search_inactive_without_key():
    provider = FinnhubSearchProvider(client=FakeFinnhubClient([], configured=False))
    assert provider.search("cameco") == []


# -- Fallback composites ----------------------------------------------------
class StubPrice(PriceProvider):
    asset_type = AssetType.STOCK

    def __init__(self, prices, fail=False):
        self._prices = prices
        self._fail = fail

    def fetch(self, instruments):
        if self._fail:
            raise ProviderError("boom")
        return [
            Quote(ins, self._prices[ins.symbol], 1.0, "USD", 0.0)
            for ins in instruments if ins.symbol in self._prices
        ]


def test_fallback_price_fills_gaps_from_secondary():
    fb = FallbackPriceProvider([StubPrice({"AAPL": 100.0}), StubPrice({"MSFT": 200.0})])
    quotes = {q.instrument.symbol: q.price for q in fb.fetch(
        [Instrument("AAPL", AssetType.STOCK), Instrument("MSFT", AssetType.STOCK)])}
    assert quotes == {"AAPL": 100.0, "MSFT": 200.0}


def test_fallback_price_uses_secondary_when_primary_throttles():
    fb = FallbackPriceProvider([StubPrice({}, fail=True), StubPrice({"AAPL": 100.0})])
    quotes = fb.fetch([Instrument("AAPL", AssetType.STOCK)])
    assert len(quotes) == 1 and quotes[0].price == 100.0


class StubSearch(InstrumentSearchProvider):
    asset_type = AssetType.STOCK

    def __init__(self, results=None, valid=None, error=None):
        self._results = results or []
        self._valid = valid
        self._error = error

    def search(self, query, limit=8):
        return list(self._results)

    def validate(self, symbol, quote_currency=""):
        if self._error is not None:
            raise self._error
        if self._valid is not None:
            return self._valid
        raise SymbolNotFoundError(symbol)


def test_fallback_search_uses_secondary_when_primary_empty():
    primary = StubSearch(results=[])
    secondary = StubSearch(results=[SearchResult("CCJ", "Cameco", AssetType.STOCK)])
    fb = FallbackSearchProvider([primary, secondary])
    assert [r.symbol for r in fb.search("cameco")] == ["CCJ"]


def test_fallback_validate_falls_through_to_secondary():
    primary = StubSearch(error=ProviderError("Yahoo busy"))
    secondary = StubSearch(valid=SearchResult("CCJ", "Cameco", AssetType.STOCK))
    fb = FallbackSearchProvider([primary, secondary])
    assert fb.validate("CCJ").symbol == "CCJ"


def test_fallback_validate_prefers_busy_error_over_not_found():
    primary = StubSearch(error=ProviderError("Yahoo is rate-limiting"))
    secondary = StubSearch(error=SymbolNotFoundError("CCJ"))  # e.g. Finnhub no key
    fb = FallbackSearchProvider([primary, secondary])
    with pytest.raises(ProviderError):
        fb.validate("CCJ")
