#!/usr/bin/env bash
# Unloads the LaunchAgent and deletes its plist. It does not stop the containers
# (see the README for that).
set -euo pipefail

label="local.atalaya.deploy"
plist="$HOME/Library/LaunchAgents/$label.plist"
domain="gui/$(id -u)"

if launchctl print "$domain/$label" >/dev/null 2>&1; then
  launchctl bootout "$domain/$label"
fi
rm -f "$plist"
echo "uninstalled: $label"
