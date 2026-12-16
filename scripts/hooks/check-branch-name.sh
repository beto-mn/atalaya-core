#!/usr/bin/env bash
# Validates the current branch name: <type>/ata-<n>-<word>.
# main and master are protected branches and are not validated.
# A detached HEAD has no branch name, so the check passes.
set -euo pipefail

branch=$(git branch --show-current)

case "$branch" in
  "" | main | master) exit 0 ;;
esac

pattern='^(feat|fix|chore|docs|refactor|test|ci|build|perf|style|hotfix)/ata-[0-9]+-[a-z0-9]{1,15}$'

if [[ "$branch" =~ $pattern ]]; then
  exit 0
fi

{
  echo "error: branch '$branch' does not follow <type>/ata-<n>-<word>."
  echo "  types:   feat fix chore docs refactor test ci build perf style hotfix"
  echo "  word:    1 to 15 characters in [a-z0-9]"
  echo "  example: feat/ata-12-expenses"
} >&2
exit 1
