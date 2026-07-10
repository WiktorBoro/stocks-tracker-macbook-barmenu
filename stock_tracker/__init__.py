"""StockTracker — a layered macOS menu-bar app for live stock & crypto prices.

Layers (each depends only on the ones listed below it):

    ui           presentation: rumps menu bar + local web settings UI
    services     application logic: polling, watchlist, settings, facade
    providers    data access: Yahoo Finance (stocks), Binance (crypto)
    persistence  infrastructure: JSON config store
    domain       pure business types (no I/O)
"""
from __future__ import annotations

import warnings

# macOS system Python links LibreSSL, so urllib3 v2 emits a benign warning the
# first time `requests` is imported. Silence it here — before any submodule
# pulls in requests — so it never clutters the user's console.
warnings.filterwarnings("ignore", message=r"urllib3 v2 only supports OpenSSL")
# In a py2app bundle requests may not detect charset_normalizer; harmless for
# our JSON APIs (and Yahoo goes through curl_cffi anyway).
warnings.filterwarnings("ignore", message=r"Unable to find acceptable character detection")

__version__ = "1.0.0"
