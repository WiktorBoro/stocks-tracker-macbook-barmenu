"""Routes instruments to the right provider by asset type and aggregates results."""
from __future__ import annotations

import logging
from collections import defaultdict
from typing import Dict, List

from ..domain.errors import SymbolNotFoundError, ValidationError
from ..domain.models import AssetType, Instrument, Quote, SearchResult
from .base import InstrumentSearchProvider, PriceProvider

log = logging.getLogger(__name__)


class ProviderRegistry:
    """Fan-out to per-asset-type price providers and merge their quotes."""

    def __init__(self, providers: Dict[AssetType, PriceProvider]) -> None:
        self._providers = providers

    def fetch_all(self, instruments: List[Instrument]) -> List[Quote]:
        grouped: Dict[AssetType, List[Instrument]] = defaultdict(list)
        for instrument in instruments:
            grouped[instrument.asset_type].append(instrument)

        quotes: List[Quote] = []
        for asset_type, group in grouped.items():
            provider = self._providers.get(asset_type)
            if provider is None:
                log.warning("No price provider registered for %s", asset_type)
                continue
            try:
                quotes.extend(provider.fetch(group))
            except Exception as exc:  # noqa: BLE001 - one asset class must not break another
                log.exception("Provider for %s failed: %s", asset_type, exc)
        return quotes


class SearchRegistry:
    """Routes autocomplete / validation to the right search provider."""

    def __init__(self, providers: Dict[AssetType, InstrumentSearchProvider]) -> None:
        self._providers = providers

    def search(self, query: str, asset_type: AssetType, limit: int = 8) -> List[SearchResult]:
        provider = self._providers.get(asset_type)
        if provider is None:
            return []
        return provider.search(query, limit=limit)

    def validate(
        self, symbol: str, asset_type: AssetType, quote_currency: str = ""
    ) -> SearchResult:
        provider = self._providers.get(asset_type)
        if provider is None:
            raise ValidationError(f"Unsupported asset type: {asset_type}")
        return provider.validate(symbol, quote_currency=quote_currency)
