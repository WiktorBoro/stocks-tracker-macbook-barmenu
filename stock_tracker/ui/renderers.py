"""Menu-bar title renderers — one per display mode.

Renderers work on *styled segments* (text + tone) rather than plain strings, so
the menu bar can colour each instrument green/red by its daily change and flash
it on a price update. The caller computes each cell's tone (including any active
flash) and passes the cells in; renderers only select/scroll them.

Each renderer is a small state machine driven by a monotonic ``now`` supplied by
the caller on every render tick. No rumps, no wall-clock lookups — fully testable.
"""
from __future__ import annotations

from collections import namedtuple
from typing import List, Optional

from ..domain.models import AppSettings, DisplayMode

# A run of text sharing one tone. tone ∈ {"up","down","flat","flash_up","flash_down"}.
Segment = namedtuple("Segment", ["text", "tone"])

PLACEHOLDER = "📈 Add symbols…"
_PLACEHOLDER = [Segment(PLACEHOLDER, "flat")]


def _coalesce(chars: List[tuple]) -> List[Segment]:
    """Merge a list of (char, tone) into runs of equal tone."""
    segments: List[Segment] = []
    for char, tone in chars:
        if segments and segments[-1].tone == tone:
            segments[-1] = Segment(segments[-1].text + char, tone)
        else:
            segments.append(Segment(char, tone))
    return segments


class RotateRenderer:
    """Shows one cell at a time, advancing every ``interval`` seconds."""

    def __init__(self) -> None:
        self._index = 0
        self._last_switch: Optional[float] = None

    def render(self, cells: List[Segment], now: float, interval: float) -> List[Segment]:
        if not cells:
            self._last_switch = None
            return _PLACEHOLDER
        if self._last_switch is None:
            self._last_switch = now
        if now - self._last_switch >= interval:
            self._index += 1
            self._last_switch = now
        self._index %= len(cells)
        return [cells[self._index]]


class TickerRenderer:
    """A news-style marquee: all cells joined into a strip that scrolls left."""

    SEPARATOR = "     "

    def __init__(self) -> None:
        self._offset = 0.0
        self._last_now: Optional[float] = None

    def render(self, cells: List[Segment], now: float, speed_cps: float, window: int) -> List[Segment]:
        if not cells:
            self._last_now = None
            self._offset = 0.0
            return _PLACEHOLDER
        if self._last_now is None:
            self._last_now = now
        dt = max(0.0, now - self._last_now)
        self._last_now = now
        self._offset += speed_cps * dt

        # Expand to per-character (char, tone), with flat separators between cells.
        strip: List[tuple] = []
        for cell in cells:
            for char in cell.text:
                strip.append((char, cell.tone))
            for char in self.SEPARATOR:
                strip.append((char, "flat"))

        if len(strip) <= window:
            self._offset = 0.0
            return _coalesce(strip)
        start = int(self._offset) % len(strip)
        doubled = strip + strip
        return _coalesce(doubled[start : start + window])


class BatchRenderer:
    """Shows a page of N cells at a time, advancing to the next page on an
    interval. The last page shows whatever remainder is left (< N)."""

    SEPARATOR = "   "

    def __init__(self) -> None:
        self._page = 0
        self._last_switch: Optional[float] = None

    def render(self, cells: List[Segment], now: float, interval: float, size: int) -> List[Segment]:
        if not cells:
            self._last_switch = None
            return _PLACEHOLDER
        size = max(1, size)
        num_pages = (len(cells) + size - 1) // size
        if self._last_switch is None:
            self._last_switch = now
        if now - self._last_switch >= interval:
            self._page += 1
            self._last_switch = now
        self._page %= num_pages
        start = self._page * size
        page = cells[start : start + size]
        out: List[Segment] = []
        for index, cell in enumerate(page):
            if index > 0:
                out.append(Segment(self.SEPARATOR, "flat"))
            out.append(cell)
        return out


class PinnedRenderer:
    """Shows a single fixed cell (the primary), or the first cell as fallback."""

    def render(self, cells: List[Segment], primary_index: Optional[int]) -> List[Segment]:
        if not cells:
            return _PLACEHOLDER
        if primary_index is None or not (0 <= primary_index < len(cells)):
            return [cells[0]]
        return [cells[primary_index]]


class TitleRenderer:
    """Dispatches to the active renderer based on the current display mode."""

    def __init__(self) -> None:
        self._rotate = RotateRenderer()
        self._batch = BatchRenderer()
        self._ticker = TickerRenderer()
        self._pinned = PinnedRenderer()

    def render(
        self,
        cells: List[Segment],
        now: float,
        settings: AppSettings,
        primary_index: Optional[int],
    ) -> List[Segment]:
        mode = settings.display_mode
        if mode is DisplayMode.TICKER:
            return self._ticker.render(cells, now, settings.ticker_speed_cps, settings.ticker_window)
        if mode is DisplayMode.PINNED:
            return self._pinned.render(cells, primary_index)
        if mode is DisplayMode.BATCH:
            return self._batch.render(cells, now, settings.rotate_interval_sec, settings.batch_size)
        return self._rotate.render(cells, now, settings.rotate_interval_sec)
