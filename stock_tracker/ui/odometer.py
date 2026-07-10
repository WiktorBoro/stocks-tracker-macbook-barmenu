"""Animated "odometer" for prices — rolls the displayed number to a new value.

When a fresh quote changes the price, the shown value tweens from the current
displayed value to the target over ``duration`` seconds, so the digits roll
instead of snapping. Pure logic (no AppKit) → unit-testable.
"""
from __future__ import annotations

from typing import Dict, Tuple


class Odometer:
    def __init__(self, duration: float = 0.6) -> None:
        self._duration = duration
        # key -> (start_value, target_value, start_time)
        self._state: Dict[str, Tuple[float, float, float]] = {}

    def value(self, key: str, price: float, now: float) -> float:
        """Return the current animated value for ``key`` heading toward ``price``."""
        state = self._state.get(key)
        if state is None:
            self._state[key] = (price, price, now)
            return price
        start_v, target_v, start_t = state
        if price != target_v:
            # New target: continue rolling from wherever we are now.
            current = self._interp(start_v, target_v, start_t, now)
            self._state[key] = (current, price, now)
            start_v, target_v, start_t = current, price, now
        return self._interp(start_v, target_v, start_t, now)

    def _interp(self, start_v: float, target_v: float, start_t: float, now: float) -> float:
        if self._duration <= 0:
            return target_v
        progress = (now - start_t) / self._duration
        if progress >= 1.0:
            return target_v
        if progress <= 0.0:
            return start_v
        # Ease-out so the roll decelerates into place.
        eased = 1.0 - (1.0 - progress) ** 2
        return start_v + (target_v - start_v) * eased
