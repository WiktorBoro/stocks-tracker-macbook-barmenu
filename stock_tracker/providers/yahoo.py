"""Yahoo Finance provider (stocks / ETFs / indices), key-less.

Yahoo fingerprints plain-Python HTTP clients (``requests``/urllib3) by their
TLS + HTTP/2 handshake and returns 429 regardless of IP or User-Agent. We use
**curl_cffi** impersonating a real browser's fingerprint, which sails past that
throttling — this is the single most important robustness measure here.

Additional measures:
* One shared :class:`YahooClient` holds the cookie + crumb and a
  :class:`RateLimitGate`, so price polling and search back off together.
* Prices use the **batch** ``/v7/finance/quote`` endpoint (one request for all
  stocks, incl. pre/post-market price), falling back to per-symbol
  ``/v8/finance/chart`` if the batch endpoint is unavailable.
* Search is cached briefly and, for ticker-shaped queries, falls back to a
  direct quote lookup so you can add a symbol even when the search index lags.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Dict, List, Optional

from curl_cffi import requests as cffi_requests
from curl_cffi.requests.exceptions import RequestException as _HTTPError

from ..domain.errors import ProviderError, SymbolNotFoundError, ThrottledError
from ..domain.models import AssetType, Instrument, Quote, SearchResult
from .base import InstrumentSearchProvider, PriceProvider
from .ratelimit import RateLimitGate

log = logging.getLogger(__name__)

_COOKIE_URL = "https://fc.yahoo.com/"
_CRUMB_URL = "https://query1.finance.yahoo.com/v1/test/getcrumb"
_QUOTE_URL = "https://query1.finance.yahoo.com/v7/finance/quote"
_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
_SEARCH_URL = "https://query1.finance.yahoo.com/v1/finance/search"

_STOCK_QUOTE_TYPES = {"EQUITY", "ETF", "INDEX", "MUTUALFUND", "CURRENCY", "FUTURE"}
_SYMBOL_RE = re.compile(r"^[A-Za-z0-9.\-]{1,12}$")

# curl_cffi browser profile to impersonate (TLS/HTTP2 fingerprint).
_IMPERSONATE = "chrome"


def _make_yahoo_session():
    return cffi_requests.Session(impersonate=_IMPERSONATE)


def _parse_retry_after(resp) -> Optional[float]:
    raw = resp.headers.get("Retry-After")
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


class YahooClient:
    """Owns the HTTP session, the cookie/crumb pair and the shared rate gate."""

    def __init__(
        self,
        session=None,
        timeout: float = 8.0,
        gate: Optional[RateLimitGate] = None,
    ) -> None:
        self._session = session or _make_yahoo_session()
        self._timeout = timeout
        self.gate = gate or RateLimitGate()
        self._crumb: Optional[str] = None
        self._lock = threading.Lock()      # guards the crumb value
        # curl_cffi Sessions are NOT thread-safe. This client is shared by the
        # poller thread (prices) and the settings-server thread (search), so all
        # session access is serialised here.
        self._net_lock = threading.Lock()

    def reset_crumb(self) -> None:
        with self._lock:
            self._crumb = None

    def _ensure_crumb(self) -> Optional[str]:
        with self._lock:
            if self._crumb:
                return self._crumb
        # Prime cookies (status is irrelevant; it just sets the A1/A3 cookies).
        with self._net_lock:
            try:
                self._session.get(_COOKIE_URL, timeout=self._timeout)
            except _HTTPError:
                pass
            try:
                resp = self._session.get(_CRUMB_URL, timeout=self._timeout)
            except _HTTPError:
                return None
        if resp.status_code == 429:
            self.gate.note_throttled(_parse_retry_after(resp))
            return None
        crumb = (resp.text or "").strip()
        # A valid crumb is a short token; an error page contains markup/spaces.
        if resp.ok and crumb and "<" not in crumb and " " not in crumb and len(crumb) < 40:
            with self._lock:
                self._crumb = crumb
            return crumb
        return None

    def _request(self, url: str, params: dict, need_crumb: bool):
        query = dict(params)
        if need_crumb:
            crumb = self._ensure_crumb()  # re-fetches if the cache was cleared
            if crumb:
                query["crumb"] = crumb
        with self._net_lock:
            try:
                return self._session.get(url, params=query, timeout=self._timeout)
            except _HTTPError as exc:
                raise ProviderError(str(exc)) from exc

    def get_json(self, url: str, params: dict, need_crumb: bool = False) -> dict:
        if not self.gate.allowed():
            raise ThrottledError()
        # Snapshot the gate generation so a concurrent throttle can't be wiped by
        # this request's success (poller + search share one gate).
        generation = self.gate.generation()

        resp = self._request(url, params, need_crumb)
        # An expired crumb yields 401/403 with a JSON error body. Refresh the
        # crumb and retry once in-cycle so we keep the fast batch path.
        if resp.status_code in (401, 403) and need_crumb:
            self.reset_crumb()
            resp = self._request(url, params, need_crumb=True)
            if resp.status_code in (401, 403):
                raise ProviderError(f"Yahoo auth failed (HTTP {resp.status_code})")

        if resp.status_code == 429:
            self.gate.note_throttled(_parse_retry_after(resp))
            raise ThrottledError()
        if not resp.ok:
            # Don't treat an error body as success (that would reset the backoff).
            raise ProviderError(f"Yahoo HTTP {resp.status_code}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError("Non-JSON response from Yahoo") from exc
        self.gate.note_success(generation)
        return data


class YahooFinanceProvider(PriceProvider):
    asset_type = AssetType.STOCK

    def __init__(
        self,
        client: Optional[YahooClient] = None,
        timeout: float = 8.0,
        gate: Optional[RateLimitGate] = None,
    ) -> None:
        self._client = client or YahooClient(timeout=timeout, gate=gate)

    def fetch(self, instruments: List[Instrument]) -> List[Quote]:
        if not instruments:
            return []
        try:
            quotes = self._fetch_batch(instruments)
            if quotes:
                return quotes
        except ThrottledError:
            return []  # backing off — keep last-known (stale) quotes
        except ProviderError as exc:
            log.warning("Yahoo v7 batch failed (%s); trying per-symbol chart", exc)
        return self._fetch_chart(instruments)

    def _fetch_batch(self, instruments: List[Instrument]) -> List[Quote]:
        by_symbol: Dict[str, Instrument] = {ins.provider_symbol.upper(): ins for ins in instruments}
        data = self._client.get_json(
            _QUOTE_URL, {"symbols": ",".join(by_symbol.keys())}, need_crumb=True
        )
        results = ((data or {}).get("quoteResponse") or {}).get("result") or []
        out: List[Quote] = []
        now = time.time()
        for row in results:
            instrument = by_symbol.get((row.get("symbol") or "").upper())
            if instrument is None:
                continue
            quote = _quote_from_v7(row, instrument, now)
            if quote is not None:
                out.append(quote)
        return out

    def _fetch_chart(self, instruments: List[Instrument]) -> List[Quote]:
        # Sequential on purpose: a curl_cffi Session is not safe to share across
        # threads. This is only a fallback (v7 batch is the primary path), so the
        # per-symbol cost is rarely paid.
        out: List[Quote] = []
        for ins in instruments:
            if not self._client.gate.allowed():
                break
            try:
                quote = self._chart_one(ins)
                if quote is not None:
                    out.append(quote)
            except ThrottledError:
                break
            except Exception as exc:  # noqa: BLE001
                log.warning("Yahoo chart failed for %s: %s", ins.provider_symbol, exc)
        return out

    def _chart_one(self, instrument: Instrument) -> Optional[Quote]:
        data = self._client.get_json(
            _CHART_URL.format(symbol=instrument.provider_symbol),
            {"interval": "1d", "range": "1d"},
        )
        results = ((data or {}).get("chart") or {}).get("result")
        if not results:
            raise SymbolNotFoundError(instrument.symbol)
        meta = results[0].get("meta") or {}
        price = meta.get("regularMarketPrice")
        prev = meta.get("chartPreviousClose") or meta.get("previousClose")
        if price is None or not prev:
            raise ProviderError(f"Incomplete quote for {instrument.symbol}")
        change = (float(price) - float(prev)) / float(prev) * 100.0
        return Quote(instrument, float(price), change, meta.get("currency") or "USD",
                     time.time(), source="yahoo")


class YahooSearchProvider(InstrumentSearchProvider):
    asset_type = AssetType.STOCK

    def __init__(
        self,
        client: Optional[YahooClient] = None,
        timeout: float = 8.0,
        gate: Optional[RateLimitGate] = None,
        cache_ttl: float = 45.0,
    ) -> None:
        self._client = client or YahooClient(timeout=timeout, gate=gate)
        self._cache_ttl = cache_ttl
        self._cache: Dict[str, tuple] = {}
        self._lock = threading.Lock()

    def search(self, query: str, limit: int = 8) -> List[SearchResult]:
        query = query.strip()
        if not query:
            return []
        key = query.lower()
        cached = self._cache_get(key)
        if cached is not None:
            return cached[:limit]

        results: List[SearchResult] = []
        try:
            data = self._client.get_json(
                _SEARCH_URL, {"q": query, "quotesCount": limit, "newsCount": 0}
            )
            for item in (data or {}).get("quotes") or []:
                if item.get("quoteType") not in _STOCK_QUOTE_TYPES:
                    continue
                symbol = item.get("symbol")
                if not symbol:
                    continue
                results.append(
                    SearchResult(
                        symbol=symbol,
                        name=item.get("shortname") or item.get("longname") or symbol,
                        asset_type=AssetType.STOCK,
                        exchange=item.get("exchDisp") or "",
                    )
                )
        except ThrottledError:
            return []  # throttled — show no matches rather than hammering
        except ProviderError as exc:
            log.warning("Yahoo search failed for %r: %s", query, exc)

        # If nothing matched and the query looks like a ticker, try it directly.
        if not results and _SYMBOL_RE.match(query):
            direct = self._lookup_symbol(query)
            if direct is not None:
                results = [direct]

        self._cache_put(key, results)
        return results[:limit]

    def validate(self, symbol: str, quote_currency: str = "") -> SearchResult:
        symbol = symbol.strip().upper()
        if not self._client.gate.allowed():
            raise ProviderError("Yahoo is rate-limiting right now; try again shortly")
        for result in self.search(symbol, limit=10):
            if result.symbol.upper() == symbol:
                return result
        direct = self._lookup_symbol(symbol)
        if direct is not None:
            return direct
        raise SymbolNotFoundError(symbol)

    def _lookup_symbol(self, symbol: str) -> Optional[SearchResult]:
        try:
            data = self._client.get_json(_QUOTE_URL, {"symbols": symbol.upper()}, need_crumb=True)
        except (ThrottledError, ProviderError):
            return None
        results = ((data or {}).get("quoteResponse") or {}).get("result") or []
        if not results:
            return None
        row = results[0]
        return SearchResult(
            symbol=row.get("symbol") or symbol.upper(),
            name=row.get("shortName") or row.get("longName") or symbol.upper(),
            asset_type=AssetType.STOCK,
            exchange=row.get("fullExchangeName") or row.get("exchange") or "",
        )

    # -- tiny TTL cache --------------------------------------------------
    def _cache_get(self, key: str) -> Optional[List[SearchResult]]:
        with self._lock:
            entry = self._cache.get(key)
            if entry and (time.monotonic() - entry[0]) < self._cache_ttl:
                return entry[1]
            return None

    def _cache_put(self, key: str, results: List[SearchResult]) -> None:
        with self._lock:
            self._cache[key] = (time.monotonic(), results)


def _quote_from_v7(row: dict, instrument: Instrument, now: float) -> Optional[Quote]:
    state = row.get("marketState")
    reg_price = row.get("regularMarketPrice")
    price = reg_price
    change = row.get("regularMarketChangePercent")

    # During pre/post-market, prefer the live extended-hours price if present.
    ext_price = None
    ext_change = None
    if state == "PRE" and row.get("preMarketPrice") is not None:
        ext_price = row.get("preMarketPrice")
        ext_change = row.get("preMarketChangePercent")
    elif state in ("POST", "POSTPOST") and row.get("postMarketPrice") is not None:
        ext_price = row.get("postMarketPrice")
        ext_change = row.get("postMarketChangePercent")

    if ext_price is not None:
        price = ext_price
        if ext_change is not None:  # explicit None check: the key may be present-but-null
            change = ext_change
        elif reg_price:
            # Extended-hours change is relative to TODAY's regular close.
            change = (float(ext_price) - float(reg_price)) / float(reg_price) * 100.0

    if change is None:  # regular-session fallback
        prev = row.get("regularMarketPreviousClose")
        if price is not None and prev:
            change = (float(price) - float(prev)) / float(prev) * 100.0

    if price is None or change is None:
        return None
    return Quote(
        instrument=instrument,
        price=float(price),
        change_percent=float(change),
        currency=row.get("currency") or "USD",
        timestamp=now,
        market_state=state,
        source="yahoo",
    )
