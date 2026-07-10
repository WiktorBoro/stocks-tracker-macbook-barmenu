# 📈 StockTracker

A lightweight **macOS menu-bar app** that shows live stock & crypto prices with
their daily percentage change, refreshed every few seconds. Add instruments
through a clean local web UI.

- **Stocks** via Yahoo Finance (no API key), **crypto** via Binance (no API key)
- **Colour-coded** menu bar: each instrument is **green/red** by its daily change,
  and **flashes** green/red for a moment when its price ticks up/down on a refresh
- **3 menu-bar display modes**, switchable in settings:
  - **Rotate** — one instrument at a time, auto-cycling
  - **Ticker** — a news-style marquee that scrolls sideways
  - **Pinned** — only your primary instrument, always visible
- **Search by name or ticker** (e.g. "cameco", "energy fuels", or `CCJ`, `UUUU`)
- **Market-hours filter** — optionally hide a stock in the bar when its exchange
  is closed (with a configurable ± buffer, or including pre/post-market). The
  market is inferred from the symbol (`UBI.PA` → Paris, `VOD.L` → London, no
  suffix → US). Crypto is always shown.
- **Optional Finnhub fallback** for stocks (free key) when Yahoo is throttled.
- Click the menu-bar item to expand the **full list** in a dropdown.

## Requirements

- macOS
- Python 3.9+

## Install & run

```bash
./run.sh
```

That's it — `run.sh` creates a virtual environment, installs dependencies and
launches the app. A 📈 icon appears in your menu bar.

Manual equivalent:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m stock_tracker
```

## Standalone .app + launch at login

To run it as a real app (no terminal), build a `.app` bundle with py2app:

```bash
./build_app.sh      # -> dist/StockTracker.app  (self-contained, ~34 MB)
./install_app.sh    # copies it to /Applications and offers launch-at-login
```

- Built locally, so it is **not** Gatekeeper-quarantined — it just opens.
- `install_app.sh` sets up a **LaunchAgent** (`~/Library/LaunchAgents/…`) that
  launches it at every login. Turn it off with:
  `launchctl unload -w ~/Library/LaunchAgents/com.wiktorboro.stocktracker.plist && rm ~/Library/LaunchAgents/com.wiktorboro.stocktracker.plist`
- Foolproof alternative for autostart: **System Settings → General → Login Items
  → (+) → StockTracker.app**.

## Usage

- **Add / remove instruments:** menu-bar item → *Add / Settings…* opens the
  settings page in your browser. Search a ticker (e.g. `AAPL`, `Tesla`, `BTC`),
  click it to add. Remove with the ✕ button.
- **Primary instrument:** click the ☆ star in settings (or a menu row) to choose
  which instrument shows in *Pinned* mode / leads the list.
- **Display mode & speeds:** change under *Menu-bar display* in settings, or via
  the menu-bar *Display mode* submenu.
- **Refresh cadence:** default 5s, adjustable 3–60s.

Settings live in `~/Library/Application Support/StockTracker/config.json`.

## Architecture

Strict inward-facing layers — each depends only on those below it:

```
ui/           presentation: rumps menu bar + local web settings UI
services/     application logic: facade, polling, watchlist, settings
providers/    data access: Yahoo (stocks), Binance (crypto), registries
persistence/  infrastructure: atomic JSON config store
domain/       pure business types (Instrument, Quote, AppSettings…) — no I/O
```

Key design points:

- **Ports & adapters:** `PriceProvider` / `InstrumentSearchProvider` are
  abstract; Yahoo and Binance are swappable implementations behind a registry.
- **Threading model:** a background **poller** thread fetches prices (never
  blocking the UI); a thread-safe `QuoteStore` is the hand-off; the main thread
  renders the title on a 0.2s timer. Prices and the marquee animation use
  independent clocks (wall-clock for staleness, monotonic for animation).
- **Single application facade:** both the menu bar and the web server drive the
  app exclusively through `AppFacade`, so there is no business logic in the UI.
- **Local-only settings server:** bound to `127.0.0.1` with a per-run token
  (embedded in the served page) so other local pages can't drive it — this
  avoids running a second GUI toolkit on rumps' main run loop.
- **Yahoo via `curl_cffi`:** Yahoo fingerprints plain-Python HTTP clients
  (`requests`/urllib3) by their TLS+HTTP/2 handshake and 429s them regardless of
  IP/User-Agent. The Yahoo client uses **`curl_cffi`** impersonating a browser,
  which sails past that. Prices use the **batch** quote endpoint (one request for
  all stocks, incl. pre/post-market price); a shared **rate-limit gate** still
  backs off on 429; search is cached with a direct-quote fallback for tickers.
- **Coloured title:** the menu-bar title is a PyObjC `NSAttributedString` set on
  the status-item button, coloured per instrument; a short-lived `FlashTracker`
  drives the on-refresh blink.

## Tests

```bash
source .venv/bin/activate
pip install pytest
pytest
```

Unit tests cover the pure logic (formatting, renderers, provider parsing with
canned API payloads, config round-tripping, watchlist rules) without touching
the network or the GUI.

## Notes & limitations

- Yahoo Finance endpoints are unofficial and could change. Yahoo aggressively
  429s plain-Python clients via TLS fingerprinting — hence `curl_cffi` (browser
  impersonation), which resolves it without needing a VPN or a "clean" IP. The
  app still batches requests and backs off on 429; failures degrade gracefully
  (last-known price kept and marked stale; search shows "no matches"). Crypto via
  Binance is independent.
- Stock prices only move during market hours; the daily % is the last session's.
- Crypto "daily" change is the rolling 24h window (a 24/7 market).
