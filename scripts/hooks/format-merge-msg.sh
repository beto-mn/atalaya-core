#!/usr/bin/env bash
# Rewrites the message of a local merge commit as "🔀 merge(<origin>): into <destination>",
# so it passes the commit-msg hook. Other commits (regular, squash, amend) are untouched.
# Usage: format-merge-msg.sh <message-file>
# pre-commit exposes the commit source in PRE_COMMIT_COMMIT_MSG_SOURCE.
set -euo pipefail

message_file="${1:?usage: format-merge-msg.sh <message-file>}"

[ "${PRE_COMMIT_COMMIT_MSG_SOURCE:-}" = "merge" ] || exit 0
grep -qE '^🔀 merge\(' "$message_file" && exit 0

destination=$(git branch --show-current)

# Local branch names that point at the merged commit, ignoring HEAD and remotes.
origin=$(git log -1 --format='%D' MERGE_HEAD 2>/dev/null \
  | tr ',' '\n' | sed 's/^ *//' | grep -v 'HEAD' | grep -v 'origin/' | head -n 1 || true)

if [ -z "$origin" ]; then
  origin=$(grep -oE "'[^']+'" "$message_file" | head -n 1 | tr -d "'" || true)
fi

printf '🔀 merge(%s): into %s\n' "$origin" "$destination" > "$message_file"
