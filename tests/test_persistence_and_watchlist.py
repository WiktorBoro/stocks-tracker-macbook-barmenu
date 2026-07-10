import pytest

from stock_tracker.domain.errors import DuplicateInstrumentError
from stock_tracker.domain.models import AppSettings, AssetType, DisplayMode, Instrument
from stock_tracker.persistence.config_store import ConfigStore
from stock_tracker.services.watchlist_service import WatchlistService


def test_config_store_round_trip(tmp_path):
    path = tmp_path / "config.json"
    store = ConfigStore(path)
    store.load()  # no file yet -> defaults loaded into memory (not written)

    watchlist = [
        Instrument("AAPL", AssetType.STOCK, display_name="Apple Inc."),
        Instrument("btc", AssetType.CRYPTO, quote_currency="usdt", display_name="Bitcoin"),
    ]
    store.save_watchlist(watchlist)
    store.save_settings(AppSettings(
        display_mode=DisplayMode.TICKER, refresh_interval_sec=7, finnhub_api_key="key-abc",
        market_filter="session", market_buffer_min=15))

    reloaded = ConfigStore(path).load()
    assert [i.symbol for i in reloaded.watchlist] == ["AAPL", "BTC"]
    assert reloaded.watchlist[1].quote_currency == "USDT"  # normalised uppercase
    assert reloaded.settings.display_mode is DisplayMode.TICKER
    assert reloaded.settings.refresh_interval_sec == 7
    assert reloaded.settings.finnhub_api_key == "key-abc"  # persisted round-trip
    assert reloaded.settings.market_filter == "session"
    assert reloaded.settings.market_buffer_min == 15


def test_fun_settings_round_trip_and_theme_clamp(tmp_path):
    from stock_tracker.domain.models import AppSettings as S
    path = tmp_path / "config.json"
    store = ConfigStore(path)
    store.load()
    store.save_settings(S(emoji_reactions=True, price_odometer=True, market_vibe=True, theme="matrix"))
    reloaded = ConfigStore(path).load().settings
    assert reloaded.emoji_reactions is True
    assert reloaded.price_odometer is True
    assert reloaded.market_vibe is True
    assert reloaded.theme == "matrix"
    # unknown theme falls back to system
    assert S(theme="bogus").clamped().theme == "system"


def test_batch_size_round_trips_and_clamps(tmp_path):
    from stock_tracker.domain.models import AppSettings as S, DisplayMode as DM
    path = tmp_path / "config.json"
    store = ConfigStore(path)
    store.load()
    store.save_settings(S(display_mode=DM.BATCH, batch_size=4))
    reloaded = ConfigStore(path).load()
    assert reloaded.settings.display_mode is DM.BATCH
    assert reloaded.settings.batch_size == 4
    assert S(batch_size=99).clamped().batch_size == 8   # clamped to max
    assert S(batch_size=0).clamped().batch_size == 1    # clamped to min


def test_stock_refresh_interval_round_trips(tmp_path):
    from stock_tracker.domain.models import AppSettings as S
    path = tmp_path / "config.json"
    store = ConfigStore(path)
    store.load()
    store.save_settings(S(stock_refresh_interval_sec=45))
    assert ConfigStore(path).load().settings.stock_refresh_interval_sec == 45
    # clamped into range
    assert S(stock_refresh_interval_sec=1).clamped().stock_refresh_interval_sec == 5.0


def test_settings_invalid_market_filter_falls_back(tmp_path):
    from stock_tracker.domain.models import AppSettings as S
    assert S(market_filter="bogus").clamped().market_filter == "always"
    assert S(market_filter="session").clamped().market_filter == "session"


def test_config_store_defaults_when_missing(tmp_path):
    snap = ConfigStore(tmp_path / "nope.json").load()
    assert len(snap.watchlist) >= 1
    assert snap.settings.primary_key is not None


def test_settings_clamped_on_load(tmp_path):
    path = tmp_path / "config.json"
    store = ConfigStore(path)
    store.load()
    store.save_settings(AppSettings(refresh_interval_sec=0.1, rotate_interval_sec=999))
    reloaded = ConfigStore(path).load()
    assert reloaded.settings.refresh_interval_sec >= 3.0     # clamped up
    assert reloaded.settings.rotate_interval_sec <= 60.0     # clamped down


def test_watchlist_add_dedupe_remove_reorder(tmp_path):
    store = ConfigStore(tmp_path / "config.json")
    store.load()
    changes = []
    svc = WatchlistService(store, initial=[], on_change=lambda: changes.append(1))

    a = svc.add(Instrument("AAPL", AssetType.STOCK))
    b = svc.add(Instrument("MSFT", AssetType.STOCK))
    assert [i.symbol for i in svc.list()] == ["AAPL", "MSFT"]

    with pytest.raises(DuplicateInstrumentError):
        svc.add(Instrument("aapl", AssetType.STOCK))  # same key, different case

    svc.reorder([b.key(), a.key()])
    assert [i.symbol for i in svc.list()] == ["MSFT", "AAPL"]

    assert svc.remove(a.key()) is True
    assert [i.symbol for i in svc.list()] == ["MSFT"]
    assert svc.remove("stock:GHOST") is False
    assert changes  # on_change fired
