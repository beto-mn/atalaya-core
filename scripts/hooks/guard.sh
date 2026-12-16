#!/usr/bin/env bash
# Runs the command it receives, except on hotfix/ branches, where it exits 0.
# Every git hook goes through this script, so a hotfix/ branch skips all of them.
set -euo pipefail

branch=$(git branch --show-current)

case "$branch" in
  hotfix/*) exit 0 ;;
esac

exec "$@"
