"""Investing.com provider — real-time prices for exchanges Yahoo delays.

Yahoo Finance publishes most non-US exchanges (Euronext, Xetra, LSE, GPW…) with
a ~15-minute delay. Investing.com carries the same listings in real time, so an
instrument the user has explicitly **linked** to an Investing.com listing is
priced from here instead; everything else keeps flowing through Yahoo/Finnhub,
which also stay as the automatic fallback whenever this source is unavailable.

This is an unofficial, undocumented source, so the whole module is built around
*not getting blocked*:

* **Browser TLS/HTTP2 fingerprint** — requests go out through ``curl_cffi``
  impersonating a real Chrome build (the same measure that fixed Yahoo's 429s).
  One profile is picked per process run and then kept: a client that changes
  fingerprint mid-session is more suspicious than one that never does.
* **A polite pacer** — every request waits for a minimum gap since the previous
  one *plus* random jitter, so traffic never looks like a metronome, and
  requests are serialised (a curl_cffi Session is not thread-safe anyway).
* **A dedicated :class:`RateLimitGate`** — 429/403/503 close the gate with
  exponential backoff, and ``Retry-After`` is honoured. While it's closed we
  make no requests at all rather than perpetuating a block.
* **Per-symbol throttling and caching** — a linked symbol is refreshed at most
  every ``min_interval_sec``, regardless of how fast the poller ticks, and only
  every ``closed_interval_sec`` while its exchange is closed (the price cannot
  move, so there is nothing to poll for).
* **A tiny payload, one request per symbol** — the daily-candle endpoint is
  ~1 KB and yields both the live price (today's still-open candle) and the
  previous close (yesterday's candle), so no second call is needed.
* **Failure muting** — a symbol that keeps failing is parked for a while, and a
  cache entry that has gone stale is dropped so Yahoo transparently takes over.
* **Only linked instruments are fetched**, which bounds request volume by a
  number the user chose rather than by the size of the watchlist.
"""
from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Union
from urllib.parse import parse_qs, urlparse

from curl_cffi import requests as cffi_requests
from curl_cffi.requests.exceptions import RequestException as _HTTPError

from ..domain.errors import ProviderError, SymbolNotFoundError, ThrottledError, ValidationError
from ..domain.markets import instrument_phase
from ..domain.models import AssetType, Instrument, InvestingLink, Quote, INVESTING_EDITIONS
from .base import PriceProvider
from .ratelimit import RateLimitGate

log = logging.getLogger(__name__)

SOURCE = "investing"

_CHART_URL = "https://api.investing.com/api/financialdata/{pair_id}/historical/chart/"
# One request covering ~a month of daily candles (~1 KB). The last candle is
# today's, still updating live; the one before it is the previous close.
# ``pointscount`` is validated server-side against this exact set of values.
_CHART_PARAMS = {"period": "P1M", "interval": "P1D", "pointscount": 60}
_SEARCH_PATH = "/search/service/searchTopBar"

# Recent Chrome builds curl_cffi can impersonate. One is chosen per process run.
_PROFILES = ("chrome136", "chrome133a", "chrome131", "chrome124", "chrome123")

_ACCEPT_LANGUAGE = {
    "pl": "pl-PL,pl;q=0.9,en-US;q=0.8,en;q=0.7",
    "de": "de-DE,de;q=0.9,en;q=0.8",
    "fr": "fr-FR,fr;q=0.9,en;q=0.8",
    "es": "es-ES,es;q=0.9,en;q=0.8",
    "it": "it-IT,it;q=0.9,en;q=0.8",
    "nl": "nl-NL,nl;q=0.9,en;q=0.8",
    "se": "sv-SE,sv;q=0.9,en;q=0.8",
    "uk": "en-GB,en;q=0.9",
}
_DEFAULT_LANGUAGE = "en-US,en;q=0.9"

# Fetch metadata for a page-issued XHR, replacing the impersonated browser's
# navigation defaults. ``None`` tells curl_cffi to *drop* a header that the
# impersonation would otherwise add — both of these are navigation-only.
_XHR_FETCH_HEADERS = {
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-User": None,
    "Upgrade-Insecure-Requests": None,
    "Priority": "u=1, i",
}

# Instrument kinds worth offering when linking (crypto has its own provider).
_LINKABLE_TYPES = frozenset({"equities", "etfs", "indices", "funds", "commodities"})

