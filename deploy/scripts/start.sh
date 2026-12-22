#!/usr/bin/env bash
# Starts Docker Desktop if it is not running, waits for the engine and brings Atalaya up.
# The LaunchAgent runs it at login. ATALAYA_ENV_FILE is the env file (default below);
# DOCKER_WAIT_SECONDS is how long to wait for the engine.
set -euo pipefail

deploy_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Exported because docker-compose.yml reads it for the `env_file` of `api`.
export ATALAYA_ENV_FILE="${ATALAYA_ENV_FILE:-$HOME/.config/atalaya/atalaya.env}"
wait_seconds="${DOCKER_WAIT_SECONDS:-180}"

if [[ ! -f "$ATALAYA_ENV_FILE" ]]; then
  echo "start: env file not found: $ATALAYA_ENV_FILE" >&2
  exit 1
fi

if ! docker info >/dev/null 2>&1; then
  open -a Docker
  deadline=$((SECONDS + wait_seconds))
  until docker info >/dev/null 2>&1; do
    if ((SECONDS >= deadline)); then
      echo "start: the Docker engine did not answer in ${wait_seconds}s" >&2
      exit 1
    fi
    sleep 2
  done
fi

docker compose --env-file "$ATALAYA_ENV_FILE" -f "$deploy_dir/docker-compose.yml" up -d
