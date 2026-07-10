"""Provider interfaces (ports).

The service layer talks to these abstractions only; concrete HTTP clients
(Yahoo, Binance) are swappable implementations. This is what keeps the data
source a detail rather than a hard dependency of the business logic.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import List

import requests

from ..config import HTTP_USER_AGENT
from ..domain.models import AssetType, Instrument, Quote, SearchResult


def make_session() -> requests.Session:
    """A pre-configured HTTP session shared by a provider instance."""
    session = requests.Session()
    session.headers.update({"User-Agent": HTTP_USER_AGENT, "Accept": "application/json"})
    return session


class PriceProvider(ABC):
    """Fetches live quotes for a single asset type."""

    asset_type: AssetType

    @abstractmethod
    def fetch(self, instruments: List[Instrument]) -> List[Quote]:
        """Return quotes for the given instruments.

        Implementations are best-effort: an instrument that cannot be fetched
        is simply omitted from the result rather than failing the whole batch.
        """
        raise NotImplementedError


class InstrumentSearchProvider(ABC):
    """Autocomplete / validation for a single asset type."""

    asset_type: AssetType

    @abstractmethod
    def search(self, query: str, limit: int = 8) -> List[SearchResult]:
        raise NotImplementedError

    @abstractmethod
    def validate(self, symbol: str, quote_currency: str = "") -> SearchResult:
        """Confirm a symbol exists, returning its resolved metadata.

        Raises :class:`SymbolNotFoundError` if it does not.
        """
        raise NotImplementedError