_NEXT_DATA_RE = re.compile(
    r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL
)
_INSTRUMENT_ID_RE = re.compile(r'"instrumentId"\s*:\s*"?(\d+)"?')
_DIGITS_RE = re.compile(r"^\d{1,12}$")


def _pick_profile() -> str:
    """One impersonation profile for the whole run (see module docstring)."""
    return random.choice(_PROFILES)


def _make_session(profile: str):
    return cffi_requests.Session(impersonate=profile)


def _parse_retry_after(resp) -> Optional[float]:
    raw = (getattr(resp, "headers", None) or {}).get("Retry-After")
    if not raw:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


class PolitePacer:
    """Spaces outbound requests by a floor interval plus random jitter.

    Perfectly periodic traffic is the cheapest bot signature there is, so each
    caller reserves the next slot and sleeps until it comes round. The slot is
    reserved under the lock but the sleep happens outside it, so a slow request
    never blocks another thread from queueing behind it.
    """

    def __init__(
        self,
        min_interval: float = 1.2,
        jitter: float = 0.9,
        sleep=time.sleep,
        now=time.monotonic,
        rand=random.random,
    ) -> None:
        self._min = max(0.0, min_interval)
        self._jitter = max(0.0, jitter)
        self._sleep = sleep
        self._now = now
        self._rand = rand
        self._lock = threading.Lock()
        self._next_at = 0.0

    def wait(self) -> None:
        with self._lock:
            now = self._now()
            slot = max(now, self._next_at)
            self._next_at = slot + self._min + self._rand() * self._jitter
            delay = slot - now
        if delay > 0:
            self._sleep(delay)


