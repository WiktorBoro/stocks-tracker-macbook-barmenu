import pytest

from stock_tracker.domain.errors import DuplicateInstrumentError, SymbolNotFoundError
from stock_tracker.domain.models import AppSettings, AssetType, SearchResult
from stock_tracker.persistence.config_store import ConfigStore
from stock_tracker.services.facade import AppFacade
from stock_tracker.services.notifier import ChangeNotifier
from stock_tracker.services.quote_store import QuoteStore
from stock_tracker.services.settings_service import SettingsService
from stock_tracker.services.watchlist_service import WatchlistService


class FakeSearch:
    """Stands in for SearchRegistry."""

    def search(self, query, asset_type, limit=8):
        return [SearchResult(query.upper(), query.upper(), asset_type)]

    def validate(self, symbol, asset_type, quote_currency=""):
        symbol = symbol.upper()
        if symbol == "BADSYM":
            raise SymbolNotFoundError(symbol)
        if asset_type is AssetType.CRYPTO:
            return SearchResult(symbol, symbol, asset_type, "Binance", quote_currency or "USDT")
        return SearchResult(symbol, f"{symbol} Corp", asset_type, "NASDAQ")


class FakePoller:
    def __init__(self):
        self.refreshes = 0

    def request_refresh(self):
        self.refreshes += 1


def build_facade(tmp_path):
    store = ConfigStore(tmp_path / "config.json")
    store.load()
    notifier = ChangeNotifier()
    watchlist = WatchlistService(store, initial=[], on_change=notifier.bump)
    settings = SettingsService(store, AppSettings(), on_change=notifier.bump)
    poller = FakePoller()
    facade = AppFacade(watchlist, settings, QuoteStore(), FakeSearch(), poller, notifier)
    return facade, poller


def test_add_sets_first_as_primary(tmp_path):
    facade, poller = build_facade(tmp_path)
    facade.add_instrument("aapl", "stock")
    state = facade.state()
    assert len(state["watchlist"]) == 1
    row = state["watchlist"][0]
    assert row["symbol"] == "AAPL"
    assert row["is_primary"] is True
    assert row["display_name"] == "AAPL Corp"
    assert poller.refreshes == 1


def test_add_crypto_uses_quote_currency(tmp_path):
    facade, _ = build_facade(tmp_path)
    facade.add_instrument("btc", "crypto")
    row = facade.state()["watchlist"][0]
    assert row["asset_type"] == "crypto"
    assert row["quote_currency"] == "USDT"
    assert row["key"] == "crypto:BTC:USDT"


def test_add_duplicate_raises(tmp_path):
    facade, _ = build_facade(tmp_path)
    facade.add_instrument("aapl", "stock")
    with pytest.raises(DuplicateInstrumentError):
        facade.add_instrument("AAPL", "stock")


def test_add_invalid_symbol_raises(tmp_path):
    facade, _ = build_facade(tmp_path)
    with pytest.raises(SymbolNotFoundError):
        facade.add_instrument("badsym", "stock")


def test_remove_primary_reassigns(tmp_path):
    facade, _ = build_facade(tmp_path)
    facade.add_instrument("aapl", "stock")
    facade.add_instrument("msft", "stock")
    key_a = facade.state()["watchlist"][0]["key"]
    facade.remove_instrument(key_a)
    state = facade.state()
    assert len(state["watchlist"]) == 1
    assert state["watchlist"][0]["symbol"] == "MSFT"
    assert state["watchlist"][0]["is_primary"] is True  # primary moved to remaining


def test_update_settings_display_mode(tmp_path):
    facade, _ = build_facade(tmp_path)
    result = facade.update_settings(display_mode="ticker")
    assert result["display_mode"] == "ticker"


def test_finnhub_key_masked_in_state(tmp_path):
    facade, _ = build_facade(tmp_path)
    assert facade.state()["settings"]["finnhub_configured"] is False
    facade.update_settings(finnhub_api_key="secret-123")
    s = facade.state()["settings"]
    assert s["finnhub_configured"] is True
    assert "finnhub_api_key" not in s  # secret never echoed back
