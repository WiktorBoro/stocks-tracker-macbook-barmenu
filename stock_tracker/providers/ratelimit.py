"""A shared, thread-safe rate-limit gate with exponential backoff.

When a provider is told it's being throttled (HTTP 429), it closes the gate for
a cooldown that grows with each consecutive throttle. While the gate is closed,
callers skip requests entirely — this is what stops the app from hammering an
already-rate-limited endpoint and *perpetuating* the ban.
"""
from __future__ import annotations

import threading
import time


class RateLimitGate:
    def __init__(self, base_cooldown: float = 20.0, max_cooldown: float = 600.0) -> None:
        self._lock = threading.Lock()
        self._base = base_cooldown
        self._max = max_cooldown
        self._open_at = 0.0   # monotonic time at which requests may resume
        self._streak = 0
        self._generation = 0  # bumped on every throttle; guards stale successes

    def allowed(self) -> bool:
        with self._lock:
            return time.monotonic() >= self._open_at

    def generation(self) -> int:
        """Snapshot before a request; pass to note_success to ignore stale wins."""
        with self._lock:
            return self._generation

    def retry_after(self) -> float:
        with self._lock:
            return max(0.0, self._open_at - time.monotonic())

    def note_success(self, generation: int | None = None) -> None:
        with self._lock:
            # A success from a request that started before a newer throttle must
            # NOT clear that throttle (concurrent poller + search share this gate).
            if generation is not None and generation != self._generation:
                return
            self._streak = 0
            self._open_at = 0.0

    def note_throttled(self, retry_after: float | None = None) -> None:
        with self._lock:
            self._generation += 1
            self._streak = min(self._streak + 1, 8)
            if retry_after and retry_after > 0:
                cooldown = retry_after
            else:
                cooldown = min(self._base * (2 ** (self._streak - 1)), self._max)
            self._open_at = time.monotonic() + cooldown
