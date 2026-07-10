from datetime import datetime
from zoneinfo import ZoneInfo

from stock_tracker.domain import markets as M
from stock_tracker.domain.models import AssetType, Instrument


def at(tz, y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=ZoneInfo(tz))


# 2026-07-10 is a Friday; 2026-07-11 a Saturday.
NY = "America/New_York"
PARIS = "Europe/Paris"


# -- phase ------------------------------------------------------------------
def test_us_phases():
    assert M.US.phase(at(NY, 2026, 7, 10, 10, 0)) == "regular"
    assert M.US.phase(at(NY, 2026, 7, 10, 5, 0)) == "pre"
    assert M.US.phase(at(NY, 2026, 7, 10, 18, 0)) == "post"
    assert M.US.phase(at(NY, 2026, 7, 10, 21, 0)) == "closed"
    assert M.US.phase(at(NY, 2026, 7, 11, 12, 0)) == "closed"  # Saturday


def test_euronext_phases():
    assert M.EURONEXT.phase(at(PARIS, 2026, 7, 10, 10, 0)) == "regular"
    assert M.EURONEXT.phase(at(PARIS, 2026, 7, 10, 8, 0)) == "closed"   # before 09:00
    assert M.EURONEXT.phase(at(PARIS, 2026, 7, 10, 18, 0)) == "closed"  # after 17:30


# -- visibility (session mode, 30-min buffer, like the user asked) ----------
def test_us_session_visibility_with_buffer():
    v = lambda t: M.US.is_visible(t, "session", 30)
    assert v(at(NY, 2026, 7, 10, 9, 5)) is True      # 25 min before open → within buffer
    assert v(at(NY, 2026, 7, 10, 8, 45)) is False    # 45 min before open → hidden
    assert v(at(NY, 2026, 7, 10, 16, 20)) is True     # within 30 min after close
    assert v(at(NY, 2026, 7, 10, 16, 45)) is False    # 45 min after close → hidden
    assert v(at(NY, 2026, 7, 11, 12, 0)) is False      # weekend


def test_euronext_session_visibility_matches_30_30():
    v = lambda t: M.EURONEXT.is_visible(t, "session", 30)
    assert v(at(PARIS, 2026, 7, 10, 8, 40)) is True    # 20 min before 09:00 open
    assert v(at(PARIS, 2026, 7, 10, 8, 20)) is False   # 40 min before → hidden
    assert v(at(PARIS, 2026, 7, 10, 17, 55)) is True   # 25 min after 17:30 close
    assert v(at(PARIS, 2026, 7, 10, 18, 15)) is False  # 45 min after → hidden


def test_always_and_extended_modes():
    assert M.US.is_visible(at(NY, 2026, 7, 10, 3, 0), "always", 30) is True
    # extended = pre/post hours (US 04:00–20:00)
    assert M.US.is_visible(at(NY, 2026, 7, 10, 5, 0), "extended", 0) is True   # pre-market
    assert M.US.is_visible(at(NY, 2026, 7, 10, 21, 0), "extended", 0) is False


# -- market resolution ------------------------------------------------------
def test_market_for_by_suffix():
    assert M.market_for(Instrument("UBI.PA", AssetType.STOCK)) is M.EURONEXT
    assert M.market_for(Instrument("VOD.L", AssetType.STOCK)) is M.LONDON
    assert M.market_for(Instrument("SAP.DE", AssetType.STOCK)) is M.XETRA
    assert M.market_for(Instrument("AAPL", AssetType.STOCK)) is M.US
    assert M.market_for(Instrument("XYZ.ZZ", AssetType.STOCK)) is None  # unknown → always show
    assert M.market_for(Instrument("BTC", AssetType.CRYPTO)) is None    # crypto → always show


def test_crypto_and_unknown_always_visible():
    btc = Instrument("BTC", AssetType.CRYPTO)
    assert M.instrument_visible(btc, at(NY, 2026, 7, 11, 3, 0), "session", 30) is True
    assert M.instrument_phase(btc, at(NY, 2026, 7, 11, 3, 0)) == "open"


def test_ubisoft_hidden_when_paris_closed():
    ubi = Instrument("UBI.PA", AssetType.STOCK)
    # Friday 22:00 Paris → market closed → hidden under session filter.
    assert M.instrument_visible(ubi, at(PARIS, 2026, 7, 10, 22, 0), "session", 30) is False
    # Friday 11:00 Paris → open → visible.
    assert M.instrument_visible(ubi, at(PARIS, 2026, 7, 10, 11, 0), "session", 30) is True
