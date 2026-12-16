# atalaya-core

Atalaya core: FastAPI backend, tech radar collectors, change queue, second-brain chatbot, and Mac sync agent.

## Requirements

- Python 3.13
- [uv](https://docs.astral.sh/uv/)

## Setup

```sh
uv sync
```

## Run

```sh
uv run uvicorn atalaya_core.main:create_app --factory
```

| Endpoint | Description |
|---|---|
| `GET /api/health` | `200 {"status": "ok", "version": "<package version>"}` |
| `GET /api/openapi.json` | OpenAPI schema. The Swagger UI and ReDoc pages are disabled: they load assets from an external CDN. |

Every error response is `{"error_code": "<code>"}` (for example `not_found`, `method_not_allowed`, `validation_error`, `internal_error`). Responses and logs never include paths, messages or tracebacks.

## Configuration

Settings are read from environment variables with the `ATALAYA_` prefix. The app reads the process environment only; it does not read `.env` files. See [`.env.example`](.env.example) for the variables.

To use them locally, export the variables, or copy `.env.example` to `.env` and let uv load it:

```sh
cp .env.example .env
uv run --env-file .env uvicorn atalaya_core.main:create_app --factory
```

| Variable | Values | Default |
|---|---|---|
| `ATALAYA_ENV` | `dev`, `prod` | `dev` |
| `ATALAYA_LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR` | `INFO` |

## Quality gates

Run each gate from the repo root. CI runs the same commands, plus a gitleaks scan, on every pull request.

| Gate | Command |
|---|---|
| Lint | `uv run ruff check .` |
| Format | `uv run ruff format --check .` |
| Types (strict) | `uv run mypy` |
| Tests | `uv run pytest` |
| Secrets | `gitleaks dir . --no-banner --redact` |
