"""Data-access layer: concrete providers for live prices and symbol search."""
from __future__ import annotations

from .base import InstrumentSearchProvider, PriceProvider, make_session
from .binance import BinanceProvider, BinanceSearchProvider
from .fallback import FallbackPriceProvider, FallbackSearchProvider
from .finnhub import FinnhubClient, FinnhubProvider, FinnhubSearchProvider
from .investing import (
    InvestingClient,
    InvestingMatch,
    InvestingPriceProvider,
    InvestingResolver,
    PolitePacer,
)
from .ratelimit import RateLimitGate
from .registry import ProviderRegistry, SearchRegistry
from .yahoo import YahooClient, YahooFinanceProvider, YahooSearchProvider

__all__ = [
    "InstrumentSearchProvider",
    "PriceProvider",
    "make_session",
    "BinanceProvider",
    "BinanceSearchProvider",
    "FallbackPriceProvider",
    "FallbackSearchProvider",
    "FinnhubClient",
    "FinnhubProvider",
    "FinnhubSearchProvider",
    "InvestingClient",
    "InvestingMatch",
    "InvestingPriceProvider",
    "InvestingResolver",
    "PolitePacer",
    "RateLimitGate",
    "YahooClient",
    "YahooFinanceProvider",
    "YahooSearchProvider",
    "ProviderRegistry",
    "SearchRegistry",
]
