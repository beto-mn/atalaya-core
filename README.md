# atalaya-core

Atalaya core: FastAPI backend, tech radar collectors, change queue, second-brain chatbot, and Mac sync agent.

## Requirements

- Python 3.13
- [uv](https://docs.astral.sh/uv/)
- [gitleaks](https://github.com/gitleaks/gitleaks), to scan for secrets (needed by the git hooks)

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

## Git hooks

The hooks check branch names, commit messages and the quality gates before code leaves your machine. They use [pre-commit](https://pre-commit.com/), which `uv sync` installs. Install them once per clone:

```sh
uv run pre-commit install
```

| Hook | What it runs |
|---|---|
| `pre-commit` | Branch name, `ruff check`, `ruff format --check`, `mypy`, gitleaks on the staged changes, and general checks (trailing whitespace, end of file, YAML syntax, large files, merge conflict markers, private keys). |
| `commit-msg` | Commit message format and gitmoji. |
| `prepare-commit-msg` | Rewrites the message of a local merge as `🔀 merge(<origin>): into <destination>`. |
| `pre-push` | `ruff check`, `ruff format --check`, `mypy`, `pytest` and gitleaks on the history. |

Hooks do not run on `hotfix/` branches. The hook scripts live in [`scripts/hooks/`](scripts/hooks).

### Branch names

`<type>/ata-<n>-<word>`: one of the types `feat`, `fix`, `chore`, `docs`, `refactor`, `test`, `ci`, `build`, `perf`, `style` or `hotfix`, the issue number, and a single word of up to 15 characters in `[a-z0-9]`. For example, `feat/ata-12-expenses`. `main` and `master` are not validated.

### Commit messages

`<gitmoji> <type>(<scope>): <subject>`

- The scope is optional and free text. There is no `!` breaking-change marker, and the subject can start with any letter case.
- The gitmoji is optional in commits. If present, it must match the type.
- Types and gitmojis: ✨ `feat`, 🐛 `fix`, 🔧 `chore`, 📝 `docs`, ♻️ `refactor`, ✅ `test`, 👷 `ci`, 🏗️ `build`, ⚡️ `perf`, 🎨 `style`, ⏪ `revert`, 🔀 `merge`. Each gitmoji is also accepted without its variation selector.

For example: `✨ feat(api): add monthly expenses endpoint`.

### Pull request titles

The `PR title` workflow applies the same rules to the title, with two additions: the gitmoji is required, and the title ends with the issue ID, `(ATA-<n>)`, equal to the ID in the branch name. For example: `✨ feat(api): add monthly expenses endpoint (ATA-12)`.
