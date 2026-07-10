"""The macOS menu-bar controller (rumps).

Read path (fast, main thread): a 0.2s timer recomputes the status-bar title from
the latest cached quotes. The title is a *coloured* attributed string — each
instrument is green/red by its daily change, and flashes (background highlight)
for a moment when its price ticks up/down on a refresh.
Command path: menu clicks and the web UI both funnel through :class:`AppFacade`.
The dropdown menu is only rebuilt when the watchlist/settings version changes.
"""
from __future__ import annotations

import logging
import time
import webbrowser
from datetime import datetime, timezone
from typing import Callable, List, Optional

import rumps
from AppKit import (
    NSBackgroundColorAttributeName,
    NSColor,
    NSFont,
    NSFontAttributeName,
    NSForegroundColorAttributeName,
)
from Foundation import NSAttributedString, NSMutableAttributedString

from ..domain.markets import instrument_visible
from ..domain.models import DisplayMode
from ..services.facade import AppFacade
from ..services.notifier import ChangeNotifier
from ..services.quote_store import QuoteStore
from ..services.settings_service import SettingsService
from ..services.watchlist_service import WatchlistService
from .flash import FlashTracker
from .formatting import format_cell, format_menu_line, reaction_emoji, tone_for
from .odometer import Odometer
from .renderers import Segment, TitleRenderer
from .vibe import fortune_for, vibe_bar, vibe_label

log = logging.getLogger(__name__)

_MODE_LABELS = {
    DisplayMode.ROTATE: "Rotate (one at a time)",
    DisplayMode.BATCH: "Batch (a few at a time)",
    DisplayMode.TICKER: "Ticker (marquee)",
    DisplayMode.PINNED: "Pinned (primary only)",
}

TITLE_TICK_SEC = 0.05  # ~20 fps so the marquee scrolls smoothly
MENU_TICK_SEC = 0.5

_MENU_FONT = None


def _menu_font():
    global _MENU_FONT
    if _MENU_FONT is None:
        _MENU_FONT = NSFont.menuBarFontOfSize_(0)
    return _MENU_FONT


def _fg_for(tone: str):
    if tone == "up":
        return NSColor.systemGreenColor()
    if tone == "down":
        return NSColor.systemRedColor()
    if tone in ("flash_up", "flash_down"):
        return NSColor.whiteColor()
    return NSColor.labelColor()


def _bg_for(tone: str):
    if tone == "flash_up":
        return NSColor.systemGreenColor()
    if tone == "flash_down":
        return NSColor.systemRedColor()
    return None


def _build_attributed(segments: List[Segment], font):
    result = NSMutableAttributedString.alloc().init()
    for seg in segments:
        attrs = {NSFontAttributeName: font, NSForegroundColorAttributeName: _fg_for(seg.tone)}
        bg = _bg_for(seg.tone)
        if bg is not None:
            attrs[NSBackgroundColorAttributeName] = bg
        result.appendAttributedString_(
            NSAttributedString.alloc().initWithString_attributes_(seg.text, attrs)
        )
    return result


