"""Playful market-mood helpers for the dropdown menu (pure logic)."""
from __future__ import annotations

from typing import Tuple

FORTUNES = [
    "Buy the dip 📉",
    "Number go up ⬆️",
    "This is the way 🚀",
    "Zoom out 🔭",
    "Not financial advice 🤷",
    "Diamond hands 💎🙌",
    "Stay humble, stack sats ⛏️",
    "HODL 🪨",
    "Patience is a position ⏳",
    "The trend is your friend 📈",
    "Time in the market beats timing the market ⏱️",
    "It's just a paper loss until you sell 📄",
    "Be greedy when others are fearful 😱",
    "Bulls and bears make money; pigs get slaughtered 🐷",
    "To the moon 🌕 (eventually)",
    "Touch grass, check charts later 🌱",
]


def vibe_label(ups: int, downs: int) -> Tuple[str, str]:
    """(emoji, word) summarising the watchlist mood."""
    if ups > downs:
        return "🐂", "Bullish"
    if downs > ups:
        return "🐻", "Bearish"
    return "🦀", "Crab market"


def vibe_bar(ups: int, downs: int, width: int = 8) -> str:
    """A proportional 🟩/🟥 bar of up-vs-down instruments."""
    total = ups + downs
    if total == 0:
        return "⬜" * width
    up_blocks = round(ups / total * width)
    up_blocks = max(0, min(width, up_blocks))
    return "🟩" * up_blocks + "🟥" * (width - up_blocks)


def fortune_for(now: float, interval: float = 30.0) -> str:
    """A fortune that rotates every ``interval`` seconds."""
    return FORTUNES[int(now // interval) % len(FORTUNES)]
