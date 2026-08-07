"""Dev harness: run ONLY the settings web UI (no menu bar), on a fixed port.

For visual / manual testing of the settings page in a browser. Not used by the
shipped app — the real entry point is ``stock_tracker.app:main``.

    python -m stock_tracker.devserver        # serves http://127.0.0.1:8765/
"""
from __future__ import annotations

import logging
import os
import threading

from .config import config_path, configure_logging
from .domain.models import AssetType
from .persistence.config_store import ConfigStore
from .providers.binance import BinanceProvider, BinanceSearchProvider
from .providers.fallback import FallbackPriceProvider, FallbackSearchProvider
from .providers.finnhub import FinnhubProvider, FinnhubSearchProvider
from .providers.investing import InvestingClient, InvestingPriceProvider, InvestingResolver
from .providers.registry import ProviderRegistry, SearchRegistry
from .providers.yahoo import YahooClient, YahooFinanceProvider, YahooSearchProvider
from .services.facade import AppFacade
from .services.investing_service import InvestingLinkService
from .services.notifier import ChangeNotifier
from .services.poller import Poller
from .services.price_service import PriceService
from .services.quote_store import QuoteStore
from .services.settings_service import SettingsService
from .services.watchlist_service import WatchlistService
from .ui.settings_server import SettingsServer

log = logging.getLogger(__name__)


def main() -> None:
    configure_logging()
    port = int(os.environ.get("STOCK_TRACKER_DEV_PORT", "8765"))

    store = ConfigStore(config_path())
    snapshot = store.load()
    notifier = ChangeNotifier()
    quote_store = QuoteStore()
    watchlist = WatchlistService(store, snapshot.watchlist, on_change=notifier.bump)
    settings = SettingsService(store, snapshot.settings, on_change=notifier.bump)

    def stock_api_key() -> str:
        return os.environ.get("FINNHUB_API_KEY") or settings.get().finnhub_api_key or ""

    yahoo = YahooClient()
    investing_client = InvestingClient(edition=lambda: settings.get().investing_edition)
    investing_links = InvestingLinkService(
        InvestingResolver(investing_client), settings, watchlist
    )
    price_registry = ProviderRegistry(
        {
            AssetType.STOCK: FallbackPriceProvider(
                [
                    InvestingPriceProvider(investing_client, links=investing_links.links),
                    YahooFinanceProvider(client=yahoo),
                    FinnhubProvider(key_getter=stock_api_key),
                ]
            ),
            AssetType.CRYPTO: BinanceProvider(),
        }
    )
    search_registry = SearchRegistry(
        {
            AssetType.STOCK: FallbackSearchProvider(
                [YahooSearchProvider(client=yahoo), FinnhubSearchProvider(key_getter=stock_api_key)]
            ),
            AssetType.CRYPTO: BinanceSearchProvider(),
        }
    )
    poller = Poller(PriceService(price_registry, quote_store), watchlist, settings)
    investing_links.attach_poller(poller)
    facade = AppFacade(
        watchlist, settings, quote_store, search_registry, poller, notifier,
        investing=investing_links,
    )

    server = SettingsServer(facade, port=port)
    poller.start()
    server.start()
    log.info("Settings UI dev server on %s (Ctrl+C to stop)", server.url)

    stop = threading.Event()
    try:
        stop.wait()
    except KeyboardInterrupt:
        pass
    finally:
        poller.stop()
        server.stop()


if __name__ == "__main__":
    main()
