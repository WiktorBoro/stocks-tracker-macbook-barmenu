"""Use cases for binding watchlist instruments to Investing.com listings.

Keeps the "which listing is this instrument?" decision in the service layer:
the provider only ever consumes the resulting map, and the UI only ever calls
these three operations.
"""
from __future__ import annotations

import logging
import threading
from typing import Dict, List

from ..domain.errors import ValidationError
from ..domain.models import AssetType, InvestingLink
from ..providers.investing import InvestingResolver
from .settings_service import SettingsService
from .watchlist_service import WatchlistService

log = logging.getLogger(__name__)


class InvestingLinkService:
    def __init__(
        self,
        resolver: InvestingResolver,
        settings: SettingsService,
        watchlist: WatchlistService,
        poller=None,
    ) -> None:
        self._resolver = resolver
        self._settings = settings
        self._watchlist = watchlist
        self._poller = poller
        # The map is read-modify-written, which SettingsService's own lock does
        # not cover; two concurrent links would otherwise lose one of them.
        self._lock = threading.Lock()

    def attach_poller(self, poller) -> None:
        """Wire the poller in later — it is built after this service is."""
        self._poller = poller

    # -- reads -----------------------------------------------------------
    def links(self) -> Dict[str, InvestingLink]:
        settings = self._settings.get()
        if not settings.investing_enabled:
            return {}
        return settings.investing_map

    def search(self, query: str, limit: int = 8) -> List[dict]:
        matches = self._resolver.search(query, limit=limit)
        return [
            {
                "pair_id": m.pair_id,
                "name": m.name,
                "symbol": m.symbol,
                "exchange": m.exchange,
                "country": m.country,
                "url": m.url,
            }
            for m in matches
        ]

    # -- use cases -------------------------------------------------------
    def link(self, key: str, ref: str) -> dict:
        key = (key or "").strip()
        instrument = self._require_stock(key)
        link = self._resolver.resolve(ref)
        with self._lock:
            mapping = dict(self._settings.get().investing_map)
            mapping[key] = link
            self._settings.update(investing_map=mapping)
        log.info("Linked %s to Investing pair %s", instrument.symbol, link.pair_id)
        self._wake()
        return link.as_dict()

    def unlink(self, key: str) -> bool:
        key = (key or "").strip()
        with self._lock:
            mapping = dict(self._settings.get().investing_map)
            if key not in mapping:
                return False
            del mapping[key]
            self._settings.update(investing_map=mapping)
        self._wake()
        return True

    # -- helpers ---------------------------------------------------------
    def _require_stock(self, key: str):
        for instrument in self._watchlist.list():
            if instrument.key() == key:
                if instrument.asset_type is not AssetType.STOCK:
                    raise ValidationError("Only stocks can be linked to Investing.com")
                return instrument
        raise ValidationError("Unknown instrument: %s" % key)

    def _wake(self) -> None:
        if self._poller is not None:
            self._poller.request_refresh()
