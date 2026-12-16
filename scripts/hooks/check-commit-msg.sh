#!/usr/bin/env bash
# Validates the first line of a commit message (or a PR title):
#   <gitmoji> <type>(<scope>): <subject>
# The gitmoji is optional unless --require-gitmoji is given. When present, it must
# match the type. There is no "!" marker and the scope is free text.
# Usage: check-commit-msg.sh [--require-gitmoji] <message-file>
set -euo pipefail

require_gitmoji=0
if [ "${1:-}" = "--require-gitmoji" ]; then
  require_gitmoji=1
  shift
fi

message_file="${1:?usage: check-commit-msg.sh [--require-gitmoji] <message-file>}"
subject=$(grep -v '^#' "$message_file" | head -n 1 || true)

types='feat|fix|chore|docs|refactor|test|ci|build|perf|style|revert|merge'
conventional="^($types)(\([^()]+\))?: .+"
format='[<gitmoji> ]<type>(<scope>): <subject>'

# Each gitmoji is accepted with and without the variation selector (U+FE0F).
accepted_gitmojis() {
  case "$1" in
    feat) echo "✨" ;;
    fix) echo "🐛" ;;
    chore) echo "🔧" ;;
    docs) echo "📝" ;;
    refactor) echo "♻️ ♻" ;;
    test) echo "✅" ;;
    ci) echo "👷" ;;
    build) echo "🏗️ 🏗" ;;
    perf) echo "⚡️ ⚡" ;;
    style) echo "🎨" ;;
    revert) echo "⏪" ;;
    merge) echo "🔀" ;;
  esac
}

fail() {
  {
    echo "error: $1"
    echo "  format:  $format"
    echo "  types:   ${types//|/ }"
    echo "  example: ✨ feat(api): add monthly expenses endpoint"
  } >&2
  exit 1
}

if [[ "$subject" =~ $conventional ]]; then
  [ "$require_gitmoji" = 0 ] || fail "the gitmoji is required: '$subject'"
  exit 0
fi

gitmoji="${subject%% *}"
rest="${subject#* }"

[[ "$subject" == *" "* && "$rest" =~ $conventional ]] || fail "invalid commit message: '$subject'"

type="${rest%%[(:]*}"
for accepted in $(accepted_gitmojis "$type"); do
  [ "$gitmoji" = "$accepted" ] && exit 0
done

fail "gitmoji '$gitmoji' does not match type '$type'. Expected: $(accepted_gitmojis "$type" | cut -d' ' -f1)"
