#!/usr/bin/env bash
# Launch StockTracker in its virtual environment.
set -euo pipefail
cd "$(dirname "$0")"

if [[ ! -d .venv ]]; then
  echo "Creating virtual environment…"
  python3 -m venv .venv
  ./.venv/bin/python -m pip install --upgrade pip
fi

# Always ensure dependencies are present (fast no-op when already satisfied);
# this keeps an existing .venv up to date when requirements.txt changes.
./.venv/bin/python -m pip install -q -r requirements.txt

exec ./.venv/bin/python -m stock_tracker