class InvestingClient:
    """Owns the HTTP session, the pacer and the shared rate-limit gate."""

    def __init__(
        self,
        edition: Union[str, Callable[[], str]] = "pl",
        session=None,
        timeout: float = 12.0,
        gate: Optional[RateLimitGate] = None,
        pacer: Optional[PolitePacer] = None,
        profile: Optional[str] = None,
    ) -> None:
        self._edition_fn = edition if callable(edition) else (lambda: edition)
        self._profile = profile or _pick_profile()
        self._session = session if session is not None else _make_session(self._profile)
        self._timeout = timeout
        # Deliberately *not* shared with Yahoo: the two sources throttle
        # independently, and a Yahoo backoff must not silence Investing.
        self.gate = gate or RateLimitGate(base_cooldown=45.0, max_cooldown=1800.0)
        self._pacer = pacer or PolitePacer()
        # curl_cffi Sessions are not thread-safe; the poller and the settings
        # server both reach in here, so all session access is serialised.
        self._net_lock = threading.Lock()

    # -- addressing ------------------------------------------------------
    @property
    def edition(self) -> str:
        try:
            value = str(self._edition_fn() or "").strip().lower()
        except Exception:  # noqa: BLE001 - a bad setting must not break fetching
            value = ""
        return value if value in INVESTING_EDITIONS else "pl"

    @property
    def origin(self) -> str:
        return "https://{0}.investing.com".format(self.edition)

    def site_url(self, path: str = "/") -> str:
        if path.startswith("http://") or path.startswith("https://"):
            return path
        return self.origin + ("/" + path.lstrip("/") if path else "/")

    def _headers(self, referer: Optional[str], kind: str) -> dict:
        """Headers for one request, consistent with the story it tells.

        curl_cffi *merges* what we pass here over the impersonated browser's own
        defaults (User-Agent, sec-ch-ua, Accept-Encoding, fetch metadata…), so we
        must only override what genuinely differs — and we must keep the result
        self-consistent. Its defaults describe a **top-level navigation**
        (``Sec-Fetch-Mode: navigate``, ``Dest: document``, ``Sec-Fetch-User: ?1``,
        ``Upgrade-Insecure-Requests: 1``); leaving those on an XHR that also
        carries an ``Origin`` and asks for JSON is a combination no real browser
        ever produces, which is precisely what a bot filter looks for.
        """
        edition = self.edition
        headers = {"Accept-Language": _ACCEPT_LANGUAGE.get(edition, _DEFAULT_LANGUAGE)}
        if kind == "html":
            # Genuinely a top-level navigation, so keep the impersonated
            # defaults verbatim — including *no* Referer, which is what a
            # browser sends when a URL is opened directly and is the only thing
            # consistent with their ``Sec-Fetch-Site: none``.
            return headers

        # Everything below is an XHR the instrument page would have issued.
        headers.update(_XHR_FETCH_HEADERS)
        headers["Referer"] = self.site_url(referer or "/")
        headers["Origin"] = self.origin
        if kind == "form":
            # The site's own XHR endpoints 403 anything that doesn't look like
            # the page's own fetch — the XHR marker and the form content type
            # are what make the difference, cookies are not needed.
            headers["Sec-Fetch-Site"] = "same-origin"   # pl.investing.com → itself
            headers["Accept"] = "application/json, text/javascript, */*; q=0.01"
            headers["X-Requested-With"] = "XMLHttpRequest"
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            headers["Sec-Fetch-Site"] = "same-site"     # …→ api.investing.com
            headers["Accept"] = "application/json, text/plain, */*"
            # api.investing.com routes on this; it must match the edition.
            headers["domain-id"] = edition
        return headers

    # -- transport -------------------------------------------------------
    def _send(self, method: str, url: str, params=None, data=None, headers=None):
        self._pacer.wait()
        with self._net_lock:
            try:
                return self._session.request(
                    method, url, params=params, data=data, headers=headers,
                    timeout=self._timeout,
                )
            except _HTTPError as exc:
                raise ProviderError(str(exc)) from exc

    def _check(self, resp) -> None:
        status = resp.status_code
        if status in (401, 403, 429, 503):
            # 403 here is a WAF challenge rather than a permissions problem —
            # either way the only safe response is to stop and back off.
            self.gate.note_throttled(_parse_retry_after(resp))
            raise ThrottledError("Investing.com is refusing requests (HTTP %d)" % status)
        if not (200 <= status < 300):
            raise ProviderError("Investing.com HTTP %d" % status)

    def _request(self, method: str, url: str, params=None, data=None,
                 referer: Optional[str] = None, kind: str = "json"):
        if not self.gate.allowed():
            # Say how long, so a user who just clicked "Link" knows whether to
            # wait five seconds or go and do something else.
            raise ThrottledError(
                "Investing.com refused us — backing off, retry in %.0fs"
                % self.gate.retry_after()
            )
        generation = self.gate.generation()
        resp = self._send(method, url, params, data, self._headers(referer, kind))
        self._check(resp)
        self.gate.note_success(generation)
        return resp

    @staticmethod
    def _json(resp) -> dict:
        try:
            return resp.json()
        except ValueError as exc:
            raise ProviderError("Non-JSON response from Investing.com") from exc

    def get_json(self, url: str, params: Optional[dict] = None,
                 referer: Optional[str] = None) -> dict:
        return self._json(self._request("GET", url, params=params, referer=referer))

    def post_json(self, url: str, data: dict, referer: Optional[str] = None) -> dict:
        return self._json(self._request("POST", url, data=data, referer=referer, kind="form"))

    def get_html(self, url: str, referer: Optional[str] = None) -> str:
        return self._request("GET", url, referer=referer, kind="html").text or ""


# -- resolution ------------------------------------------------------------

@dataclass(frozen=True)
class InvestingMatch:
    """A candidate listing returned by Investing.com's search."""

    pair_id: str
    name: str
    symbol: str = ""
    exchange: str = ""
    country: str = ""
    url: str = ""

    def to_link(self, currency: str = "", name: str = "") -> InvestingLink:
        return InvestingLink(
            pair_id=self.pair_id,
            name=name or self.name,
            symbol=self.symbol,
            exchange=self.exchange,
            currency=currency,
            url=self.url,
        )


