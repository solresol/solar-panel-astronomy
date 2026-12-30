#!/bin/sh
# Cron invoking this file must preserve stdout/stderr for mail/status monitoring.
set -eu
cd "$(dirname "$0")"
umask 077
cache="$HOME/.local/share/solar-panel-astronomy"
mkdir -p "$cache"
exec 9>"$cache/monthly.lock"
flock -n 9 || { echo "Solar astronomy update already running"; exit 1; }
.venv/bin/python refresh_data.py --cache "$cache"
stage=$(mktemp -d "$cache/stage.XXXXXXXX")
trap 'rm -f "$stage/index.html" "$stage/results.json" "$stage/paint-the-sky.png" "$stage/sky-ratio.png" "$stage/lunar-sky.png" "$stage/moon-phase.png"; rmdir "$stage" 2>/dev/null || true' EXIT
.venv/bin/python monthly_analysis.py --cache "$cache" --output "$stage"
.venv/bin/python publish_monthly.py --output "$stage" --config "$HOME/.config/solar-panel-astronomy/cloudflare.ini"
mkdir -p "$cache/history"
release="$cache/history/$(date -u +%Y-%m-%dT%H%M%SZ).json"
cp "$stage/results.json" "$release.pending"
mv "$release.pending" "$release"
echo "Solar-panel astronomy updated and all public assets verified."
