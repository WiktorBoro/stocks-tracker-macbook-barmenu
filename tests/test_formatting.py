import time

from stock_tracker.domain.models import AssetType, Instrument, Quote
from stock_tracker.ui.formatting import (
    format_cell,
    format_menu_line,
    format_percent,
    format_price,
    reaction_emoji,
)


def test_format_price_scales_decimals():
    assert format_price(12345.678) == "12,345.68"
    assert format_price(313.39) == "313.39"
    assert format_price(0.5432) == "0.5432"
    assert format_price(0.00001234) == "0.000012"


def test_format_percent_arrows():
    assert format_percent(1.55).startswith("▲")
    assert format_percent(-2.0).startswith("▼")
    assert "2.00%" in format_percent(-2.0)


def _instrument():
    return Instrument(symbol="AAPL", asset_type=AssetType.STOCK, display_name="Apple Inc.")


def test_format_cell_fresh():
    now = time.time()
    q = Quote(_instrument(), price=313.39, change_percent=0.88, currency="USD", timestamp=now)
    cell = format_cell(q, _instrument(), now)
    assert cell == "AAPL 313.39 ▲0.88%"


def test_format_cell_stale_marker():
    now = time.time()
    q = Quote(_instrument(), price=313.39, change_percent=0.88, currency="USD", timestamp=now - 45)
    cell = format_cell(q, _instrument(), now)
    assert cell.endswith("·")


def test_format_cell_no_quote():
    now = time.time()
    assert format_cell(None, _instrument(), now) == "AAPL –"


def test_reaction_emoji_scale():
    assert reaction_emoji(6) == "🚀"
    assert reaction_emoji(-6) == "💀"
    assert reaction_emoji(1.5) == "📈"
    assert reaction_emoji(-1.5) == "📉"
    assert reaction_emoji(0.05) == "🦀"


def test_format_cell_with_emoji_and_price_override():
    now = time.time()
    q = Quote(_instrument(), price=313.39, change_percent=6.0, currency="USD", timestamp=now)
    cell = format_cell(q, _instrument(), now, price_override=999.5, emoji="🚀")
    assert cell.startswith("🚀 ")
    assert "999.50" in cell        # uses the override, not the quote price


def test_menu_line_colour_dot():
    now = time.time()
    up = Quote(_instrument(), 313.39, 1.0, "USD", now)
    down = Quote(_instrument(), 313.39, -1.0, "USD", now)
    assert format_menu_line(up, _instrument(), now).startswith("\U0001f7e2")
    assert format_menu_line(down, _instrument(), now).startswith("\U0001f534")
