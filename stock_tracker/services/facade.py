"""Application facade — the single API the presentation layer talks to.

Both the menu bar (rumps) and the local web settings server drive the app
through this object, so all use-case orchestration lives here and nowhere in
the UI code.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Dict, List, Optional

from ..domain.errors import ValidationError
from ..domain.markets import instrument_phase
from ..domain.models import AssetType, DisplayMode, Instrument, InvestingLink, Quote
from .investing_service import InvestingLinkService
from .notifier import ChangeNotifier
from ..providers.registry import SearchRegistry
from .poller import Poller
from .quote_store import QuoteStore
from .settings_service import SettingsService
from .watchlist_service import WatchlistService

log = logging.getLogger(__name__)


class AppFacade:
    def __init__(
        self,
        watchlist: WatchlistService,
        settings: SettingsService,
        quote_store: QuoteStore,
        search: SearchRegistry,
        poller: Poller,
        notifier: ChangeNotifier,
        investing: Optional[InvestingLinkService] = None,
    ) -> None:
        self._watchlist = watchlist
        self._settings = settings
        self._quotes = quote_store
        self._search = search
        self._poller = poller
        self._notifier = notifier
        self._investing = investing

    # -- read models -----------------------------------------------------
    @property
    def version(self) -> int:
        return self._notifier.version

    def state(self) -> dict:
        settings = self._settings.get()
        quotes = self._quotes.snapshot()
        now = datetime.now(timezone.utc)
        items = []
        for instrument in self._watchlist.list():
            quote = quotes.get(instrument.key())
            items.append(
                _instrument_view(
                    instrument, quote, settings.primary_key, now,
                    settings.investing_map.get(instrument.key()),
                )
            )
        return {
            "settings": {
                "display_mode": settings.display_mode.value,
                "rotate_interval_sec": settings.rotate_interval_sec,
                "batch_size": settings.batch_size,
                "ticker_speed_cps": settings.ticker_speed_cps,
                "ticker_window": settings.ticker_window,
                "refresh_interval_sec": settings.refresh_interval_sec,
                "stock_refresh_interval_sec": settings.stock_refresh_interval_sec,
                "primary_key": settings.primary_key,
                "default_quote_currency": settings.default_quote_currency,
                # Never echo the secret back — only whether one is configured.
                "finnhub_configured": bool(
                    os.environ.get("FINNHUB_API_KEY") or settings.finnhub_api_key
                ),
                "market_filter": settings.market_filter,
                "market_buffer_min": settings.market_buffer_min,
                "investing_enabled": settings.investing_enabled,
                "investing_edition": settings.investing_edition,
                "investing_available": self._investing is not None,
                "emoji_reactions": settings.emoji_reactions,
                "price_odometer": settings.price_odometer,
                "market_vibe": settings.market_vibe,
                "theme": settings.theme,
            },
            "watchlist": items,
            "display_modes": [m.value for m in DisplayMode],
        }

    def search(self, query: str, asset_type: str, limit: int = 8) -> List[dict]:
        atype = _coerce_asset_type(asset_type)
        results = self._search.search(query, atype, limit=limit)
        return [
            {
                "symbol": r.symbol,
                "name": r.name,
                "asset_type": r.asset_type.value,
                "exchange": r.exchange,
                "quote_currency": r.quote_currency,
            }
            for r in results
        ]

    # -- use cases -------------------------------------------------------
    def add_instrument(
        self,
        symbol: str,
        asset_type: str,
        quote_currency: Optional[str] = None,
        name: Optional[str] = None,
    ) -> dict:
        symbol = (symbol or "").strip()
        if not symbol:
            raise ValidationError("Symbol is required")
        atype = _coerce_asset_type(asset_type)
        default_qc = self._settings.get().default_quote_currency
        requested_qc = (quote_currency or (default_qc if atype is AssetType.CRYPTO else "")).strip()

        # Validate against the provider; this also canonicalises symbol / name /
        # (for crypto) the quote currency.
        resolved = self._search.validate(symbol, atype, quote_currency=requested_qc)
        instrument = Instrument(
            symbol=resolved.symbol,
            asset_type=atype,
            display_name=(name or resolved.name or resolved.symbol),
            quote_currency=(resolved.quote_currency or requested_qc or "USDT"),
        )
        self._watchlist.add(instrument)

        # First instrument becomes the primary automatically.
        if not self._settings.get().primary_key:
            self._settings.update(primary_key=instrument.key())

        self._poller.request_refresh()
        return {"key": instrument.key(), "symbol": instrument.symbol}

    def remove_instrument(self, key: str) -> bool:
        removed = self._watchlist.remove(key)
        if removed and self._settings.get().primary_key == key:
            remaining = self._watchlist.list()
            self._settings.update(primary_key=remaining[0].key() if remaining else None)
        if removed and self._investing is not None:
            # Don't leave an orphaned link behind: re-adding the symbol later
            # should start from a clean slate, not a link the user forgot about.
            self._investing.unlink(key)
        return removed

    # -- Investing.com links --------------------------------------------
    def investing_search(self, query: str, limit: int = 8) -> List[dict]:
        return self._require_investing().search(query, limit=limit)

    def link_investing(self, key: str, ref: str) -> dict:
        return self._require_investing().link(key, ref)

    def unlink_investing(self, key: str) -> bool:
        return self._require_investing().unlink(key)

    def _require_investing(self) -> InvestingLinkService:
        if self._investing is None:
            raise ValidationError("Investing.com support is not available")
        return self._investing

    def reorder(self, ordered_keys: List[str]) -> None:
        self._watchlist.reorder(ordered_keys)

    def set_primary(self, key: str) -> None:
        if not self._watchlist.contains(key):
            raise ValidationError(f"Unknown instrument: {key}")
        self._settings.update(primary_key=key)

    def update_settings(self, **changes) -> dict:
        before = self._settings.get()
        self._settings.update(**changes)
        after = self._settings.get()
        if (after.refresh_interval_sec != before.refresh_interval_sec
                or after.stock_refresh_interval_sec != before.stock_refresh_interval_sec):
            # Apply the new cadence without waiting out the old interval.
            self._poller.request_refresh()
        return self.state()["settings"]

    def refresh_now(self) -> None:
        self._poller.request_refresh()


def _instrument_view(
    instrument: Instrument,
    quote: Optional[Quote],
    primary_key: Optional[str],
    now: datetime,
    investing: Optional[InvestingLink] = None,
) -> dict:
    view = {
        "key": instrument.key(),
        "symbol": instrument.symbol,
        "asset_type": instrument.asset_type.value,
        "quote_currency": instrument.quote_currency,
        "display_name": instrument.display_name,
        "is_primary": instrument.key() == primary_key,
        "has_quote": quote is not None,
        "price": quote.price if quote else None,
        "change_percent": quote.change_percent if quote else None,
        "currency": quote.currency if quote else instrument.quote_currency,
        "timestamp": quote.timestamp if quote else None,
        "market_phase": instrument_phase(instrument, now),
        "source": quote.source if quote else None,
        # True only when the price is a genuine pre/post-market print (Yahoo).
        # Finnhub's free quote has no extended-hours data → this stays False, so
        # the UI can flag that the shown price is the previous regular close.
        "is_extended": bool(quote and quote.market_state in ("PRE", "POST", "POSTPOST")),
        # The Investing.com listing this instrument is pinned to, if any.
        "investing": investing.as_dict() if investing is not None else None,
    }
    return view


def _coerce_asset_type(value) -> AssetType:
    if isinstance(value, AssetType):
        return value
    try:
        return AssetType(str(value).lower())
    except ValueError as exc:
        raise ValidationError(f"Unsupported asset type: {value}") from exc
