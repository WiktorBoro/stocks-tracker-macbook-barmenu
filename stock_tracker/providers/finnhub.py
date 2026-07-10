"""Finnhub provider (optional stock fallback).

Active only when an API key is configured (in settings or the ``FINNHUB_API_KEY``
env var). Finnhub gives real-time US quotes with the daily % change and a
name/symbol search — a robust backup for when Yahoo throttles us.

Free tier is 60 requests/min; a shared :class:`RateLimitGate` backs off on 429.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, List, Optional

import requests

from ..domain.errors import ProviderError, SymbolNotFoundError, ThrottledError
from ..domain.models import AssetType, Instrument, Quote, SearchResult
from .base import InstrumentSearchProvider, PriceProvider, make_session
from .ratelimit import RateLimitGate

log = logging.getLogger(__name__)

_QUOTE_URL = "https://finnhub.io/api/v1/quote"
_SEARCH_URL = "https://finnhub.io/api/v1/search"

# Finnhub search "type" values we treat as tradable stock-like instruments.
_STOCK_TYPES = {"Common Stock", "ETP", "ETF", "ADR", "REIT", "", "Equity"}


class FinnhubClient:
    def __init__(
        self,
        key_getter: Callable[[], str],
        session: Optional[requests.Session] = None,
        timeout: float = 8.0,
        gate: Optional[RateLimitGate] = None,
    ) -> None:
        self._key_getter = key_getter
        self._session = session or make_session()
        self._timeout = timeout
        self.gate = gate or RateLimitGate()

    @property
    def configured(self) -> bool:
        return bool((self._key_getter() or "").strip())

    def get_json(self, url: str, params: dict) -> dict:
        key = (self._key_getter() or "").strip()
        if not key:
            raise ProviderError("Finnhub API key not configured")
        if not self.gate.allowed():
            raise ThrottledError()
        query = dict(params)
        query["token"] = key
        try:
            resp = self._session.get(url, params=query, timeout=self._timeout)
        except requests.RequestException as exc:
            raise ProviderError(str(exc)) from exc
        if resp.status_code == 429:
            self.gate.note_throttled()
            raise ThrottledError()
        if resp.status_code in (401, 403):
            raise ProviderError("Finnhub rejected the API key")
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError("Non-JSON response from Finnhub") from exc
        self.gate.note_success()
        return data


class FinnhubProvider(PriceProvider):
    asset_type = AssetType.STOCK

    def __init__(
        self,
        key_getter: Optional[Callable[[], str]] = None,
        client: Optional[FinnhubClient] = None,
        max_workers: int = 6,
    ) -> None:
        if client is None:
            if key_getter is None:
                raise ValueError("FinnhubProvider needs a key_getter or client")
            client = FinnhubClient(key_getter)
        self._client = client
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="finnhub")

    def fetch(self, instruments: List[Instrument]) -> List[Quote]:
        if not instruments or not self._client.configured:
            return []
        futures = {self._pool.submit(self._fetch_one, ins): ins for ins in instruments}
        out: List[Quote] = []
        for future in as_completed(futures):
            ins = futures[future]
            try:
                quote = future.result()
                if quote is not None:
                    out.append(quote)
            except ThrottledError:
                pass
            except Exception as exc:  # noqa: BLE001
                log.warning("Finnhub fetch failed for %s: %s", ins.symbol, exc)
        return out

    def _fetch_one(self, instrument: Instrument) -> Optional[Quote]:
        data = self._client.get_json(_QUOTE_URL, {"symbol": instrument.provider_symbol})
        price = data.get("c")
        percent = data.get("dp")
        prev = data.get("pc")
        # Finnhub returns all-zeros for an unknown symbol.
        if not price and not prev:
            return None
        if percent is None and price is not None and prev:
            percent = (float(price) - float(prev)) / float(prev) * 100.0
        if price is None or percent is None:
            return None
        return Quote(instrument, float(price), float(percent), "USD", time.time(), source="finnhub")


class FinnhubSearchProvider(InstrumentSearchProvider):
    asset_type = AssetType.STOCK

    def __init__(
        self,
        key_getter: Optional[Callable[[], str]] = None,
        client: Optional[FinnhubClient] = None,
    ) -> None:
        if client is None:
            if key_getter is None:
                raise ValueError("FinnhubSearchProvider needs a key_getter or client")
            client = FinnhubClient(key_getter)
        self._client = client

    def search(self, query: str, limit: int = 8) -> List[SearchResult]:
        query = query.strip()
        if not query or not self._client.configured:
            return []
        try:
            data = self._client.get_json(_SEARCH_URL, {"q": query})
        except (ThrottledError, ProviderError) as exc:
            log.warning("Finnhub search failed for %r: %s", query, exc)
            return []
        results: List[SearchResult] = []
        for item in (data or {}).get("result") or []:
            symbol = item.get("symbol")
            if not symbol or "." in symbol:  # skip foreign-exchange dotted symbols
                continue
            if item.get("type") not in _STOCK_TYPES:
                continue
            results.append(
                SearchResult(
                    symbol=symbol,
                    name=item.get("description") or symbol,
                    asset_type=AssetType.STOCK,
                    exchange="",
                )
            )
            if len(results) >= limit:
                break
        return results

    def validate(self, symbol: str, quote_currency: str = "") -> SearchResult:
        symbol = symbol.strip().upper()
        if not self._client.configured:
            raise SymbolNotFoundError(symbol)
        for result in self.search(symbol, limit=15):
            if result.symbol.upper() == symbol:
                return result
        # Confirm via a direct quote (non-zero price ⇒ real symbol).
        try:
            data = self._client.get_json(_QUOTE_URL, {"symbol": symbol})
        except (ThrottledError, ProviderError) as exc:
            raise SymbolNotFoundError(symbol) from exc
        if data.get("c"):
            return SearchResult(symbol=symbol, name=symbol, asset_type=AssetType.STOCK)
        raise SymbolNotFoundError(symbol)
