from stock_tracker.domain.models import AssetType, Instrument, Quote
from stock_tracker.services.poller import split_batch
from stock_tracker.services.price_service import PriceService
from stock_tracker.services.quote_store import QuoteStore

BTC = Instrument("BTC", AssetType.CRYPTO, quote_currency="USDT")
AAPL = Instrument("AAPL", AssetType.STOCK)


def _syms(instruments):
    return sorted(i.symbol for i in instruments)


def test_split_batch_first_cycle_includes_stocks():
    batch, did = split_batch([BTC, AAPL], now=0.0, last_stock=0.0, stock_interval=20.0, force=True)
    assert _syms(batch) == ["AAPL", "BTC"] and did is True


def test_split_batch_crypto_only_between_stock_intervals():
    # 5s since last stock fetch, interval 20s, not forced → crypto only.
    batch, did = split_batch([BTC, AAPL], now=5.0, last_stock=0.0, stock_interval=20.0, force=False)
    assert _syms(batch) == ["BTC"] and did is False


def test_split_batch_stocks_due_after_interval():
    batch, did = split_batch([BTC, AAPL], now=25.0, last_stock=0.0, stock_interval=20.0, force=False)
    assert _syms(batch) == ["AAPL", "BTC"] and did is True


def test_split_batch_only_stocks_not_due_is_empty():
    batch, did = split_batch([AAPL], now=5.0, last_stock=0.0, stock_interval=20.0, force=False)
    assert batch == [] and did is False


# -- PriceService.refresh(retain=...) preserves the other group -------------
class FakeRegistry:
    def fetch_all(self, instruments):
        now = 123.0
        return [Quote(i, 1.0, 0.0, "USD", now, source="test") for i in instruments]


def test_refresh_subset_with_retain_keeps_other_group():
    store = QuoteStore()
    svc = PriceService(FakeRegistry(), store)
    # Seed both.
    svc.refresh([BTC, AAPL])
    assert set(store.snapshot()) == {BTC.key(), AAPL.key()}
    # Refresh crypto only but retain the full watchlist → stock quote kept.
    svc.refresh([BTC], retain={BTC.key(), AAPL.key()})
    assert set(store.snapshot()) == {BTC.key(), AAPL.key()}
    # Refresh crypto only, retain crypto only → stock pruned.
    svc.refresh([BTC], retain={BTC.key()})
    assert set(store.snapshot()) == {BTC.key()}
