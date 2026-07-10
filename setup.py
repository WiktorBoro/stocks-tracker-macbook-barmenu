"""py2app build config — bundles StockTracker into a standalone macOS .app.

    pip install py2app
    python setup.py py2app          # -> dist/StockTracker.app

The app is a menu-bar utility (LSUIElement) so it has no Dock icon.
"""
from setuptools import setup

APP = ["run_app.py"]

OPTIONS = {
    "argv_emulation": False,
    "plist": {
        "LSUIElement": True,  # menu-bar only — no Dock icon / app-switcher entry
        "CFBundleName": "StockTracker",
        "CFBundleDisplayName": "StockTracker",
        "CFBundleIdentifier": "com.wiktorboro.stocktracker",
        "CFBundleVersion": "1.0.0",
        "CFBundleShortVersionString": "1.0.0",
        "NSHighResolutionCapable": True,
    },
    # Bundle these packages whole (pulls in their data files, incl. the web/ UI
    # assets and curl_cffi's native libcurl binaries).
    "packages": [
        "stock_tracker",
        "rumps",
        "curl_cffi",
        "cffi",
        "certifi",
        "requests",
        "urllib3",
        "charset_normalizer",
        "idna",
    ],
    "includes": ["_cffi_backend"],
}

setup(
    name="StockTracker",
    app=APP,
    options={"py2app": OPTIONS},
    setup_requires=["py2app"],
)
