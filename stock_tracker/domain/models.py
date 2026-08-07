"""Core domain model — pure data, no I/O, no framework dependencies.

This is the innermost layer. Nothing here imports from providers, services,
persistence or ui. Everything else depends inward on these types.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Optional


class AssetType(str, Enum):
    """What kind of instrument we are tracking. The string value is what gets
    persisted to disk and sent over the local settings API."""

    STOCK = "stock"
    CRYPTO = "crypto"


class DisplayMode(str, Enum):
    """How the tracked instruments are rendered in the macOS menu bar."""

    ROTATE = "rotate"   # one instrument at a time, cycled on an interval
    BATCH = "batch"     # a page of N instruments at a time, cycled on an interval
    TICKER = "ticker"   # a news-style marquee that scrolls sideways
    PINNED = "pinned"   # a single fixed "primary" instrument, always shown


@dataclass(frozen=True)
class Instrument:
    """An instrument the user wants to track.

    ``symbol`` is the canonical, user-facing ticker (e.g. ``AAPL`` or ``BTC``).
    ``quote_currency`` only matters for crypto (the pair quote asset, e.g.
    ``USDT``); for stocks it is ignored.
    """

    symbol: str
    asset_type: AssetType
    display_name: str = ""
    quote_currency: str = "USDT"

    def __post_init__(self) -> None:
        # Normalise once, up front, so equality / keys are stable regardless of
        # how the caller cased the input.
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        object.__setattr__(self, "quote_currency", self.quote_currency.strip().upper())

    @property
    def provider_symbol(self) -> str:
        """The symbol as the upstream data provider expects it."""
        if self.asset_type is AssetType.CRYPTO:
            return f"{self.symbol}{self.quote_currency}"
        return self.symbol

    def key(self) -> str:
        """Stable identity used for de-duplication and as an API/UI handle."""
        if self.asset_type is AssetType.CRYPTO:
            return f"crypto:{self.symbol}:{self.quote_currency}"
        return f"stock:{self.symbol}"

    @property
    def label(self) -> str:
        """Short human label for menus."""
        if self.asset_type is AssetType.CRYPTO:
            return self.symbol
        return self.symbol


@dataclass(frozen=True)
class Quote:
    """A point-in-time price snapshot for an instrument."""

    instrument: Instrument
    price: float
    change_percent: float  # percentage change over the day (24h for crypto)
    currency: str
    timestamp: float       # epoch seconds when the quote was fetched
    market_state: Optional[str] = None  # Yahoo marketState: REGULAR/PRE/POST/CLOSED/…
    source: Optional[str] = None        # which provider served it: yahoo/finnhub/binance

    @property
    def is_up(self) -> bool:
        return self.change_percent >= 0

    def age(self, now: float) -> float:
        return max(0.0, now - self.timestamp)


@dataclass(frozen=True)
class SearchResult:
    """A candidate instrument returned by an autocomplete search."""

    symbol: str
    name: str
    asset_type: AssetType
    exchange: str = ""
    quote_currency: str = ""


@dataclass(frozen=True)
class InvestingLink:
    """Binds one watchlist instrument to a specific Investing.com listing.

    Yahoo publishes most European exchanges with a ~15-minute delay; the same
    listing on Investing.com is real time. ``pair_id`` is Investing's internal
    instrument id (e.g. ``6984`` for Ubisoft on Euronext Paris) — the rest is
    metadata captured at link time so the UI can show *what* was linked and the
    price provider knows the currency without another request.
    """

    pair_id: str
    name: str = ""
    symbol: str = ""
    exchange: str = ""
    currency: str = ""
    url: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "pair_id", str(self.pair_id).strip())

    @property
    def is_valid(self) -> bool:
        return self.pair_id.isdigit()

    def as_dict(self) -> dict:
        return {
            "pair_id": self.pair_id,
            "name": self.name,
            "symbol": self.symbol,
            "exchange": self.exchange,
            "currency": self.currency,
            "url": self.url,
        }

    @classmethod
    def from_dict(cls, raw) -> Optional["InvestingLink"]:
        """Build from untrusted JSON; returns None when unusable."""
        if not isinstance(raw, dict):
            return None
        link = cls(
            pair_id=str(raw.get("pair_id") or "").strip(),
            name=str(raw.get("name") or ""),
            symbol=str(raw.get("symbol") or ""),
            exchange=str(raw.get("exchange") or ""),
            currency=str(raw.get("currency") or ""),
            url=str(raw.get("url") or ""),
        )
        return link if link.is_valid else None


@dataclass
class AppSettings:
    """User-tunable application settings (mutable; persisted as one JSON blob)."""

    display_mode: DisplayMode = DisplayMode.ROTATE
    rotate_interval_sec: float = 4.0   # dwell time per page in rotate & batch modes
    batch_size: int = 3                # how many instruments per page in batch mode
    ticker_speed_cps: float = 6.0   # marquee scroll speed, characters per second
    ticker_window: int = 42         # visible width of the marquee, in characters
    refresh_interval_sec: float = 5.0        # crypto / main loop cadence
    stock_refresh_interval_sec: float = 20.0  # slower cadence for stocks (gentler on Yahoo)
    primary_key: Optional[str] = None
    default_quote_currency: str = "USDT"
    finnhub_api_key: str = ""  # optional; enables Finnhub as a stock fallback
    # Market-hours filter for stocks in the menu bar (crypto is always shown):
    #   "always"   — show regardless of exchange hours
    #   "session"  — show only around the regular session (± market_buffer_min)
    #   "extended" — also show during pre/post-market (extended hours)
    market_filter: str = "always"
    market_buffer_min: float = 30.0
    # -- Investing.com real-time source (mainly for European exchanges) ---
    # Yahoo delays most non-US exchanges by ~15 min. An instrument the user has
    # *linked* to an Investing.com listing is priced from there instead, with
    # Yahoo/Finnhub still covering everything else (and covering the link if
    # Investing is unreachable).
    investing_enabled: bool = True
    investing_edition: str = "pl"          # which investing.com edition to talk to
    investing_map: Dict[str, InvestingLink] = field(default_factory=dict)
    # -- optional "fun" toggles ----------------------------------------
    emoji_reactions: bool = False   # 🚀/📈/🦀/📉/💀 next to each price in the bar
    price_odometer: bool = False    # roll the price digits to the new value on refresh
    market_vibe: bool = False       # bull/bear mood meter + a fortune in the dropdown
    theme: str = "system"           # web settings-UI skin

    def clamped(self) -> "AppSettings":
        """Return a copy with values forced into sane ranges."""
        market_filter = self.market_filter if self.market_filter in _MARKET_FILTERS else "always"
        theme = self.theme if self.theme in _THEMES else "system"
        edition = str(self.investing_edition or "").strip().lower()
        return AppSettings(
            display_mode=self.display_mode,
            rotate_interval_sec=_clamp(self.rotate_interval_sec, 1.0, 60.0),
            batch_size=int(_clamp(self.batch_size, 1, 8)),
            ticker_speed_cps=_clamp(self.ticker_speed_cps, 1.0, 30.0),
            ticker_window=int(_clamp(self.ticker_window, 12, 120)),
            refresh_interval_sec=_clamp(self.refresh_interval_sec, 3.0, 300.0),
            stock_refresh_interval_sec=_clamp(self.stock_refresh_interval_sec, 5.0, 600.0),
            primary_key=self.primary_key,
            default_quote_currency=(str(self.default_quote_currency).strip() or "USDT").upper(),
            finnhub_api_key=str(self.finnhub_api_key or "").strip(),
            market_filter=market_filter,
            market_buffer_min=_clamp(self.market_buffer_min, 0.0, 180.0),
            investing_enabled=bool(self.investing_enabled),
            investing_edition=edition if edition in INVESTING_EDITIONS else "pl",
            investing_map=_clean_investing_map(self.investing_map),
            emoji_reactions=bool(self.emoji_reactions),
            price_odometer=bool(self.price_odometer),
            market_vibe=bool(self.market_vibe),
            theme=theme,
        )


_MARKET_FILTERS = ("always", "session", "extended")
_THEMES = ("system", "synthwave", "matrix", "amber")

# Investing.com localised editions. The value doubles as the site subdomain and
# as the ``domain-id`` header their API expects; "www" is the global edition.
INVESTING_EDITIONS = ("pl", "www", "uk", "de", "fr", "es", "it", "nl", "se")

# A guard, not a UX limit: config is user-owned but must never make the poller
# fan out to an unbounded number of scraped requests per cycle.
_MAX_INVESTING_LINKS = 64


def _clean_investing_map(raw) -> Dict[str, InvestingLink]:
    """Coerce a persisted/updated mapping into ``{key: InvestingLink}``.

    Accepts both domain objects and plain dicts (what the JSON store hands
    back) and silently drops anything malformed — a broken entry must not stop
    the app from starting.
    """
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, InvestingLink] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key.strip():
            continue
        link = value if isinstance(value, InvestingLink) else InvestingLink.from_dict(value)
        if link is None or not link.is_valid:
            continue
        out[key] = link
        if len(out) >= _MAX_INVESTING_LINKS:
            break
    return out


def _clamp(value: float, lo: float, hi: float) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return lo
    return max(lo, min(hi, v))