class MenuBarController(rumps.App):
    def __init__(
        self,
        facade: AppFacade,
        watchlist: WatchlistService,
        settings: SettingsService,
        quote_store: QuoteStore,
        notifier: ChangeNotifier,
        settings_url: str,
        on_quit: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(name="StockTracker", title="📈", quit_button=None)
        self._facade = facade
        self._watchlist = watchlist
        self._settings = settings
        self._quote_store = quote_store
        self._notifier = notifier
        self._settings_url = settings_url
        self._on_quit = on_quit
        self._title_renderer = TitleRenderer()
        self._flash = FlashTracker()
        self._odometer = Odometer()
        self._menu_version = -1
        self._last_sig = None       # skip redundant title updates (esp. at 20 fps)
        self._last_vibe_sig = None  # rebuild the menu when the mood/fortune changes

        self._rebuild_menu()

        self._timers = [
            rumps.Timer(self._on_title_tick, TITLE_TICK_SEC),
            rumps.Timer(self._on_menu_tick, MENU_TICK_SEC),
        ]
        for timer in self._timers:
            timer.start()

    # -- render loop -----------------------------------------------------
    def _on_title_tick(self, _timer) -> None:
        try:
            now = time.monotonic()
            wall = time.time()
            now_utc = datetime.now(timezone.utc)
            instruments = self._watchlist.list()
            quotes = self._quote_store.snapshot()
            settings = self._settings.get()

            visible: List = []
            cells: List[Segment] = []
            for ins in instruments:
                quote = quotes.get(ins.key())
                if quote is not None:
                    # Keep tracking price changes even while hidden, so the flash
                    # is correct when the instrument reappears.
                    self._flash.observe(ins.key(), quote.price, quote.timestamp, now)
                if not instrument_visible(ins, now_utc, settings.market_filter, settings.market_buffer_min):
                    continue
                price_override = None
                if settings.price_odometer and quote is not None:
                    price_override = self._odometer.value(ins.key(), quote.price, now)
                emoji = (reaction_emoji(quote.change_percent)
                         if settings.emoji_reactions and quote is not None else None)
                text = format_cell(quote, ins, wall, price_override=price_override, emoji=emoji)
                direction = self._flash.flash_dir(ins.key(), now)
                tone = ("flash_up" if direction > 0 else "flash_down") if direction != 0 else tone_for(quote)
                cells.append(Segment(text, tone))
                visible.append(ins)

            if not cells:
                # Instruments exist but every market is closed → quiet icon, not
                # the "add symbols" placeholder.
                if instruments:
                    self._apply_title([Segment("📈", "flat")])
                else:
                    self._apply_title(self._title_renderer.render([], now, settings, None))
                return

            primary_index = _primary_index(visible, settings.primary_key)
            segments = self._title_renderer.render(cells, now, settings, primary_index)
            self._apply_title(segments)
        except Exception:  # noqa: BLE001 - a render glitch must never crash the app
            log.exception("Title render failed")

    def _apply_title(self, segments: List[Segment]) -> None:
        # Skip redundant updates so the fast (20 fps) tick doesn't thrash the
        # status bar when nothing changed (rotate/pinned/batch between switches).
        signature = tuple((seg.text, seg.tone) for seg in segments)
        if signature == self._last_sig:
            return
        self._last_sig = signature

        button = None
        try:
            button = self._nsapp.nsstatusitem.button()
        except Exception:  # noqa: BLE001 - status item not ready yet
            button = None
        if button is not None:
            try:
                button.setAttributedTitle_(_build_attributed(segments, _menu_font()))
                return
            except Exception:  # noqa: BLE001
                log.exception("Attributed title failed; falling back to plain text")
        self.title = "".join(seg.text for seg in segments)

    def _on_menu_tick(self, _timer) -> None:
        if self._notifier.version != self._menu_version:
            self._rebuild_menu()
            return
        # Keep the mood/fortune fresh even without a watchlist/settings change.
        if self._settings.get().market_vibe and self._vibe_state() != self._last_vibe_sig:
            self._rebuild_menu()

    def _vibe_state(self):
        changes = [q.change_percent for q in self._quote_store.snapshot().values()]
        ups = sum(1 for c in changes if c >= 0)
        downs = sum(1 for c in changes if c < 0)
        return ups, downs, fortune_for(time.time())

    # -- menu ------------------------------------------------------------
    def _rebuild_menu(self) -> None:
        self._menu_version = self._notifier.version
        now = time.time()
        instruments = self._watchlist.list()
        quotes = self._quote_store.snapshot()
        settings = self._settings.get()

        self.menu.clear()
        seen: set = set()

        if not instruments:
            self.menu.add(rumps.MenuItem("No instruments yet"))
        else:
            for instrument in instruments:
                line = format_menu_line(quotes.get(instrument.key()), instrument, now)
                item = rumps.MenuItem(_unique(line, seen), callback=self._make_set_primary(instrument.key()))
                if instrument.key() == settings.primary_key:
                    item.state = 1
                self.menu.add(item)

        if settings.market_vibe:
            ups, downs, fortune = self._vibe_state()
            self._last_vibe_sig = (ups, downs, fortune)
            emoji, word = vibe_label(ups, downs)
            self.menu.add(rumps.separator)
            self.menu.add(rumps.MenuItem(
                _unique(f"{emoji} {word}   {vibe_bar(ups, downs)}   {ups}↑ {downs}↓", seen)))
            self.menu.add(rumps.MenuItem(_unique(f"🔮 {fortune}", seen)))
        else:
            self._last_vibe_sig = None

        self.menu.add(rumps.separator)

        mode_parent = rumps.MenuItem("Display mode")
        for mode in DisplayMode:
            sub = rumps.MenuItem(_MODE_LABELS[mode], callback=self._make_set_mode(mode))
            if settings.display_mode is mode:
                sub.state = 1
            mode_parent.add(sub)
        self.menu.add(mode_parent)

        self.menu.add(rumps.MenuItem("Add / Settings…", callback=self._open_settings))
        self.menu.add(rumps.MenuItem("Refresh now", callback=self._refresh_now))
        self.menu.add(rumps.separator)
        self.menu.add(rumps.MenuItem("Quit StockTracker", callback=self._quit))

    # -- callbacks -------------------------------------------------------
    def _make_set_primary(self, key: str) -> Callable:
        def handler(_sender) -> None:
            try:
                self._facade.set_primary(key)
            except Exception:  # noqa: BLE001
                log.exception("Set primary failed")
        return handler

    def _make_set_mode(self, mode: DisplayMode) -> Callable:
        def handler(_sender) -> None:
            try:
                self._facade.update_settings(display_mode=mode)
            except Exception:  # noqa: BLE001
                log.exception("Set display mode failed")
        return handler

    def _open_settings(self, _sender) -> None:
        webbrowser.open(self._settings_url)

    def _refresh_now(self, _sender) -> None:
        self._facade.refresh_now()

    def _quit(self, _sender) -> None:
        if self._on_quit is not None:
            try:
                self._on_quit()
            except Exception:  # noqa: BLE001
                log.exception("Shutdown hook failed")
        rumps.quit_application()


def _primary_index(instruments, primary_key: Optional[str]) -> Optional[int]:
    if not primary_key:
        return None
    for index, instrument in enumerate(instruments):
        if instrument.key() == primary_key:
            return index
    return None


def _unique(title: str, seen: set) -> str:
    """rumps keys menu items by title; guarantee uniqueness defensively."""
    candidate = title
    while candidate in seen:
        candidate += " "
    seen.add(candidate)
    return candidate
