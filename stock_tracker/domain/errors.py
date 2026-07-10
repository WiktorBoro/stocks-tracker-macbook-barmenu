"""Domain-level exception hierarchy.

Providers and services raise these; the presentation layer translates them into
user-facing messages / HTTP status codes.
"""
from __future__ import annotations


class StockTrackerError(Exception):
    """Base class for every error this application raises on purpose."""


class ProviderError(StockTrackerError):
    """A data provider failed to return usable data."""


class ThrottledError(ProviderError):
    """The upstream provider is rate-limiting us; back off and keep last-known data."""


class SymbolNotFoundError(ProviderError):
    """The requested symbol does not exist upstream."""

    def __init__(self, symbol: str):
        super().__init__(f"Symbol not found: {symbol}")
        self.symbol = symbol


class DuplicateInstrumentError(StockTrackerError):
    """The instrument is already on the watchlist."""

    def __init__(self, key: str):
        super().__init__(f"Instrument already tracked: {key}")
        self.key = key


class ValidationError(StockTrackerError):
    """User-supplied input was invalid."""
