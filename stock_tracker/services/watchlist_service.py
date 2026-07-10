"""Manages the ordered list of tracked instruments and its persistence."""
from __future__ import annotations

import threading
from typing import Callable, List, Optional

from ..domain.errors import DuplicateInstrumentError
from ..domain.models import Instrument
from ..persistence.config_store import ConfigStore


class WatchlistService:
    def __init__(
        self,
        store: ConfigStore,
        initial: List[Instrument],
        on_change: Optional[Callable[[], None]] = None,
    ) -> None:
        self._store = store
        self._lock = threading.RLock()
        self._items: List[Instrument] = list(initial)
        self._on_change = on_change

    def list(self) -> List[Instrument]:
        with self._lock:
            return list(self._items)

    def get(self, key: str) -> Optional[Instrument]:
        with self._lock:
            for item in self._items:
                if item.key() == key:
                    return item
        return None

    def contains(self, key: str) -> bool:
        return self.get(key) is not None

    def add(self, instrument: Instrument) -> Instrument:
        with self._lock:
            if any(item.key() == instrument.key() for item in self._items):
                raise DuplicateInstrumentError(instrument.key())
            self._items.append(instrument)
            self._store.save_watchlist(self._items)
        self._notify()
        return instrument

    def remove(self, key: str) -> bool:
        with self._lock:
            before = len(self._items)
            self._items = [item for item in self._items if item.key() != key]
            removed = len(self._items) != before
            if removed:
                self._store.save_watchlist(self._items)
        if removed:
            self._notify()
        return removed

    def reorder(self, ordered_keys: List[str]) -> None:
        with self._lock:
            index = {key: pos for pos, key in enumerate(ordered_keys)}
            # Unknown keys sink to the end but keep their relative order.
            self._items.sort(key=lambda item: index.get(item.key(), len(index)))
            self._store.save_watchlist(self._items)
        self._notify()

    def _notify(self) -> None:
        if self._on_change is not None:
            self._on_change()
