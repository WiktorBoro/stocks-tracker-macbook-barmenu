"""Application-wide constants and filesystem locations.

Kept deliberately tiny and dependency-free so any layer may import it.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

APP_NAME = "StockTracker"

# A browser-like UA keeps the (unofficial) Yahoo Finance endpoints happy.
HTTP_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def config_dir() -> Path:
    """Directory where user configuration lives.

    Honours ``STOCK_TRACKER_HOME`` for tests / power users, otherwise the
    conventional macOS Application Support location.
    """
    override = os.environ.get("STOCK_TRACKER_HOME")
    if override:
        return Path(override).expanduser()
    return Path.home() / "Library" / "Application Support" / APP_NAME


def config_path() -> Path:
    return config_dir() / "config.json"


def configure_logging() -> None:
    level = os.environ.get("STOCK_TRACKER_LOG", "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
