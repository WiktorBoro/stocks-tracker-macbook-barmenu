"""Fallback composites: try providers in order until the data is covered.

Used for stocks: Yahoo (no key) first, Finnhub (optional key) as a backup for
instruments Yahoo couldn't return — e.g. when Yahoo is throttling us.
"""
from __future__ import annotations

import logging
from typing import List

from ..domain.errors import ProviderError, SymbolNotFoundError, StockTrackerError
from ..domain.models import Instrument, Quote, SearchResult
from .base import InstrumentSearchProvider, PriceProvider

log = logging.getLogger(__name__)


class FallbackPriceProvider(PriceProvider):
    def __init__(self, providers: List[PriceProvider]) -> None:
        if not providers:
            raise ValueError("FallbackPriceProvider needs at least one provider")
        self.asset_type = providers[0].asset_type
        self._providers = providers

    def fetch(self, instruments: List[Instrument]) -> List[Quote]:
        remaining = list(instruments)
        collected: List[Quote] = []
        for provider in self._providers:
            if not remaining:
                break
            try:
                quotes = provider.fetch(remaining)
            except Exception as exc:  # noqa: BLE001
                log.warning("Fallback price provider %s failed: %s", type(provider).__name__, exc)
                continue
            collected.extend(quotes)
            have = {q.instrument.key() for q in quotes}
            remaining = [ins for ins in remaining if ins.key() not in have]
        return collected


class FallbackSearchProvider(InstrumentSearchProvider):
    def __init__(self, providers: List[InstrumentSearchProvider]) -> None:
        if not providers:
            raise ValueError("FallbackSearchProvider needs at least one provider")
        self.asset_type = providers[0].asset_type
        self._providers = providers

    def search(self, query: str, limit: int = 8) -> List[SearchResult]:
        for provider in self._providers:
            try:
                results = provider.search(query, limit=limit)
            except Exception as exc:  # noqa: BLE001
                log.warning("Fallback search provider %s failed: %s", type(provider).__name__, exc)
                continue
            if results:
                return results
        return []

    def validate(self, symbol: str, quote_currency: str = "") -> SearchResult:
        first_error: StockTrackerError = SymbolNotFoundError(symbol)
        for provider in self._providers:
            try:
                return provider.validate(symbol, quote_currency=quote_currency)
            except StockTrackerError as exc:
                # Prefer surfacing a "service busy" (ProviderError) over "not found".
                if isinstance(exc, ProviderError) and not isinstance(first_error, ProviderError):
                    first_error = exc
        raise first_error
