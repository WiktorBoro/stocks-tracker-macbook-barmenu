"""Refreshes quotes for the current watchlist into the quote store."""
from __future__ import annotations

import logging
from typing import List, Optional, Set

from ..domain.models import Instrument, Quote
from ..providers.registry import ProviderRegistry
from .quote_store import QuoteStore

log = logging.getLogger(__name__)


class PriceService:
    def __init__(self, registry: ProviderRegistry, quote_store: QuoteStore) -> None:
        self._registry = registry
        self._quote_store = quote_store

    def refresh(
        self, instruments: List[Instrument], retain: Optional[Set[str]] = None
    ) -> List[Quote]:
        """Fetch quotes for ``instruments`` and store them.

        ``retain`` is the set of keys to keep in the store afterwards. When the
        poller refreshes only a subset (e.g. just crypto), it passes the full
        watchlist so the other group's (stock) quotes aren't pruned. Defaults to
        the fetched instruments' keys.
        """
        quotes = self._registry.fetch_all(instruments)
        self._quote_store.update(quotes)
        self._quote_store.retain(retain if retain is not None else {ins.key() for ins in instruments})
        log.debug("Refreshed %d/%d instruments", len(quotes), len(instruments))
        return quotes
