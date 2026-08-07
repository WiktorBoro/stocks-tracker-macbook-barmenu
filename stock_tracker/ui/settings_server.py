"""Local web settings UI, served over loopback only.

Why a local web server instead of a native window? rumps owns the main Cocoa
run loop, and embedding a second GUI toolkit (pywebview/AppKit windows) that
also wants the main thread is fragile. A tiny loopback HTTP server sidesteps
that entirely and lets the "add / settings" screen be modern HTML/CSS.

Security: bound to 127.0.0.1 only; every request must carry a per-run token
(embedded in the served page). Because a custom header can't be sent
cross-origin without a CORS preflight we never grant, this blocks drive-by
requests from other local web pages. The Host header is matched *exactly*
against an allowlist (not by prefix) and the Origin, when present, is checked
too — together these defeat DNS-rebinding names like ``127.0.0.1.evil.com``.
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

from ..domain.errors import StockTrackerError, ValidationError
from ..services.facade import AppFacade

log = logging.getLogger(__name__)

_WEB_DIR = Path(__file__).parent / "web"
_MAX_BODY = 64 * 1024

# Only these hostnames may talk to the server. Exact match (not prefix) is what
# defeats DNS-rebinding names like ``127.0.0.1.evil.com``.
_ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _hostname(host_header: str) -> str:
    """Extract the hostname from a Host header, stripping any :port (IPv6-aware)."""
    host = (host_header or "").strip()
    if host.startswith("["):  # IPv6 literal, e.g. "[::1]:8765"
        return host[1:].split("]", 1)[0]
    if ":" in host:
        return host.rsplit(":", 1)[0]
    return host

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
}


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, handler, facade: AppFacade, token: str) -> None:
        super().__init__(address, handler)
        self.facade = facade
        self.token = token
        self.web_dir = _WEB_DIR


class _Handler(BaseHTTPRequestHandler):
    server_version = "StockTracker/1.0"

    # -- helpers ---------------------------------------------------------
    @property
    def facade(self) -> AppFacade:
        return self.server.facade  # type: ignore[attr-defined]

    def _host_ok(self) -> bool:
        # Exact-match the Host hostname; a prefix match would let
        # ``127.0.0.1.evil.com`` through and enable DNS-rebinding attacks.
        return _hostname(self.headers.get("Host", "")) in _ALLOWED_HOSTS

    def _origin_ok(self) -> bool:
        # Defense-in-depth: if an Origin is present (cross-origin fetch), its
        # host must be one of ours. Same-origin navigations send no Origin.
        origin = self.headers.get("Origin")
        if not origin:
            return True
        try:
            return (urlparse(origin).hostname or "") in _ALLOWED_HOSTS
        except ValueError:
            return False

    def _token_ok(self) -> bool:
        supplied = self.headers.get("X-ST-Token", "")
        expected = self.server.token  # type: ignore[attr-defined]
        return bool(supplied) and secrets.compare_digest(supplied, expected)

    def _send_json(self, payload, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, body: bytes, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length <= 0:
            return {}
        if length > _MAX_BODY:
            raise ValidationError("Request body too large")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValidationError("Invalid JSON body") from exc
        if not isinstance(data, dict):
            raise ValidationError("Expected a JSON object")
        return data

    # -- routing ---------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 (http.server naming)
        if not self._host_ok() or not self._origin_ok():
            self._send_json({"error": "forbidden"}, 403)
            return
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path in ("/", "/index.html"):
                self._serve_index()
            elif path in ("/app.js", "/styles.css"):
                self._serve_static(path.lstrip("/"))
            elif path == "/api/state":
                self._guard_token()
                self._send_json(self.facade.state())
            elif path == "/api/search":
                self._guard_token()
                params = parse_qs(parsed.query)
                query = (params.get("q") or [""])[0]
                asset_type = (params.get("type") or ["stock"])[0]
                self._send_json(self.facade.search(query, asset_type))
            elif path == "/api/investing/search":
                self._guard_token()
                params = parse_qs(parsed.query)
                self._send_json(self.facade.investing_search((params.get("q") or [""])[0]))
            else:
                self._send_json({"error": "not found"}, 404)
        except _Forbidden:
            self._send_json({"error": "forbidden"}, 403)
        except (StockTrackerError, ValidationError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:  # noqa: BLE001
            log.exception("GET %s failed", path)
            self._send_json({"error": "internal error"}, 500)

    def do_POST(self) -> None:  # noqa: N802
        if not self._host_ok() or not self._origin_ok():
            self._send_json({"error": "forbidden"}, 403)
            return
        path = urlparse(self.path).path
        try:
            self._guard_token()
            data = self._read_json()
            if path == "/api/watchlist/add":
                result = self.facade.add_instrument(
                    symbol=data.get("symbol", ""),
                    asset_type=data.get("asset_type", "stock"),
                    quote_currency=data.get("quote_currency"),
                    name=data.get("name"),
                )
                self._send_json({"ok": True, "added": result})
            elif path == "/api/watchlist/remove":
                removed = self.facade.remove_instrument(data.get("key", ""))
                self._send_json({"ok": True, "removed": removed})
            elif path == "/api/watchlist/reorder":
                self.facade.reorder(list(data.get("keys", [])))
                self._send_json({"ok": True})
            elif path == "/api/watchlist/primary":
                self.facade.set_primary(data.get("key", ""))
                self._send_json({"ok": True})
            elif path == "/api/investing/link":
                link = self.facade.link_investing(data.get("key", ""), data.get("ref", ""))
                self._send_json({"ok": True, "link": link})
            elif path == "/api/investing/unlink":
                self._send_json({"ok": True, "unlinked": self.facade.unlink_investing(
                    data.get("key", ""))})
            elif path == "/api/settings":
                settings = self.facade.update_settings(**_settings_changes(data))
                self._send_json({"ok": True, "settings": settings})
            elif path == "/api/refresh":
                self.facade.refresh_now()
                self._send_json({"ok": True})
            else:
                self._send_json({"error": "not found"}, 404)
        except _Forbidden:
            self._send_json({"error": "forbidden"}, 403)
        except (StockTrackerError, ValidationError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:  # noqa: BLE001
            log.exception("POST %s failed", path)
            self._send_json({"error": "internal error"}, 500)

    # -- endpoints -------------------------------------------------------
    def _guard_token(self) -> None:
        if not self._token_ok():
            raise _Forbidden()

    def _serve_index(self) -> None:
        html = (self.server.web_dir / "index.html").read_text(encoding="utf-8")  # type: ignore[attr-defined]
        html = html.replace("{{ST_TOKEN}}", self.server.token)  # type: ignore[attr-defined]
        self._send_bytes(html.encode("utf-8"), _CONTENT_TYPES[".html"])

    def _serve_static(self, name: str) -> None:
        target = (self.server.web_dir / name).resolve()  # type: ignore[attr-defined]
        web_dir = self.server.web_dir.resolve()  # type: ignore[attr-defined]
        if web_dir not in target.parents and target != web_dir:
            self._send_json({"error": "forbidden"}, 403)
            return
        if not target.is_file():
            self._send_json({"error": "not found"}, 404)
            return
        content_type = _CONTENT_TYPES.get(target.suffix, "application/octet-stream")
        self._send_bytes(target.read_bytes(), content_type)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        log.debug("http: " + format, *args)


class _Forbidden(Exception):
    pass


def _settings_changes(data: dict) -> dict:
    """Whitelist the settings a client is allowed to change."""
    allowed = {
        "display_mode",
        "rotate_interval_sec",
        "batch_size",
        "ticker_speed_cps",
        "ticker_window",
        "refresh_interval_sec",
        "stock_refresh_interval_sec",
        "primary_key",
        "default_quote_currency",
        "finnhub_api_key",
        "market_filter",
        "market_buffer_min",
        # NOTE: investing_map is deliberately absent — links only ever change
        # through /api/investing/link|unlink, which validate what they store.
        "investing_enabled",
        "investing_edition",
        "emoji_reactions",
        "price_odometer",
        "market_vibe",
        "theme",
    }
    return {key: value for key, value in data.items() if key in allowed}


class SettingsServer:
    """Owns the loopback HTTP server lifecycle."""

    def __init__(self, facade: AppFacade, port: int = 0) -> None:
        self._token = secrets.token_urlsafe(24)
        self._httpd = _Server(("127.0.0.1", port), _Handler, facade, self._token)
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, name="settings-server", daemon=True
        )

    def start(self) -> None:
        self._thread.start()
        log.info("Settings UI available at %s", self.url)

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()

    @property
    def port(self) -> int:
        return self._httpd.server_address[1]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"
