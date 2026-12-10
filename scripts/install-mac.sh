#!/bin/bash
# One-time setup on the Mac. Run:  bash ~/Claude/quant-trader/scripts/install-mac.sh
# - creates a Python environment and installs the requirements
# - registers a background service (launchd) that starts at login, restarts
#   if it crashes, and keeps the Mac awake while it's plugged in (caffeinate -s)
# Paper trading only. Undo with scripts/uninstall-mac.sh
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.quanttrader.daemon"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
cd "$DIR"

PY="$(command -v python3 || true)"
if [ -z "$PY" ]; then echo "python3 not found. Install it with: xcode-select --install"; exit 1; fi
echo "Using $PY ($($PY --version))"
[ -d .venv ] || "$PY" -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

if [ ! -f .env ]; then cp .env.example .env; fi
grep -q '^KALSHI_ENV=prod' .env || sed -i '' 's/^KALSHI_ENV=.*/KALSHI_ENV=prod/' .env
chmod 600 .env
mkdir -p data

mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/caffeinate</string><string>-s</string>
    <string>$DIR/.venv/bin/python</string><string>-m</string><string>qt.daemon</string>
  </array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$DIR/data/daemon.log</string>
  <key>StandardErrorPath</key><string>$DIR/data/daemon.log</string>
</dict></plist>
PL

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
sleep 3
if launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1; then
  echo "Running. Log: $DIR/data/daemon.log   Dashboard: $DIR/data/dashboard.html"
else
  echo "Service did not start; check $DIR/data/daemon.log"; exit 1
fi
