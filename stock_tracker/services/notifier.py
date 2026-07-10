"""A trivial thread-safe change counter.

Services bump it whenever the watchlist or settings change; the menu-bar UI
polls the version to know when to rebuild its (otherwise static) menu, instead
of rebuilding on every render tick.
"""
from __future__ import annotations

import threading


class ChangeNotifier:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._version = 0

    def bump(self) -> None:
        with self._lock:
            self._version += 1

    @property
    def version(self) -> int:
        with self._lock:
            return self._version
