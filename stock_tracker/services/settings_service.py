"""Manages application settings and their persistence."""
from __future__ import annotations

import threading
from typing import Callable, Optional

from ..domain.models import AppSettings, DisplayMode


class SettingsService:
    def __init__(
        self,
        store,
        initial: AppSettings,
        on_change: Optional[Callable[[], None]] = None,
    ) -> None:
        self._store = store
        self._lock = threading.RLock()
        self._settings = initial.clamped()
        self._on_change = on_change

    def get(self) -> AppSettings:
        with self._lock:
            # Return a copy so callers can't mutate our internal state. The
            # copy is shallow, so the one container-valued field is copied too.
            fields = vars(self._settings).copy()
            fields["investing_map"] = dict(fields.get("investing_map") or {})
            return AppSettings(**fields)

    def update(self, **changes) -> AppSettings:
        with self._lock:
            current = vars(self._settings).copy()
            if "display_mode" in changes and changes["display_mode"] is not None:
                changes["display_mode"] = _coerce_mode(changes["display_mode"])
            for key, value in changes.items():
                if key in current and value is not None:
                    current[key] = value
            self._settings = AppSettings(**current).clamped()
            self._store.save_settings(self._settings)
            result = AppSettings(**vars(self._settings))
        self._notify()
        return result

    def _notify(self) -> None:
        if self._on_change is not None:
            self._on_change()


def _coerce_mode(value) -> DisplayMode:
    if isinstance(value, DisplayMode):
        return value
    return DisplayMode(str(value))
