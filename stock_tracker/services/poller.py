"""Background polling loop.

Runs on its own daemon thread so network latency never blocks the UI. The loop
ticks at the (fast) ``refresh_interval_sec`` cadence used for crypto; stocks are
fetched on a separate, slower ``stock_refresh_interval_sec`` cadence to stay
gentle on Yahoo (which rate-limits by IP). A wake (e.g. right after the user
adds an instrument) forces an immediate refresh of everything.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import List, Tuple

from ..domain.models import AssetType, Instrument
from .price_service import PriceService
from .settings_service import SettingsService
from .watchlist_service import WatchlistService

log = logging.getLogger(__name__)


def split_batch(
    instruments: List[Instrument], now: float, last_stock: float, stock_interval: float, force: bool
) -> Tuple[List[Instrument], bool]:
    """Decide which instruments to fetch this cycle.

    Crypto is always included; stocks only when the slower interval has elapsed
    (or ``force`` is set). Returns ``(batch, stocks_included)``.
    """
    crypto = [i for i in instruments if i.asset_type is AssetType.CRYPTO]
    stocks = [i for i in instruments if i.asset_type is AssetType.STOCK]
    do_stocks = force or (now - last_stock) >= stock_interval
    batch = crypto + (stocks if do_stocks else [])
    return batch, do_stocks


class Poller:
    def __init__(
        self,
        price_service: PriceService,
        watchlist_service: WatchlistService,
        settings_service: SettingsService,
    ) -> None:
        self._price_service = price_service
        self._watchlist = watchlist_service
        self._settings = settings_service
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._run, name="poller", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def request_refresh(self) -> None:
        """Ask the loop to fetch everything again as soon as possible."""
        self._wake.set()

    def _run(self) -> None:
        last_stock = 0.0
        force_stocks = True  # first cycle refreshes everything
        while not self._stop.is_set():
            try:
                instruments = self._watchlist.list()
                settings = self._settings.get()
                if instruments:
                    now = time.monotonic()
                    stock_interval = max(1.0, settings.stock_refresh_interval_sec)
                    batch, did_stocks = split_batch(
                        instruments, now, last_stock, stock_interval, force_stocks
                    )
                    if batch:
                        all_keys = {i.key() for i in instruments}
                        self._price_service.refresh(batch, retain=all_keys)
                    if did_stocks:
                        last_stock = now
                    force_stocks = False
            except Exception as exc:  # noqa: BLE001 - never let the loop die
                log.exception("Poll cycle failed: %s", exc)

            interval = max(1.0, self._settings.get().refresh_interval_sec)
            woken = self._wake.wait(timeout=interval)
            self._wake.clear()
            if woken:
                # A wake means the watchlist/settings changed → refresh stocks now.
                force_stocks = True
