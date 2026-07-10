#!/usr/bin/env bash
# Build StockTracker.app — a standalone macOS menu-bar app — with py2app.
set -euo pipefail
cd "$(dirname "$0")"

if [[ ! -d .venv ]]; then
  echo "Creating virtual environment…"
  python3 -m venv .venv
  ./.venv/bin/python -m pip install --upgrade pip
fi
./.venv/bin/python -m pip install -q -r requirements.txt py2app

echo "Building… (this takes a minute)"
rm -rf build dist
./.venv/bin/python setup.py py2app >/dev/null

echo
echo "✅ Built: dist/StockTracker.app"
echo "   Next: ./install_app.sh   (copies it to /Applications + optional launch-at-login)"