class InvestingResolver:
    """Turns what the user pasted into a concrete Investing.com listing.

    Accepts an instrument-page URL (``https://pl.investing.com/equities/ubisoft``,
    with or without a ``?cid=`` listing selector), a bare numeric pair id, or
    free text to search for.
    """

    def __init__(self, client: InvestingClient) -> None:
        self._client = client

    # -- search ----------------------------------------------------------
    def search(self, query: str, limit: int = 8) -> List[InvestingMatch]:
        query = (query or "").strip()
        if not query:
            return []
        data = self._client.post_json(
            self._client.site_url(_SEARCH_PATH), {"search_text": query}, referer="/"
        )
        matches: List[InvestingMatch] = []
        for row in (data or {}).get("quotes") or []:
            if not isinstance(row, dict) or row.get("isCrypto"):
                continue
            if str(row.get("pair_type") or "").lower() not in _LINKABLE_TYPES:
                continue
            pair_id = str(row.get("pairId") or "").strip()
            if not pair_id.isdigit():
                continue
            matches.append(
                InvestingMatch(
                    pair_id=pair_id,
                    name=str(row.get("name") or "").strip(),
                    symbol=str(row.get("symbol") or "").strip(),
                    exchange=str(row.get("exchange") or "").strip(),
                    country=str(row.get("flag") or "").strip(),
                    url=str(row.get("link") or "").strip(),
                )
            )
            if len(matches) >= limit:
                break
        return matches

    # -- resolution ------------------------------------------------------
    def resolve(self, ref: str) -> InvestingLink:
        ref = (ref or "").strip()
        if not ref:
            raise ValidationError("Paste an Investing.com link, or search by name")
        if _DIGITS_RE.match(ref):
            return self._from_pair_id(ref)
        if _looks_like_location(ref):
            return self._from_page(ref)
        matches = self.search(ref, limit=1)
        if not matches:
            raise SymbolNotFoundError(ref)
        return self.link_for(matches[0])

    def link_for(self, match: InvestingMatch) -> InvestingLink:
        """Complete a search hit with the page metadata (currency, full name)."""
        if not match.url:
            return match.to_link()
        try:
            page = self._page_facts(match.url)
        except (ProviderError, ValidationError) as exc:
            log.warning("Investing page lookup failed for %s: %s", match.url, exc)
            return match.to_link()
        return match.to_link(currency=page.get("currency", ""), name=page.get("name", ""))

    def _from_pair_id(self, pair_id: str) -> InvestingLink:
        # Nothing to scrape for a bare id, so prove it resolves to real data
        # before we let the poller start asking for it every cycle.
        rows = fetch_candles(self._client, pair_id)
        if len(rows) < 2:
            raise SymbolNotFoundError("Investing pair %s" % pair_id)
        return InvestingLink(pair_id=pair_id, name="Investing pair #%s" % pair_id)

    def _from_page(self, ref: str) -> InvestingLink:
        url = self._client.site_url(ref)
        facts = self._page_facts(url)
        pair_id = facts.get("pair_id") or _cid_from_url(url) or ""
        if not str(pair_id).isdigit():
            raise SymbolNotFoundError(ref)
        return InvestingLink(
            pair_id=str(pair_id),
            name=facts.get("name", ""),
            symbol=facts.get("symbol", ""),
            exchange=facts.get("exchange", ""),
            currency=facts.get("currency", ""),
            url=_path_of(url),
        )

    def _page_facts(self, ref: str) -> dict:
        html = self._client.get_html(self._client.site_url(ref), referer="/")
        facts = parse_instrument_page(html)
        if not facts.get("pair_id"):
            cid = _cid_from_url(ref)
            if cid:
                facts["pair_id"] = cid
        return facts


def _looks_like_location(ref: str) -> bool:
    return ref.startswith("/") or "investing.com" in ref.lower()


def _cid_from_url(url: str) -> str:
    try:
        values = parse_qs(urlparse(url).query).get("cid") or []
    except ValueError:
        return ""
    cid = (values[0] if values else "").strip()
    return cid if cid.isdigit() else ""


