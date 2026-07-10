"""Binance provider (crypto).

* ``/api/v3/ticker/24hr`` — last price + 24h % change, batchable in one request
* ``/api/v3/exchangeInfo`` — the tradable symbol universe (for search/validation)

No API key required. "Daily" change for crypto is the rolling 24h window, which
is the conventional interpretation for a 24/7 market.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Dict, List, Optional, Tuple

import requests

from ..domain.errors import ProviderError, SymbolNotFoundError
from ..domain.models import AssetType, Instrument, Quote, SearchResult
from .base import InstrumentSearchProvider, PriceProvider, make_session

log = logging.getLogger(__name__)

_TICKER_URL = "https://api.binance.com/api/v3/ticker/24hr"
_EXCHANGE_INFO_URL = "https://api.binance.com/api/v3/exchangeInfo"

# Quote assets we consider "stablecoin priced". USDT is the default and by far
# the most liquid; the others are offered as fallbacks in search.
_PREFERRED_QUOTES = ("USDT", "USDC", "FDUSD", "BUSD", "TUSD")

# Cap the per-symbol fallback so a batch failure can never fan out into an
# unbounded burst of requests (which would deepen a rate-limit or block a poll
# cycle for N * timeout seconds).
_MAX_FALLBACK_REQUESTS = 30


class BinanceProvider(PriceProvider):
    asset_type = AssetType.CRYPTO

    def __init__(
        self,
        session: Optional[requests.Session] = None,
        timeout: float = 8.0,
    ) -> None:
        self._session = session or make_session()
        self._timeout = timeout

    def fetch(self, instruments: List[Instrument]) -> List[Quote]:
        if not instruments:
            return []
        by_symbol: Dict[str, Instrument] = {ins.provider_symbol: ins for ins in instruments}
        rows = self._fetch_rows(list(by_symbol.keys()))
        quotes: List[Quote] = []
        now = time.time()
        for row in rows:
            instrument = by_symbol.get(row.get("symbol", ""))
            if instrument is None:
                continue
            try:
                price = float(row["lastPrice"])
                change_percent = float(row["priceChangePercent"])
            except (KeyError, ValueError, TypeError) as exc:
                log.warning("Binance row parse failed for %s: %s", row.get("symbol"), exc)
                continue
            quotes.append(
                Quote(
                    instrument=instrument,
                    price=price,
                    change_percent=change_percent,
                    currency=instrument.quote_currency,
                    timestamp=now,
                    source="binance",
                )
            )
        return quotes

    def _fetch_rows(self, symbols: List[str]) -> List[dict]:
        """Fetch 24h ticker rows, batching when possible.

        A single invalid symbol makes Binance reject the whole batch with HTTP
        400 — *only* that case warrants isolating the bad symbol via per-symbol
        requests. For a 429 (rate-limit), 5xx or a timeout we must NOT fan out
        into N more requests: that would amplify the rate-limit (risking an IP
        ban) or block the poll cycle for N * timeout seconds. In those cases we
        return nothing and let the store keep the last-known (stale) quotes.
        """
        try:
            return self._batch(symbols)
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status == 400:
                return self._fallback_per_symbol(symbols)
            log.warning("Binance batch HTTP %s; keeping last-known quotes", status)
            return []
        except requests.RequestException as exc:
            log.warning("Binance batch failed (%s); keeping last-known quotes", exc)
            return []

    def _fallback_per_symbol(self, symbols: List[str]) -> List[dict]:
        rows: List[dict] = []
        for symbol in symbols[:_MAX_FALLBACK_REQUESTS]:
            try:
                rows.append(self._single(symbol))
            except Exception as exc:  # noqa: BLE001 - isolate one bad symbol
                log.warning("Binance fetch failed for %s: %s", symbol, exc)
        if len(symbols) > _MAX_FALLBACK_REQUESTS:
            log.warning(
                "Binance fallback capped at %d of %d symbols",
                _MAX_FALLBACK_REQUESTS, len(symbols),
            )
        return rows

    def _batch(self, symbols: List[str]) -> List[dict]:
        params = {"symbols": json.dumps(symbols, separators=(",", ":"))}
        resp = self._session.get(_TICKER_URL, params=params, timeout=self._timeout)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, list) else [data]

    def _single(self, symbol: str) -> dict:
        resp = self._session.get(_TICKER_URL, params={"symbol": symbol}, timeout=self._timeout)
        resp.raise_for_status()
        return resp.json()


class BinanceSearchProvider(InstrumentSearchProvider):
    asset_type = AssetType.CRYPTO

    def __init__(
        self,
        session: Optional[requests.Session] = None,
        timeout: float = 8.0,
        cache_ttl: float = 3600.0,
    ) -> None:
        self._session = session or make_session()
        self._timeout = timeout
        self._cache_ttl = cache_ttl
        self._lock = threading.Lock()
        # base symbol -> list of available quote assets (e.g. "BTC" -> ["USDT", ...])
        self._pairs: Dict[str, List[str]] = {}
        self._loaded_at = 0.0

    def _ensure_loaded(self) -> None:
        with self._lock:
            if self._pairs and (time.time() - self._loaded_at) < self._cache_ttl:
                return
            resp = self._session.get(_EXCHANGE_INFO_URL, timeout=self._timeout)
            resp.raise_for_status()
            symbols = (resp.json() or {}).get("symbols") or []
            pairs: Dict[str, List[str]] = {}
            for entry in symbols:
                if entry.get("status") != "TRADING":
                    continue
                quote = entry.get("quoteAsset", "")
                if quote not in _PREFERRED_QUOTES:
                    continue
                base = entry.get("baseAsset", "")
                if not base:
                    continue
                pairs.setdefault(base, [])
                if quote not in pairs[base]:
                    pairs[base].append(quote)
            # Keep the preferred-quote ordering deterministic.
            for base, quotes in pairs.items():
                quotes.sort(key=_PREFERRED_QUOTES.index)
            self._pairs = pairs
            self._loaded_at = time.time()

    def search(self, query: str, limit: int = 8) -> List[SearchResult]:
        query = query.strip().upper()
        if not query:
            return []
        try:
            self._ensure_loaded()
        except Exception as exc:  # noqa: BLE001
            log.warning("Binance exchangeInfo load failed: %s", exc)
            return []
        starts: List[SearchResult] = []
        contains: List[SearchResult] = []
        for base in self._pairs:
            if base == query or base.startswith(query):
                starts.append(self._result_for(base))
            elif query in base:
                contains.append(self._result_for(base))
        starts.sort(key=lambda r: (len(r.symbol), r.symbol))
        contains.sort(key=lambda r: (len(r.symbol), r.symbol))
        return (starts + contains)[:limit]

    def validate(self, symbol: str, quote_currency: str = "") -> SearchResult:
        symbol = symbol.strip().upper()
        quote_currency = (quote_currency or "").strip().upper()
        try:
            self._ensure_loaded()
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"Could not reach Binance to validate {symbol}") from exc
        quotes = self._pairs.get(symbol)
        if not quotes:
            raise SymbolNotFoundError(symbol)
        if quote_currency and quote_currency not in quotes:
            raise SymbolNotFoundError(f"{symbol}{quote_currency}")
        chosen = quote_currency or quotes[0]
        return SearchResult(
            symbol=symbol,
            name=symbol,
            asset_type=AssetType.CRYPTO,
            exchange="Binance",
            quote_currency=chosen,
        )

    def _result_for(self, base: str) -> SearchResult:
        quotes = self._pairs.get(base) or ["USDT"]
        return SearchResult(
            symbol=base,
            name=base,
            asset_type=AssetType.CRYPTO,
            exchange="Binance",
            quote_currency=quotes[0],
        )
