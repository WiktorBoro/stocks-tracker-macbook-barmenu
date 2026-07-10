"""Thread-safe in-memory cache of the latest quote per instrument.

The poller thread writes; the main (UI) thread reads. All access goes through a
lock and reads return copies, so the UI always sees a consistent snapshot.
"""
from __future__ import annotations

import threading
from typing import Dict, Iterable, List, Optional, Set

from ..domain.models import Quote


class QuoteStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_key: Dict[str, Quote] = {}

    def update(self, quotes: Iterable[Quote]) -> None:
        with self._lock:
            for quote in quotes:
                self._by_key[quote.instrument.key()] = quote

    def get(self, key: str) -> Optional[Quote]:
        with self._lock:
            return self._by_key.get(key)

    def snapshot(self) -> Dict[str, Quote]:
        with self._lock:
            return dict(self._by_key)

    def retain(self, keys: Set[str]) -> None:
        """Drop cached quotes for instruments no longer on the watchlist."""
        with self._lock:
            for key in list(self._by_key.keys()):
                if key not in keys:
                    del self._by_key[key]
