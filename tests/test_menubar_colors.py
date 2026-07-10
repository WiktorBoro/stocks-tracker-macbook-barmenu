"""Colour-mapping tests for the menu-bar title (macOS only — needs AppKit)."""
import pytest

pytest.importorskip("AppKit")
pytest.importorskip("rumps")

from AppKit import NSForegroundColorAttributeName, NSBackgroundColorAttributeName  # noqa: E402
from stock_tracker.ui.menubar_app import (  # noqa: E402
    _build_attributed, _bg_for, _fg_for, _menu_font,
)
from stock_tracker.ui.renderers import Segment  # noqa: E402


def _rgb(color):
    if color is None:
        return None
    c = color.colorUsingColorSpaceName_("NSCalibratedRGBColorSpace")
    return (round(c.redComponent(), 2), round(c.greenComponent(), 2), round(c.blueComponent(), 2))


def test_tone_colours():
    up = _rgb(_fg_for("up"))
    down = _rgb(_fg_for("down"))
    assert up[1] > up[0] and up[1] > up[2]      # green dominant
    assert down[0] > down[1] and down[0] > down[2]  # red dominant
    assert _bg_for("up") is None and _bg_for("down") is None
    # Flash tones carry a coloured background with white text.
    assert _bg_for("flash_up") is not None
    assert _bg_for("flash_down") is not None
    assert _rgb(_fg_for("flash_up")) == (1.0, 1.0, 1.0)


def test_build_attributed_assigns_per_segment_colours():
    segs = [Segment("AAA ", "up"), Segment("BBB ", "down"), Segment("CCC", "flash_up")]
    attr = _build_attributed(segs, _menu_font())
    assert attr.string() == "AAA BBB CCC"
    # Walk the effective ranges and confirm each segment got its own colour.
    seen = []
    i = 0
    while i < attr.length():
        attrs, rng = attr.attributesAtIndex_effectiveRange_(i, None)
        text = attr.string()[rng.location : rng.location + rng.length]
        seen.append((text, _rgb(attrs.get(NSForegroundColorAttributeName)),
                     _rgb(attrs.get(NSBackgroundColorAttributeName))))
        i = rng.location + rng.length
    assert seen[0][0] == "AAA " and seen[0][2] is None          # up: no bg
    assert seen[1][0] == "BBB " and seen[1][2] is None          # down: no bg
    assert seen[2][0] == "CCC" and seen[2][2] is not None       # flash: has bg
