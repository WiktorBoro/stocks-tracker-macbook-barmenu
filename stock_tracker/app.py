"""Composition root — wires every layer together and runs the app.

This is the only module that knows about all layers at once. Everything it
constructs depends inward; nothing here contains business logic.
"""
from __future__ import annotations

import logging
import os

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

log = logging.getLogger(__name__)


def main() -> None:
    configure_logging()

    # -- infrastructure --------------------------------------------------
    store = ConfigStore(config_path())
    snapshot = store.load()
    notifier = ChangeNotifier()

    # -- services (settings first: providers read the Finnhub key from it) ---
    quote_store = QuoteStore()
    watchlist = WatchlistService(store, snapshot.watchlist, on_change=notifier.bump)
    settings = SettingsService(store, snapshot.settings, on_change=notifier.bump)

    # -- data providers --------------------------------------------------
    # Stocks: Yahoo (no key) first, Finnhub (optional key) as an automatic
    # fallback. The key is read live from settings / the FINNHUB_API_KEY env var.
    def stock_api_key() -> str:
        return os.environ.get("FINNHUB_API_KEY") or settings.get().finnhub_api_key or ""

    yahoo = YahooClient()  # shared cookie/crumb/rate-limit backoff for price + search
    # Investing.com: real-time prices for the listings the user linked by hand
    # (Yahoo delays European exchanges by ~15 min). It only ever answers for
    # linked instruments, so Yahoo still covers the rest — and covers those too
    # whenever Investing is throttling or a link goes bad.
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

    price_service = PriceService(price_registry, quote_store)
    poller = Poller(price_service, watchlist, settings)
    investing_links.attach_poller(poller)  # links are created before the poller exists
    facade = AppFacade(
        watchlist, settings, quote_store, search_registry, poller, notifier,
        investing=investing_links,
    )

    # -- presentation ----------------------------------------------------
    # Imported lazily so the heavy AppKit/rumps import only happens when we
    # actually run the GUI (keeps the service layer importable in tests/CI).
    from .ui.menubar_app import MenuBarController
    from .ui.settings_server import SettingsServer

    server = SettingsServer(facade)  # binds its port on construction

    def shutdown() -> None:
        log.info("Shutting down…")
        poller.stop()
        server.stop()

    controller = MenuBarController(
        facade=facade,
        watchlist=watchlist,
        settings=settings,
        quote_store=quote_store,
        notifier=notifier,
        settings_url=server.url,
        on_quit=shutdown,
    )

    poller.start()
    server.start()
    log.info("StockTracker running. Settings UI: %s", server.url)
    try:
        controller.run()
    finally:
        shutdown()


if __name__ == "__main__":
    main()
