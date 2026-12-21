#!/usr/bin/env bash
# Installs the LaunchAgent that runs start.sh at login, and loads it now.
# It changes the Mac's login items: run it only with the owner's approval.
# ATALAYA_ENV_FILE and ATALAYA_LOG_FILE are passed on to render-launchagent.sh.
set -euo pipefail

scripts_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
label="local.atalaya.deploy"
plist="$HOME/Library/LaunchAgents/$label.plist"
domain="gui/$(id -u)"
log_file="${ATALAYA_LOG_FILE:-$HOME/Library/Logs/atalaya/launchagent.log}"
export ATALAYA_LOG_FILE="$log_file"

staging_dir="$(mktemp -d)"
trap 'rm -rf "$staging_dir"' EXIT

"$scripts_dir/render-launchagent.sh" "$staging_dir/$label.plist"
plutil -lint "$staging_dir/$label.plist"

# launchd does not create the folder of the log file.
mkdir -p "$(dirname "$log_file")" "$HOME/Library/LaunchAgents"
cp "$staging_dir/$label.plist" "$plist"

if launchctl print "$domain/$label" >/dev/null 2>&1; then
  launchctl bootout "$domain/$label"
fi
launchctl bootstrap "$domain" "$plist"
echo "installed: $plist"