def _path_of(url: str) -> str:
    """Store links edition-agnostically so switching edition keeps them valid."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return url
    if not parsed.netloc:
        return url
    return parsed.path + (("?" + parsed.query) if parsed.query else "")


def parse_instrument_page(html: str) -> dict:
    """Pull the pair id, name, currency and exchange out of an instrument page.

    The page embeds its whole server-rendered state as JSON in ``__NEXT_DATA__``;
    we look for the node carrying both an ``instrumentId`` and a ``last`` price,
    which is where every instrument type (equity, ETF, index…) keeps its quote.
    A regex over the raw HTML is the last-resort fallback.
    """
    facts: dict = {}
    state = _next_data_state(html)
    price = _find_price_node(state) if state is not None else None
    if price:
        facts["pair_id"] = str(price.get("instrumentId") or "").strip()
        facts["name"] = str(price.get("long_name") or "").strip()
        facts["currency"] = str(price.get("currency") or "").strip()
        listing = _find_listing(state, facts["pair_id"])
        if listing:
            facts.setdefault("symbol", str(listing.get("symbol") or "").strip())
            facts.setdefault("exchange", str(listing.get("exchangeName") or "").strip())
    if not facts.get("pair_id"):
        match = _INSTRUMENT_ID_RE.search(html or "")
        if match:
            facts["pair_id"] = match.group(1)
    return facts


def _next_data_state(html: str):
    match = _NEXT_DATA_RE.search(html or "")
    if not match:
        return None
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return None
    try:
        return data["props"]["pageProps"]["state"]
    except (KeyError, TypeError):
        return data


def _find_price_node(node, depth: int = 0):
    """Depth-bounded search for the quote node (``instrumentId`` + ``last``)."""
    if depth > 6:
        return None
    if isinstance(node, dict):
        if "instrumentId" in node and "last" in node:
            return node
        for value in node.values():
            found = _find_price_node(value, depth + 1)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node[:8]:
            found = _find_price_node(value, depth + 1)
            if found is not None:
                return found
    return None


def _find_listing(node, pair_id: str, depth: int = 0):
    """Find the "relatives" row describing this exact listing (symbol/exchange)."""
    if not pair_id or depth > 7:
        return None
    if isinstance(node, dict):
        if str(node.get("id") or "") == pair_id and "exchangeName" in node:
            return node
        for value in node.values():
            found = _find_listing(value, pair_id, depth + 1)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node[:24]:
            found = _find_listing(value, pair_id, depth + 1)
            if found is not None:
                return found
    return None


# -- prices ----------------------------------------------------------------

def fetch_candles(client: InvestingClient, pair_id: str, referer: str = "") -> List[list]:
    """Daily candles for a pair: ``[[ts_ms, open, high, low, close, volume], …]``."""
    data = client.get_json(
        _CHART_URL.format(pair_id=pair_id), dict(_CHART_PARAMS), referer=referer or "/"
    )
    rows = (data or {}).get("data") or []
    return [row for row in rows if isinstance(row, (list, tuple)) and len(row) >= 5]


def quote_from_candles(
    rows: List[list], instrument: Instrument, link: InvestingLink, now: float
) -> Optional[Quote]:
    """Live price + daily change from the last two daily candles.

    The final candle is the current session's and keeps updating while the
    exchange is open, so its close *is* the live price; the one before it is the
    previous close the daily change is measured against. Outside trading hours
    the pair is simply the last two completed sessions, which is exactly what a
    closed market should display.
    """
    if len(rows) < 2:
        return None
    price = _as_float(rows[-1][4])
    previous = _as_float(rows[-2][4])
    if price is None or not price or not previous:
        return None
    return Quote(
        instrument=instrument,
        price=price,
        change_percent=(price - previous) / previous * 100.0,
        currency=link.currency or "",
        timestamp=now,
        source=SOURCE,
    )


def _as_float(value) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@dataclass
class _Cached:
    quote: Quote
    fetched_at: float


class InvestingPriceProvider(PriceProvider):
    """Prices the instruments the user linked to an Investing.com listing.

    Instruments without a link are left untouched, so the composite fallback
    passes them straight on to Yahoo. Same for a link this provider currently
    cannot serve — handing the instrument back is what lets a delayed-but-live
    Yahoo quote take over instead of freezing on a stale price.
    """

    asset_type = AssetType.STOCK

    def __init__(
        self,
        client: InvestingClient,
        links: Callable[[], Dict[str, InvestingLink]],
        min_interval_sec: float = 15.0,
        closed_interval_sec: float = 300.0,
        mute_after_failures: int = 3,
        mute_sec: float = 600.0,
        clock=time.time,
        monotonic=time.monotonic,
        phase_fn=instrument_phase,
    ) -> None:
        self._client = client
        self._links = links
        self._min_interval = max(1.0, min_interval_sec)
        self._closed_interval = max(self._min_interval, closed_interval_sec)
        self._mute_after = max(1, mute_after_failures)
        self._mute_sec = max(0.0, mute_sec)
        self._clock = clock
        self._monotonic = monotonic
        self._phase_fn = phase_fn
        self._lock = threading.Lock()
        self._cache: Dict[str, _Cached] = {}
        self._failures: Dict[str, int] = {}
        self._muted_until: Dict[str, float] = {}

    def fetch(self, instruments: List[Instrument]) -> List[Quote]:
        links = self._links() or {}
        if not links:
            return []
        out: List[Quote] = []
        now_dt = datetime.now(timezone.utc)
        for instrument in instruments:
            if instrument.asset_type is not AssetType.STOCK:
                continue
            link = links.get(instrument.key())
            if link is None or not link.is_valid:
                continue
            try:
                quote = self._quote_for(instrument, link, now_dt)
            except ThrottledError:
                # The gate just closed. Serve what's still fresh and stop the
                # cycle here rather than walking into more refusals.
                fresh = self._fresh_cached(instrument, now_dt)
                if fresh is not None:
                    out.append(fresh)
                break
            if quote is not None:
                out.append(quote)
        return out

    # -- per-instrument --------------------------------------------------
    def _quote_for(
        self, instrument: Instrument, link: InvestingLink, now_dt: datetime
    ) -> Optional[Quote]:
        key = instrument.key()
        interval = self._interval_for(instrument, now_dt)
        cached = self._cached(key)
        age = None if cached is None else self._monotonic() - cached.fetched_at
        if cached is not None and age is not None and age < interval:
            return cached.quote  # still inside this symbol's refresh window

        if self._is_muted(key) or not self._client.gate.allowed():
            return self._still_servable(cached, age, interval)

        try:
            rows = fetch_candles(self._client, link.pair_id, referer=link.url)
            quote = quote_from_candles(rows, instrument, link, self._clock())
        except ThrottledError:
            raise
        except ProviderError as exc:
            log.warning("Investing fetch failed for %s: %s", instrument.symbol, exc)
            quote = None
        if quote is None:
            self._note_failure(key)
            return self._still_servable(cached, age, interval)

        self._note_success(key, quote)
        return quote

    def _interval_for(self, instrument: Instrument, now_dt: datetime) -> float:
        # A closed exchange cannot print a new price, so poll it rarely — this
        # is where most of the request budget is saved (nights and weekends).
        try:
            phase = self._phase_fn(instrument, now_dt)
        except Exception:  # noqa: BLE001 - never let a clock/tz issue stop a fetch
            return self._min_interval
        return self._closed_interval if phase == "closed" else self._min_interval

    def _still_servable(
        self, cached: Optional[_Cached], age: Optional[float], interval: float
    ) -> Optional[Quote]:
        """Keep serving a cached quote only while it's plausibly still current.

        Past that, returning ``None`` hands the instrument back to the composite
        provider, so Yahoo covers it instead of the bar showing a frozen price.
        """
        if cached is None or age is None:
            return None
        return cached.quote if age <= max(4.0 * interval, 120.0) else None

    def _fresh_cached(self, instrument: Instrument, now_dt: datetime) -> Optional[Quote]:
        cached = self._cached(instrument.key())
        if cached is None:
            return None
        age = self._monotonic() - cached.fetched_at
        return self._still_servable(cached, age, self._interval_for(instrument, now_dt))

    # -- small thread-safe state ----------------------------------------
    def _cached(self, key: str) -> Optional[_Cached]:
        with self._lock:
            return self._cache.get(key)

    def _is_muted(self, key: str) -> bool:
        with self._lock:
            until = self._muted_until.get(key)
            if until is None:
                return False
            if self._monotonic() >= until:
                del self._muted_until[key]
                return False
            return True

    def _note_success(self, key: str, quote: Quote) -> None:
        with self._lock:
            self._cache[key] = _Cached(quote=quote, fetched_at=self._monotonic())
            self._failures.pop(key, None)
            self._muted_until.pop(key, None)

    def _note_failure(self, key: str) -> None:
        with self._lock:
            count = self._failures.get(key, 0) + 1
            self._failures[key] = count
            if count >= self._mute_after:
                # A link that keeps failing is usually wrong (delisted pair,
                # renamed page). Stop asking for a while instead of every cycle.
                self._muted_until[key] = self._monotonic() + self._mute_sec
                self._failures[key] = 0
                log.info("Muting Investing lookups for %s for %.0fs", key, self._mute_sec)
