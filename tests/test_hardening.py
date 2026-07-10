"""Regression tests for the four hardening fixes from the adversarial review."""
import json

import pytest
import requests

from stock_tracker.domain.models import AssetType, Instrument
from stock_tracker.persistence.config_store import ConfigStore
from stock_tracker.providers.binance import BinanceProvider
from stock_tracker.ui.settings_server import SettingsServer, _ALLOWED_HOSTS, _hostname


# -- Fix 1: exact Host matching (DNS-rebinding defense) ----------------------
def test_hostname_strips_port_ipv4_ipv6():
    assert _hostname("127.0.0.1:8765") == "127.0.0.1"
    assert _hostname("localhost:8765") == "localhost"
    assert _hostname("127.0.0.1") == "127.0.0.1"
    assert _hostname("[::1]:8765") == "::1"


def test_rebinding_hostname_not_allowed():
    assert _hostname("127.0.0.1.evil.com:8765") == "127.0.0.1.evil.com"
    assert _hostname("127.0.0.1.evil.com:8765") not in _ALLOWED_HOSTS
    assert "127.0.0.1" in _ALLOWED_HOSTS and "localhost" in _ALLOWED_HOSTS


class _FakeFacade:
    def state(self):
        return {"watchlist": [], "settings": {}, "display_modes": []}


def test_server_rejects_rebinding_host_and_foreign_origin():
    server = SettingsServer(_FakeFacade())
    server.start()
    try:
        base = server.url.rstrip("/")
        # Baseline: normal request works and exposes the token.
        page = requests.get(base + "/", timeout=5)
        assert page.status_code == 200
        import re
        token = re.search(r'window\.__ST_TOKEN__ = "([^"]+)"', page.text).group(1)
        H = {"X-ST-Token": token}

        # A DNS-rebinding Host must be rejected even for the token-bearing page.
        r = requests.get(base + "/", headers={"Host": "127.0.0.1.evil.com"}, timeout=5)
        assert r.status_code == 403
        # ...and for the API.
        r = requests.get(base + "/api/state", headers={**H, "Host": "127.0.0.1.evil.com"}, timeout=5)
        assert r.status_code == 403
        # A foreign Origin is rejected too (defense-in-depth).
        r = requests.get(base + "/api/state", headers={**H, "Origin": "http://evil.com"}, timeout=5)
        assert r.status_code == 403
        # Valid host + token still works.
        assert requests.get(base + "/api/state", headers=H, timeout=5).status_code == 200
    finally:
        server.stop()


# -- Fix 2: Binance fallback only on HTTP 400, never amplifies ----------------
class _Resp:
    def __init__(self, payload=None, raise_exc=None):
        self._payload = payload
        self._raise = raise_exc

    def raise_for_status(self):
        if self._raise:
            raise self._raise

    def json(self):
        return self._payload


class _BinanceSess:
    def __init__(self, batch_resp=None, batch_raises=None):
        self.headers = {}
        self.batch_resp = batch_resp
        self.batch_raises = batch_raises
        self.singles = []
        self.batch_calls = 0

    def get(self, url, params=None, timeout=None):
        params = params or {}
        if "symbols" in params:
            self.batch_calls += 1
            if self.batch_raises:
                raise self.batch_raises
            return self.batch_resp
        if "symbol" in params:
            sym = params["symbol"]
            self.singles.append(sym)
            return _Resp({"symbol": sym, "lastPrice": "1.0", "priceChangePercent": "2.0"})
        raise AssertionError(url)


def _http_error(status):
    resp = type("R", (), {"status_code": status})()
    return requests.HTTPError(f"HTTP {status}", response=resp)


def _instruments():
    return [
        Instrument("BTC", AssetType.CRYPTO, quote_currency="USDT"),
        Instrument("ETH", AssetType.CRYPTO, quote_currency="USDT"),
    ]


def test_binance_400_falls_back_per_symbol():
    sess = _BinanceSess(batch_resp=_Resp(raise_exc=_http_error(400)))
    provider = BinanceProvider(session=sess)
    quotes = provider.fetch(_instruments())
    assert {q.instrument.symbol for q in quotes} == {"BTC", "ETH"}
    assert sess.singles == ["BTCUSDT", "ETHUSDT"]  # isolated per-symbol


def test_binance_429_does_not_amplify():
    sess = _BinanceSess(batch_resp=_Resp(raise_exc=_http_error(429)))
    provider = BinanceProvider(session=sess)
    quotes = provider.fetch(_instruments())
    assert quotes == []            # keep last-known, don't drop into a burst
    assert sess.singles == []      # crucially: no per-symbol fan-out


def test_binance_timeout_does_not_amplify():
    sess = _BinanceSess(batch_raises=requests.Timeout("slow"))
    provider = BinanceProvider(session=sess)
    quotes = provider.fetch(_instruments())
    assert quotes == []
    assert sess.singles == []


# -- Fix 3 & 4: malformed config degrades to defaults, never crashes ---------
def test_config_non_string_symbol_does_not_crash(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"watchlist": [
        {"symbol": 12345, "asset_type": "stock"},
        {"symbol": "AAPL", "asset_type": "stock"},
    ]}))
    snap = ConfigStore(p).load()  # must not raise
    assert "AAPL" in [i.symbol for i in snap.watchlist]


def test_config_non_string_quote_currency_does_not_crash(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"watchlist": [
        {"symbol": "BTC", "asset_type": "crypto", "quote_currency": 840},
    ]}))
    snap = ConfigStore(p).load()  # must not raise
    assert snap.watchlist and snap.watchlist[0].symbol == "BTC"


def test_config_non_string_default_quote_currency_does_not_crash(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"settings": {"default_quote_currency": 840}}))
    snap = ConfigStore(p).load()  # must not raise
    assert snap.settings.default_quote_currency == "840"


def test_config_broken_json_falls_back_to_defaults(tmp_path):
    p = tmp_path / "config.json"
    p.write_text("{ this is not valid json ")
    snap = ConfigStore(p).load()
    assert len(snap.watchlist) >= 1  # default snapshot
