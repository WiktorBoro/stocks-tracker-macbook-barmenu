#!/usr/bin/env bash
# Install StockTracker.app to /Applications and optionally launch it at login
# via a LaunchAgent (no Automation permission prompt needed).
set -euo pipefail
cd "$(dirname "$0")"

APP="dist/StockTracker.app"
if [[ ! -d "$APP" ]]; then
  echo "No build found. Run ./build_app.sh first." >&2
  exit 1
fi

DEST="/Applications/StockTracker.app"
PLIST="$HOME/Library/LaunchAgents/com.wiktorboro.stocktracker.plist"

echo "Copying to /Applications…"
rm -rf "$DEST"
cp -R "$APP" "$DEST"
xattr -dr com.apple.quarantine "$DEST" 2>/dev/null || true  # not quarantined when built locally

read -r -p "Launch StockTracker automatically at login? [Y/n] " ans
if [[ ! "${ans:-Y}" =~ ^[Nn] ]]; then
  mkdir -p "$HOME/Library/LaunchAgents"
  cat > "$PLIST" <<PLISTEOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>com.wiktorboro.stocktracker</string>
    <key>ProgramArguments</key>
    <array><string>/usr/bin/open</string><string>$DEST</string></array>
    <key>RunAtLoad</key><true/>
    <key>ProcessType</key><string>Interactive</string>
</dict>
</plist>
PLISTEOF
  launchctl unload "$PLIST" 2>/dev/null || true
  launchctl load -w "$PLIST"
  echo "✅ Installed + set to launch at every login (and started now)."
  echo "   Look for 📈 in your menu bar."
  echo
  echo "If it doesn't auto-launch at your next login, the foolproof way is:"
  echo "  System Settings → General → Login Items → (+) → /Applications/StockTracker.app"
  echo
  echo "To turn autostart off later:"
  echo "  launchctl unload -w \"$PLIST\" && rm \"$PLIST\""
else
  open "$DEST"
  echo "✅ Installed (no autostart). Look for 📈 in your menu bar."
fi
