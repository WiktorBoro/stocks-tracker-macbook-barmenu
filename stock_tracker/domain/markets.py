"""Stock-exchange trading hours, for the menu-bar "market hours" filter.

Fully offline and DST-correct (via :mod:`zoneinfo`). The market for an
instrument is inferred from its Yahoo symbol suffix (``UBI.PA`` → Euronext
Paris, ``VOD.L`` → London, no suffix → US). Crypto and unrecognised markets are
treated as always open.

Note: public/bank holidays are not modelled — on a holiday a stock may still be
shown with its last (stale) price. Regular weekly hours and DST are handled.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time
from typing import Optional, Tuple
from zoneinfo import ZoneInfo

from .models import AssetType, Instrument


@dataclass(frozen=True)
class Market:
    key: str
    tz: str
    open: time
    close: time
    pre_open: Optional[time] = None
    post_close: Optional[time] = None
    weekdays: Tuple[int, ...] = (0, 1, 2, 3, 4)  # Mon–Fri

    def _local(self, now: datetime) -> datetime:
        return now.astimezone(ZoneInfo(self.tz))

    def phase(self, now: datetime) -> str:
        """Return "regular", "pre", "post" or "closed" for the given instant."""
        local = self._local(now)
        if local.weekday() not in self.weekdays:
            return "closed"
        t = local.time()
        if self.open <= t < self.close:
            return "regular"
        if self.pre_open is not None and self.pre_open <= t < self.open:
            return "pre"
        if self.post_close is not None and self.close <= t < self.post_close:
            return "post"
        return "closed"

    def is_visible(self, now: datetime, mode: str, buffer_min: float) -> bool:
        if mode == "always":
            return True
        local = self._local(now)
        if local.weekday() not in self.weekdays:
            return False
        now_min = local.hour * 60 + local.minute + local.second / 60.0
        if mode == "extended":
            start = self.pre_open or self.open
            end = self.post_close or self.close
            return _minutes(start) <= now_min < _minutes(end)
        # "session": regular hours widened by the buffer on both sides.
        return (_minutes(self.open) - buffer_min) <= now_min < (_minutes(self.close) + buffer_min)


def _minutes(t: time) -> float:
    return t.hour * 60 + t.minute + t.second / 60.0


# -- market definitions -----------------------------------------------------
US = Market("US", "America/New_York", time(9, 30), time(16, 0), time(4, 0), time(20, 0))
EURONEXT = Market("Euronext", "Europe/Paris", time(9, 0), time(17, 30))
LONDON = Market("London", "Europe/London", time(8, 0), time(16, 30))
XETRA = Market("Xetra", "Europe/Berlin", time(9, 0), time(17, 30))
MILAN = Market("Milan", "Europe/Rome", time(9, 0), time(17, 30))
MADRID = Market("Madrid", "Europe/Madrid", time(9, 0), time(17, 30))
SWISS = Market("SIX", "Europe/Zurich", time(9, 0), time(17, 30))
VIENNA = Market("Vienna", "Europe/Vienna", time(9, 0), time(17, 30))
STOCKHOLM = Market("Stockholm", "Europe/Stockholm", time(9, 0), time(17, 30))
OSLO = Market("Oslo", "Europe/Oslo", time(9, 0), time(16, 30))
COPENHAGEN = Market("Copenhagen", "Europe/Copenhagen", time(9, 0), time(17, 0))
HELSINKI = Market("Helsinki", "Europe/Helsinki", time(10, 0), time(18, 30))
TORONTO = Market("Toronto", "America/Toronto", time(9, 30), time(16, 0), time(7, 0), time(17, 0))
WARSAW = Market("Warsaw", "Europe/Warsaw", time(9, 0), time(17, 0))

# Yahoo symbol suffix -> market.
_SUFFIX_MARKETS = {
    "PA": EURONEXT, "AS": EURONEXT, "BR": EURONEXT, "LS": EURONEXT,
    "L": LONDON, "IL": LONDON,
    "DE": XETRA, "F": XETRA, "BE": XETRA, "MU": XETRA, "SG": XETRA,
    "DU": XETRA, "HM": XETRA, "HA": XETRA, "STU": XETRA,
    "MI": MILAN,
    "MC": MADRID,
    "SW": SWISS, "VX": SWISS,
    "VI": VIENNA,
    "ST": STOCKHOLM, "OL": OSLO, "CO": COPENHAGEN, "HE": HELSINKI,
    "TO": TORONTO, "V": TORONTO, "NE": TORONTO, "CN": TORONTO,
    "WA": WARSAW,
}


def market_for(instrument: Instrument) -> Optional[Market]:
    """The market an instrument trades on, or None if it's always-open
    (crypto) or an unrecognised exchange (fail open — never hide)."""
    if instrument.asset_type is not AssetType.STOCK:
        return None
    symbol = instrument.symbol
    if "." in symbol:
        suffix = symbol.rsplit(".", 1)[1].upper()
        return _SUFFIX_MARKETS.get(suffix)  # None (always show) if unknown
    return US  # no suffix ⇒ a US listing


def instrument_visible(instrument: Instrument, now: datetime, mode: str, buffer_min: float) -> bool:
    if mode == "always":
        return True
    market = market_for(instrument)
    if market is None:
        return True  # crypto / unknown market ⇒ always visible
    return market.is_visible(now, mode, buffer_min)


def instrument_phase(instrument: Instrument, now: datetime) -> str:
    market = market_for(instrument)
    if market is None:
        return "open"  # crypto / unknown ⇒ treated as open
    return market.phase(now)
