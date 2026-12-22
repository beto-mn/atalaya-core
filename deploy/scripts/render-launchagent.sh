#!/usr/bin/env bash
# Writes the LaunchAgent plist, filled in for this clone, to the file given as the argument.
# Usage: render-launchagent.sh <output-file>
# ATALAYA_ENV_FILE is the env file (default below); ATALAYA_LOG_FILE is where launchd writes
# the output of start.sh.
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: render-launchagent.sh <output-file>" >&2
  exit 2
fi
output_file="$1"

deploy_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
start_script="$deploy_dir/scripts/start.sh"
env_file="${ATALAYA_ENV_FILE:-$HOME/.config/atalaya/atalaya.env}"
log_file="${ATALAYA_LOG_FILE:-$HOME/Library/Logs/atalaya/launchagent.log}"

# The values go into sed and into XML, so these characters are refused instead of escaped.
for value in "$start_script" "$env_file" "$log_file" "$HOME"; do
  case "$value" in
    *[\&\|\<\>\\]*)
      echo "render: a path has a character that is not supported (& | < > \\)" >&2
      exit 1
      ;;
  esac
done

# The template sets PATH itself, because launchd starts jobs with a minimal one and the Docker
# CLI lives in /usr/local/bin, or in ~/.docker/bin when Docker Desktop is installed per user.
sed \
  -e "s|__START_SCRIPT__|$start_script|g" \
  -e "s|__ENV_FILE__|$env_file|g" \
  -e "s|__LOG_FILE__|$log_file|g" \
  -e "s|__HOME_DIR__|$HOME|g" \
  "$deploy_dir/launchagent/local.atalaya.deploy.plist.template" >"$output_file"
