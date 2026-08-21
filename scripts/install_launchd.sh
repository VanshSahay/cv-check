#!/usr/bin/env bash
# Installs a launchd agent that runs the attendance check Mon–Sat at a chosen time.
# Usage: ./scripts/install_launchd.sh [HH:MM]   (default 17:30 — 5:30pm)
set -euo pipefail
cd "$(dirname "$0")/.."

TIME="${1:-17:30}"
HOUR="${TIME%%:*}"
MIN="${TIME##*:}"
[[ "$HOUR" =~ ^[0-9]{1,2}$ && "$MIN" =~ ^[0-9]{1,2}$ ]] || { echo "bad time '$TIME' (use HH:MM)" >&2; exit 1; }

LABEL="com.user.cybervidya-attendance-check"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
BIN="$(pwd)/.venv/bin/cv-check"
OUT_LOG="$HOME/Library/Logs/$LABEL.stdout.log"
ERR_LOG="$HOME/Library/Logs/$LABEL.stderr.log"

# One StartCalendarInterval entry per weekday (launchd accepts an array).
CAL_INTERVALS=""
for d in 1 2 3 4 5 6; do
    CAL_INTERVALS+="        <dict>
            <key>Hour</key><integer>$((10#$HOUR))</integer>
            <key>Minute</key><integer>$((10#$MIN))</integer>
            <key>Weekday</key><integer>$d</integer>
        </dict>
"
done

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>$LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>$BIN</string>
        <string>check</string>
    </array>
    <key>WorkingDirectory</key><string>$(pwd)</string>
    <key>StandardOutPath</key><string>$OUT_LOG</string>
    <key>StandardErrorPath</key><string>$ERR_LOG</string>
    <key>StartCalendarInterval</key>
    <array>
$CAL_INTERVALS    </array>
</dict>
</plist>
EOF

launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
echo "Installed: runs daily Mon–Sat at $TIME. Logs:"
echo "  tail -f $OUT_LOG"
echo "  tail -f $ERR_LOG"
echo "Uninstall: launchctl unload $PLIST && rm $PLIST"
