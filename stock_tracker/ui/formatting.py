"""Pure formatting helpers for turning quotes into display strings.

No rumps / no I/O here so it can be unit-tested in isolation.
"""
from __future__ import annotations

from typing import Optional

from ..domain.models import Instrument, Quote

UP_ARROW = "▲"    # ▲
DOWN_ARROW = "▼"  # ▼
FLAT_DASH = "–"   # –

STALE_AFTER_SEC = 30.0


def format_price(price: float) -> str:
    """Format a price with a sensible number of decimals for its magnitude."""
    magnitude = abs(price)
    if magnitude >= 1000:
        return f"{price:,.2f}"
    if magnitude >= 1:
        return f"{price:.2f}"
    if magnitude >= 0.01:
        return f"{price:.4f}"
    if magnitude > 0:
        return f"{price:.6f}"
    return "0.00"


def format_percent(change_percent: float) -> str:
    arrow = UP_ARROW if change_percent >= 0 else DOWN_ARROW
    return f"{arrow}{abs(change_percent):.2f}%"


def tone_for(quote: Optional[Quote]) -> str:
    """The daily-change tone used to colour a menu-bar cell."""
    if quote is None:
        return "flat"
    return "up" if quote.change_percent >= 0 else "down"


def reaction_emoji(change_percent: float) -> str:
    """A playful mood emoji for a daily change."""
    if change_percent >= 5:
        return "🚀"
    if change_percent <= -5:
        return "💀"
    if change_percent > 0.1:
        return "📈"
    if change_percent < -0.1:
        return "📉"
    return "🦀"  # roughly flat → crab market


def format_cell(
    quote: Optional[Quote],
    instrument: Instrument,
    now: float,
    price_override: Optional[float] = None,
    emoji: Optional[str] = None,
) -> str:
    """A compact menu-bar cell, e.g. ``AAPL 313.39 ▲1.55%``.

    ``price_override`` lets the caller show an animated (odometer) price instead
    of the quote's; ``emoji`` prepends a mood reaction.
    """
    symbol = instrument.symbol
    if quote is None:
        text = f"{symbol} {FLAT_DASH}"
    else:
        price = quote.price if price_override is None else price_override
        text = f"{symbol} {format_price(price)} {format_percent(quote.change_percent)}"
        if quote.age(now) > STALE_AFTER_SEC:
            text = f"{text} ·"  # trailing middle dot marks a stale quote
    if emoji:
        text = f"{emoji} {text}"
    return text


def format_menu_line(quote: Optional[Quote], instrument: Instrument, now: float) -> str:
    """A richer line for the dropdown menu, prefixed with a colour dot."""
    name = instrument.display_name or instrument.symbol
    if quote is None:
        return f"⚪ {instrument.symbol}  {FLAT_DASH}  ({name})"
    dot = "\U0001f7e2" if quote.is_up else "\U0001f534"  # 🟢 / 🔴
    body = f"{instrument.symbol}  {format_price(quote.price)} {quote.currency}  {format_percent(quote.change_percent)}"
    if quote.age(now) > STALE_AFTER_SEC:
        body += "  (stale)"
    return f"{dot} {body}"
