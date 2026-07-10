from stock_tracker.domain.models import AppSettings, DisplayMode
from stock_tracker.ui.renderers import (
    PLACEHOLDER,
    BatchRenderer,
    PinnedRenderer,
    RotateRenderer,
    Segment,
    TickerRenderer,
    TitleRenderer,
)


def _cells(*pairs):
    return [Segment(text, tone) for text, tone in pairs]


def _text(segments):
    return "".join(s.text for s in segments)


def test_rotate_advances_after_interval():
    r = RotateRenderer()
    cells = _cells(("A", "up"), ("B", "down"), ("C", "flat"))
    assert _text(r.render(cells, now=0.0, interval=4.0)) == "A"
    assert _text(r.render(cells, now=3.9, interval=4.0)) == "A"
    assert _text(r.render(cells, now=4.0, interval=4.0)) == "B"
    assert _text(r.render(cells, now=8.0, interval=4.0)) == "C"
    assert _text(r.render(cells, now=12.0, interval=4.0)) == "A"


def test_rotate_preserves_tone():
    r = RotateRenderer()
    cells = _cells(("A", "up"))
    out = r.render(cells, now=0.0, interval=4.0)
    assert out == [Segment("A", "up")]


def test_rotate_empty_is_placeholder():
    r = RotateRenderer()
    assert r.render([], now=0.0, interval=4.0) == [Segment(PLACEHOLDER, "flat")]


def test_ticker_window_length_and_scroll():
    r = TickerRenderer()
    cells = _cells(("AAA", "up"), ("BBB", "down"), ("CCC", "up"), ("DDD", "flat"))
    first = r.render(cells, now=0.0, speed_cps=10.0, window=6)
    assert len(_text(first)) == 6
    later = r.render(cells, now=1.0, speed_cps=10.0, window=6)
    assert len(_text(later)) == 6
    assert _text(later) != _text(first)  # scrolled


def test_ticker_keeps_tones_in_window():
    r = TickerRenderer()
    cells = _cells(("AAA", "up"), ("BBB", "down"))
    out = r.render(cells, now=0.0, speed_cps=0.0, window=100)
    # No scroll (speed 0, strip < window) → starts with the up-toned "AAA".
    assert out[0] == Segment("AAA", "up")
    tones = {s.tone for s in out}
    assert "up" in tones and "down" in tones and "flat" in tones  # separators are flat


def test_batch_shows_page_and_advances():
    r = BatchRenderer()
    cells = _cells(("A", "up"), ("B", "down"), ("C", "flat"), ("D", "up"), ("E", "down"))
    # size 3 → page 0 = A,B,C ; page 1 = D,E (remainder)
    page0 = r.render(cells, now=0.0, interval=5.0, size=3)
    assert [s.text for s in page0 if s.tone != "flat" or s.text.strip()] == ["A", "B", "C"]
    # still page 0 before interval
    assert r.render(cells, now=4.9, interval=5.0, size=3)[0].text == "A"
    # advance to page 1 (remainder of 2)
    page1 = r.render(cells, now=5.0, interval=5.0, size=3)
    texts = [s.text for s in page1 if s.text.strip()]
    assert texts == ["D", "E"]
    # wraps back to page 0
    assert r.render(cells, now=10.0, interval=5.0, size=3)[0].text == "A"


def test_batch_smaller_than_size_shows_all():
    r = BatchRenderer()
    cells = _cells(("A", "up"), ("B", "down"))
    out = r.render(cells, now=0.0, interval=5.0, size=3)
    assert [s.text for s in out if s.text.strip()] == ["A", "B"]


def test_batch_empty_is_placeholder():
    assert BatchRenderer().render([], now=0.0, interval=5.0, size=3) == [Segment(PLACEHOLDER, "flat")]


def test_pinned_selects_primary():
    r = PinnedRenderer()
    cells = _cells(("A", "up"), ("B", "down"), ("C", "flat"))
    assert r.render(cells, primary_index=1) == [Segment("B", "down")]
    assert r.render(cells, primary_index=None) == [Segment("A", "up")]
    assert r.render(cells, primary_index=99) == [Segment("A", "up")]


def test_title_renderer_dispatch():
    tr = TitleRenderer()
    cells = _cells(("A", "up"), ("B", "down"))
    pinned = AppSettings(display_mode=DisplayMode.PINNED)
    assert _text(tr.render(cells, now=0.0, settings=pinned, primary_index=1)) == "B"
    ticker = AppSettings(display_mode=DisplayMode.TICKER, ticker_window=6, ticker_speed_cps=10)
    assert len(_text(tr.render(cells, now=0.0, settings=ticker, primary_index=0))) <= 6
