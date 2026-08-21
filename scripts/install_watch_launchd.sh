#!/usr/bin/env bash
# Installs a launchd agent that runs `cv-check watch` as a background process:
# started at login, kept alive (restarts if it crashes), polls every 10 minutes.
# Usage: ./scripts/install_watch_launchd.sh
set -euo pipefail
cd "$(dirname "$0")/.."

LABEL="com.user.cybervidya-attendance-watch"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
BIN="$(pwd)/.venv/bin/cv-check"
OUT_LOG="$HOME/Library/Logs/$LABEL.stdout.log"
ERR_LOG="$HOME/Library/Logs/$LABEL.stderr.log"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>$LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>$BIN</string>
        <string>watch</string>
    </array>
    <key>WorkingDirectory</key><string>$(pwd)</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PYTHONUNBUFFERED</key><string>1</string>
    </dict>
    <key>RunAtLoad</key><true/>
    <key>KeepAlive</key><true/>
    <key>ProcessType</key><string>Background</string>
    <key>StandardOutPath</key><string>$OUT_LOG</string>
    <key>StandardErrorPath</key><string>$ERR_LOG</string>
</dict>
</plist>
EOF

chmod 644 "$PLIST"
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
echo "Installed: starts at login, kept alive, polls every 10 min. Logs:"
echo "  tail -f $OUT_LOG"
echo "Uninstall: launchctl unload $PLIST && rm $PLIST"
