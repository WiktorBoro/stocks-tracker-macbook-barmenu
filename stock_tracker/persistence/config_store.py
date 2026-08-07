"""JSON-backed configuration store (infrastructure layer).

Owns the on-disk format and the mapping between it and domain objects, so no
other layer needs to know how settings are serialised. Writes are atomic
(temp file + ``os.replace``) and guarded by a lock.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from ..domain.models import AppSettings, AssetType, DisplayMode, Instrument

log = logging.getLogger(__name__)

_SCHEMA_VERSION = 1


@dataclass
class ConfigSnapshot:
    settings: AppSettings = field(default_factory=AppSettings)
    watchlist: List[Instrument] = field(default_factory=list)


class ConfigStore:
    """Reads/writes the whole config file; individual sections can be saved."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()
        self._snapshot = ConfigSnapshot()

    @property
    def path(self) -> Path:
        return self._path

    # -- loading ---------------------------------------------------------
    def load(self) -> ConfigSnapshot:
        with self._lock:
            self._snapshot = self._read_from_disk()
            return self._snapshot

    def _read_from_disk(self) -> ConfigSnapshot:
        if not self._path.exists():
            return _default_snapshot()
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            return _deserialize(raw)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            # Any malformed config (bad JSON, wrong value types, schema drift)
            # must degrade to defaults rather than crash startup.
            log.error("Could not read config at %s (%s); using defaults", self._path, exc)
            return _default_snapshot()

    # -- saving ----------------------------------------------------------
    def save_settings(self, settings: AppSettings) -> None:
        with self._lock:
            self._snapshot.settings = settings
            self._write_locked()

    def save_watchlist(self, watchlist: List[Instrument]) -> None:
        with self._lock:
            self._snapshot.watchlist = list(watchlist)
            self._write_locked()

    def _write_locked(self) -> None:
        payload = _serialize(self._snapshot)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        # Atomic write: dump to a temp file in the same dir, then replace.
        fd, tmp_name = tempfile.mkstemp(dir=str(self._path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self._path)
        except Exception:
            # Best effort cleanup; re-raise so the caller knows the save failed.
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


# -- (de)serialisation --------------------------------------------------

def _serialize(snapshot: ConfigSnapshot) -> dict:
    s = snapshot.settings
    return {
        "version": _SCHEMA_VERSION,
        "settings": {
            "display_mode": s.display_mode.value,
            "rotate_interval_sec": s.rotate_interval_sec,
            "batch_size": s.batch_size,
            "ticker_speed_cps": s.ticker_speed_cps,
            "ticker_window": s.ticker_window,
            "refresh_interval_sec": s.refresh_interval_sec,
            "stock_refresh_interval_sec": s.stock_refresh_interval_sec,
            "primary_key": s.primary_key,
            "default_quote_currency": s.default_quote_currency,
            "finnhub_api_key": s.finnhub_api_key,
            "market_filter": s.market_filter,
            "market_buffer_min": s.market_buffer_min,
            "investing_enabled": s.investing_enabled,
            "investing_edition": s.investing_edition,
            "investing_map": {key: link.as_dict() for key, link in s.investing_map.items()},
            "emoji_reactions": s.emoji_reactions,
            "price_odometer": s.price_odometer,
            "market_vibe": s.market_vibe,
            "theme": s.theme,
        },
        "watchlist": [
            {
                "symbol": ins.symbol,
                "asset_type": ins.asset_type.value,
                "display_name": ins.display_name,
                "quote_currency": ins.quote_currency,
            }
            for ins in snapshot.watchlist
        ],
    }


def _deserialize(raw: dict) -> ConfigSnapshot:
    settings_raw = raw.get("settings") or {}
    try:
        display_mode = DisplayMode(settings_raw.get("display_mode", DisplayMode.ROTATE.value))
    except ValueError:
        display_mode = DisplayMode.ROTATE
    settings = AppSettings(
        display_mode=display_mode,
        rotate_interval_sec=settings_raw.get("rotate_interval_sec", 4.0),
        batch_size=settings_raw.get("batch_size", 3),
        ticker_speed_cps=settings_raw.get("ticker_speed_cps", 6.0),
        ticker_window=settings_raw.get("ticker_window", 42),
        refresh_interval_sec=settings_raw.get("refresh_interval_sec", 5.0),
        stock_refresh_interval_sec=settings_raw.get("stock_refresh_interval_sec", 20.0),
        primary_key=settings_raw.get("primary_key"),
        default_quote_currency=settings_raw.get("default_quote_currency", "USDT"),
        finnhub_api_key=settings_raw.get("finnhub_api_key", ""),
        market_filter=settings_raw.get("market_filter", "always"),
        market_buffer_min=settings_raw.get("market_buffer_min", 30.0),
        investing_enabled=settings_raw.get("investing_enabled", True),
        investing_edition=settings_raw.get("investing_edition", "pl"),
        # ``clamped()`` turns the raw dicts into InvestingLink objects and drops
        # anything malformed, so no validation is needed here.
        investing_map=settings_raw.get("investing_map") or {},
        emoji_reactions=settings_raw.get("emoji_reactions", False),
        price_odometer=settings_raw.get("price_odometer", False),
        market_vibe=settings_raw.get("market_vibe", False),
        theme=settings_raw.get("theme", "system"),
    ).clamped()

    watchlist: List[Instrument] = []
    seen = set()
    for item in raw.get("watchlist") or []:
        try:
            asset_type = AssetType(item.get("asset_type", AssetType.STOCK.value))
        except ValueError:
            continue
        symbol = str(item.get("symbol") or "").strip()
        if not symbol:
            continue
        instrument = Instrument(
            symbol=symbol,
            asset_type=asset_type,
            display_name=str(item.get("display_name", "")),
            quote_currency=str(item.get("quote_currency", "USDT") or "USDT"),
        )
        if instrument.key() in seen:
            continue
        seen.add(instrument.key())
        watchlist.append(instrument)

    return ConfigSnapshot(settings=settings, watchlist=watchlist)


def _default_snapshot() -> ConfigSnapshot:
    """First-run defaults: a couple of well-known instruments so the bar isn't empty."""
    watchlist = [
        Instrument(symbol="AAPL", asset_type=AssetType.STOCK, display_name="Apple Inc."),
        Instrument(symbol="BTC", asset_type=AssetType.CRYPTO, display_name="Bitcoin", quote_currency="USDT"),
    ]
    settings = AppSettings(primary_key=watchlist[0].key())
    return ConfigSnapshot(settings=settings, watchlist=watchlist)
