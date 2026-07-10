"""Detects per-instrument price changes between refreshes to drive the "blink".

When a fresh quote arrives with a price different from the last one shown, the
tracker records a short-lived flash (green if the price ticked up, red if down)
relative to the previously displayed price — exactly the refresh blink the UI
wants. Pure logic (no AppKit), so it is unit-testable.
"""
from __future__ import annotations

from typing import Dict, Optional, Tuple


class FlashTracker:
    def __init__(self, duration: float = 0.7) -> None:
        self._duration = duration
        self._last_price: Dict[str, float] = {}
        self._last_ts: Dict[str, float] = {}
        self._flash: Dict[str, Tuple[int, float]] = {}  # key -> (direction, until)

    def observe(self, key: str, price: float, ts: float, now: float) -> None:
        """Record a new quote. ``ts`` is the quote's wall-clock timestamp (used to
        detect a genuinely new fetch); ``now`` is a monotonic clock (flash expiry)."""
        prev_ts = self._last_ts.get(key)
        if prev_ts is None:
            # First sighting — remember it, but don't blink on startup.
            self._last_ts[key] = ts
            self._last_price[key] = price
            return
        if ts != prev_ts:
            prev_price = self._last_price.get(key)
            if prev_price is not None and price != prev_price:
                direction = 1 if price > prev_price else -1
                self._flash[key] = (direction, now + self._duration)
            self._last_ts[key] = ts
            self._last_price[key] = price

    def flash_dir(self, key: str, now: float) -> int:
        """+1 (up), -1 (down) while a flash is active for ``key``, else 0."""
        flash = self._flash.get(key)
        if flash is not None and now < flash[1]:
            return flash[0]
        return 0
