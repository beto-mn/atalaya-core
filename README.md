# atalaya-core

Atalaya core: FastAPI backend, tech radar collectors, and second-brain chatbot, plus the local deployment of the whole app.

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
| `GET /api/health` | `200 {"status": "ok", "version": "<package version>", "database": "ok" \| "unavailable"}`. Always `200`; `database` reports whether the database answers a query. |
| `GET /api/radar/items` | A page of radar items. See [Radar API](#radar-api). |
| `GET /api/radar/items/{id}` | One radar item, in any state. See [Radar API](#radar-api). |
| `PATCH /api/radar/items/{id}` | Change the state or the note of an item. See [Radar API](#radar-api). |
| `POST /api/radar/items` | Capture a link by hand. See [Radar API](#radar-api). |
| `GET /api/radar/sources` | The sources of the radar and how their last capture went. See [Radar API](#radar-api). |
| `GET /api/openapi.json` | OpenAPI schema. The Swagger UI and ReDoc pages are disabled: they load assets from an external CDN. |

Every error response is `{"error_code": "<code>"}` (for example `not_found`, `method_not_allowed`, `validation_error`, `internal_error`, `network_not_allowed`, `host_not_allowed`, `origin_not_allowed`). Responses and logs never include paths, messages or tracebacks.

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
| `ATALAYA_DB_PATH` | Path of the SQLite file | `/data/atalaya.db` |
| `ATALAYA_ALLOWED_NETWORKS` | JSON array of networks in CIDR notation | `["127.0.0.0/8", "::1/128"]` |
| `ATALAYA_ALLOWED_HOSTS` | JSON array of `Host` values, with the port | `["localhost:9000", "127.0.0.1:9000"]` |
| `ATALAYA_ALLOWED_ORIGINS` | JSON array of `Origin` values | `["http://localhost:9000", "http://127.0.0.1:9000"]` |
| `ATALAYA_TRUSTED_PROXIES` | JSON array of proxy addresses or networks | `[]` |
| `ATALAYA_RADAR_SOURCES_PATH` | Path of the radar sources file (see [Radar](#radar)) | unset: no capture jobs |
| `ATALAYA_JUDGMENT_CONFIG_PATH` | Path of the judgment file with the prompt and the pillars (see [AI judgment](#ai-judgment)) | unset: the judgment job ends in error |
| `ATALAYA_ANTHROPIC_API_KEY` | Anthropic API key. Never in the repo, the logs or an error | unset: the judgment job ends in error |
| `ATALAYA_JUDGMENT_MODEL` | Model of the judgment | `claude-sonnet-5-5` |
| `ATALAYA_JUDGMENT_DAILY_CAP` | Integer, 1 or more: most items sent to the model per daily run | `100` |
| `ATALAYA_TIMEZONE` | IANA timezone name, such as `America/Mexico_City`. Its midnight starts "today" in the [radar summary](#get-apiradarsummary); an unknown name stops the app at startup | `UTC` |
| `ATALAYA_PRIORITY_WEIGHTS` | JSON object with `hit`, `interaction` and `consistency`, each finite and from 0, adding up to 1 (see [Priority score](#priority-score)) | `{"hit": 0.6, "interaction": 0.25, "consistency": 0.15}` |
| `ATALAYA_PRIORITY_HIT_CAP` | Finite number greater than 1 | `10` |
| `ATALAYA_PRIORITY_INTERACTION_CAP` | Finite number greater than 1 | `3` |
| `ATALAYA_PRIORITY_HALF_LIFE_DAYS` | Finite number greater than 0 | `7` |
| `ATALAYA_PRIORITY_BASELINE_SIZE` | Integer, 1 or more, and not below the minimum | `20` |
| `ATALAYA_PRIORITY_MIN_BASELINE` | Integer, 1 or more, and not above the baseline size | `5` |
| `ATALAYA_PRIORITY_HIT_THRESHOLD` | Finite number greater than 0 | `3` |

List variables are JSON arrays (`ATALAYA_ALLOWED_HOSTS='["atalaya.example:9000"]'`). A value that is not valid JSON, or a network that does not parse, stops the app at startup. An empty list (`[]`) is valid and allows nothing.

In a `.env` file loaded with `uv run --env-file`, write these values between single quotes: `ATALAYA_ALLOWED_HOSTS='["atalaya.example:9000"]'`, as [`.env.example`](.env.example) does. Without the quotes uv may misread the line: depending on the value it either strips the inner quotes, so the app stops at startup, or prints a warning and ignores that line and every line after it.

## Database

SQLite through SQLModel (synchronous sessions). Every connection runs with `journal_mode=WAL`, `busy_timeout=5000` and `foreign_keys=ON`. Routes get a session per request with the `SessionDep` dependency from `atalaya_core.db`.

Alembic is the only thing that changes the schema. `api` applies the migrations (`upgrade head`) on startup. If that fails, `api` does not start and logs `startup_failed error_code=migration_failed`, without the database path or the driver message.

Migrations live in `src/atalaya_core/migrations/versions/`. To add one, for example when a module adds its tables:

```sh
uv run alembic revision -m "add expenses table"
```

Write the `upgrade()` and `downgrade()` operations in the generated file. To apply migrations by hand, run `uv run alembic upgrade head`; it opens the file at `ATALAYA_DB_PATH`. Run these commands with a writable `ATALAYA_DB_PATH` (see [Configuration](#configuration)), because the default `/data/atalaya.db` only exists in the container.

## Request checks

Every request passes three checks before it reaches a route. They run in a middleware that wraps the whole app, so they cover every route, unknown paths and `OPTIONS` too. A request that fails a check gets `403` with `{"error_code": "<code>"}` and nothing else.

| Check | Applies to | Rejects with |
|---|---|---|
| Network | Every request | `network_not_allowed`: the source address is not in `ATALAYA_ALLOWED_NETWORKS` |
| `Host` | Every request | `host_not_allowed`: the request has no `Host`, more than one, or a value not in `ATALAYA_ALLOWED_HOSTS` (case-insensitive) |
| `Origin` | Every method except `GET`, `HEAD` and `OPTIONS` | `origin_not_allowed`: no `Origin`, more than one, or a value not in `ATALAYA_ALLOWED_ORIGINS` |

The checks fail closed. A check that cannot be evaluated rejects the request: an unreadable client address, a repeated `Host`, a malformed `X-Forwarded-For`, an empty allow list. There are no exemptions: `/api/health` follows the same rules. Non-HTTP connections (WebSocket) are closed. A rejection is logged as `request_rejected error_code=<code> method=<method>`, without the address, host or path.

An IPv4 address that arrives in IPv6 form (`::ffff:a.b.c.d`, as a dual-stack listener reports it) is evaluated as its IPv4 address. Write IPv4 networks in `ATALAYA_ALLOWED_NETWORKS` and IPv4 proxies in `ATALAYA_TRUSTED_PROXIES` in IPv4 notation. An entry such as `::ffff:0:0/96` never matches.

![Order of the request checks](docs/diagrams/request-checks.svg)

### Behind the `web` proxy

The API sees the address of the proxy as the source of every request. The real client address comes from `X-Forwarded-For`, and the app trusts that header only when the request comes from a proxy listed in `ATALAYA_TRUSTED_PROXIES`. For any other source the header is ignored. For a trusted proxy the header must be present and hold exactly one address, or the request is rejected.

The proxy must therefore:

- **replace** `X-Forwarded-For` with the address it sees for its client, never append to a value the client sent;
- **preserve** the `Host` header the browser sent, so the `Host` check sees the original value;
- be listed in `ATALAYA_TRUSTED_PROXIES` by its address on the network it shares with the API.

The proxy's own upstream name is never added to `ATALAYA_ALLOWED_HOSTS`.

### Local development

The defaults match the deployment (`localhost:9000`, database at `/data/atalaya.db`), so a core started on `127.0.0.1:8000` with no variables does not start: the database directory does not exist outside the container. To work against it, for example to generate the API types or to run the dev server of the web frontend, point it to a writable database and allow the `Host` and `Origin` values those tools send:

```sh
mkdir -p data
export ATALAYA_DB_PATH=./data/atalaya.db
export ATALAYA_ALLOWED_HOSTS='["127.0.0.1:8000"]'
export ATALAYA_ALLOWED_ORIGINS='["http://localhost:5173"]'
uv run uvicorn atalaya_core.main:create_app --factory
```

`*.db` files are in `.gitignore`, so the database stays out of git.

| Caller | `Host` it sends | `Origin` it sends |
|---|---|---|
| A request straight to core (`http://127.0.0.1:8000/api/openapi.json`, as the API type generation does) | `127.0.0.1:8000` | none (reads need no `Origin`) |
| The dev server of the web frontend at `http://localhost:5173`, which forwards `/api` to core | `127.0.0.1:8000`: the dev server proxy rewrites `Host` to the address of core | `http://localhost:5173` on writes: the proxy does not change `Origin` |

`ATALAYA_ALLOWED_HOSTS` must contain the `Host` that actually reaches core, which is the core address in both cases. The source address is loopback in both cases, so `ATALAYA_ALLOWED_NETWORKS` keeps its default. Do not use these values in a deployment.

## Scheduled jobs

Jobs run on a scheduler inside the `api` process: it starts and stops with the app, and needs no other service. It keeps no state of its own: every run is a row in the `job_run` table, and that table decides what is overdue.

![Job scheduler flow](docs/diagrams/job-scheduler.svg)

### Register a job

A job is a `Job` (`kind`, `source_id`, `period` and an async `run` function that returns a `JobResult`). Add it to `registered_jobs` in `src/atalaya_core/jobs/registry.py`, which is the only place to touch; the scheduler does not change.

The registry already adds the capture jobs of the radar (`rss_jobs`, one per source of the [sources file](#radar)) the daily `priority` job (`priority_jobs`, see [Priority score](#priority-score)) and the daily `judgment` job (`judgment_jobs`, see [AI judgment](#ai-judgment)).

```python
from datetime import timedelta

from atalaya_core.jobs.scheduler import Job, JobError, JobKind, JobResult


def registered_jobs(settings: Settings, engine: Engine) -> list[Job]:
    async def capture_feed() -> JobResult:
        stored = await fetch_and_store()  # your code
        return JobResult(items_new=stored)

    return [Job(JobKind.CAPTURE, "src_example", timedelta(days=1), capture_feed)]
```

- `kind` is `capture`, `retention`, `priority` or `judgment`. `source_id` names the source a capture covers, and is `None` for a job that covers every source. There is one job per `(kind, source_id)`: a duplicate stops the app from starting.
- `run` reports expected failures by raising `JobError("<code>")` or by returning `JobResult(items_new=n, error_code="<code>")`, which keeps the items it stored. Codes are short and fixed, such as `fetch_timeout`. Never put a message with content in them.

### When a job runs

The scheduler checks its jobs when the app starts and then every 60 seconds. A job is overdue when it never ran, or when its latest run started more than one `period` ago.

- An overdue job runs **once**, however many periods it missed. This covers a Mac that slept, or an app that was stopped.
- Two runs of the same job never overlap: a job that is still running when it falls due again is skipped until it ends.
- A job that fails does not stop the app or the other jobs. It is tried again once its next period has passed.

### Run states and error codes

Each run is a `job_run` row with `status` `running`, `ok` or `error`, plus `started_at`, `finished_at` (UTC), `items_new` and `error_code`.

| `error_code` | Meaning |
|---|---|
| the job's own code | The job raised `JobError` or returned an `error_code`. |
| `job_failed` | The job raised any other exception. |
| `interrupted` | The app stopped while the job ran, or the run was still `running` when the app started again. |

Logs carry only job names, source ids, run ids and codes (`job_started`, `job_finished`, `job_skipped`, `job_interrupted`). They never include the message or the traceback of an exception. If the scheduler cannot read or write `job_run`, it logs `scheduler_error` and tries again on its next check.

## Radar

The radar captures what its sources publish and stores each item as is, without AI. A **source** is a place the radar reads from. The list of sources is configuration, not code, and it lives in a JSON file **outside the repo**: set `ATALAYA_RADAR_SOURCES_PATH` to its path. [`config/radar-sources.example.json`](config/radar-sources.example.json) is an example with invented sources; copy it and edit the copy.

```json
{
  "sources": [
    {
      "id": "src_example_blog",
      "name": "Example Blog",
      "kind": "rss",
      "market": "us",
      "platform": "web",
      "account": "example-blog",
      "url": "https://blog.example.com/feed.xml",
      "schedule": "daily",
      "retention_days": null
    }
  ]
}
```

| Field | Value |
|---|---|
| `id` | Stable identifier: lowercase letters, digits and `_`, up to 64 characters. Unique. `manual` is reserved for the fixed source of manual captures, which the app adds itself |
| `name` | Display name |
| `kind` | `rss` (RSS and Atom feeds), `trends` (a Google Trends "Trending now" feed) or `youtube` |
| `market` | `us`, `cn` or `mx` |
| `platform` | `web` for `rss`, `google_trends` for `trends`, `youtube` for `youtube` |
| `account` | The account the source follows, or `null`. Always `null` for `trends` |
| `url` | Absolute `http` or `https` URL of the feed, without credentials |
| `schedule` | `daily` |
| `retention_days` | How long the original data may be kept, or `null` for no limit |

Every field is required except `account` and `retention_days`, which may be omitted and then default to `null`. An unknown field is an error. If the file is missing or invalid, the app still starts: it registers no capture jobs and logs `radar_sources_failed error_code=sources_missing` or `sources_invalid` (a warning when the variable is not set, an error when it is set but the file cannot be read or is not valid). The log never includes the path or the content.

### RSS and Trends capture

![Radar data model](docs/diagrams/radar.svg)

Each `rss` and `trends` source has its own daily capture job (see [Scheduled jobs](#scheduled-jobs)), so a source that fails does not stop the others. A run downloads the feed, maps each entry to a `captured_item` row and stores the ones whose normalized URL is new. An item that already exists only gets its source fields refreshed (title, excerpt, format, traffic, duration, language, date); its `note` and `state` are never touched. Running a capture twice leaves the same rows.

- **Download.** One `GET` per run with the generic user agent `Atalaya-feed-reader/0.1`, no cookies, no credentials, no redirects, a 20 second limit for the whole download and a limit of 5 MiB for the response. The feed is parsed from the downloaded bytes only.
- **Content is data.** Titles and excerpts are stored as text and never interpreted. The excerpt is plain text, up to 500 characters. An entry whose link is not an `http` or `https` URL is skipped.
- **Trends.** A Trends item has `format = trend`, the search term as title and the approximate traffic (for example `500+`) in `approx_traffic`. The feed repeats one link for every term, so the item URL is `https://trends.google.com/trends/explore?q=<term>&geo=<country>`, with the country taken from the `market` of the source. Pictures and news items are not stored.
- **Podcasts.** An entry with an audio enclosure has `format = podcast` and its `duration_s`.

| `error_code` of the run | Meaning |
|---|---|
| `fetch_timeout` | The download took longer than 20 seconds |
| `fetch_error` | The connection failed |
| `http_status` | The server did not answer with a success status (a redirect counts) |
| `response_too_large` | The response is over 5 MiB |
| `parse_error` | The response is not a feed, or some entries could not be read (the others are stored) |
| `priority_failed` | The priority score of some items could not be computed (every item is stored, those without a new score). `parse_error` wins when entries were also skipped |

The state of a source (`ok`, `error` with its code, or `never` when it has no finished run) is the latest finished `job_run` of its capture job.

### Priority score

Each item has a priority score to order the radar by what is most worth doing now. Code computes it from the item's statistics (what hit, interaction, the account's consistency) and its freshness, plus a relevance judgment that is stored apart from the item. The formulas, defaults, rounding and an example are in [`docs/domain/calculations.md`](docs/domain/calculations.md). It is a heuristic, not a probability.

Four columns of `captured_item` hold the result: `performance_score`, `priority_score`, `priority_status` (`ok`, `no_performance_data` or `pending_judgment`) and `priority_computed_at`. Items that were never computed are `pending_judgment` with no scores.

- **Daily job.** The `priority` job covers every source and runs once a day, because freshness changes with time alone. It recomputes every item with the same `now`, committing every 200 items, so a capture waits for one chunk at most, and running the database work in a worker thread, off the event loop. It creates no items, so its runs have `items_new = 0`. An item is `pending_judgment` until it has a judgment: the app registers the job with a `JudgmentLookup` over the stored [AI judgments](#ai-judgment), which gives the relevance of the latest judgment of each item. `NoJudgment`, a lookup that has no relevance for any item, is the default of `priority_jobs` and `rss_jobs` when none is given.
- **One item.** `recompute_priority(session, item_id, now, settings, relevance)` in `atalaya_core.radar.recompute` computes one item and sets its four columns. It does **not** commit: the caller does, inside its own transaction. `relevance` is a `RelevanceLookup`, a callable from an item id to a number from 0 to 1 or `None`. It raises `ItemNotFoundError` for an id that does not exist and `InvalidRelevanceError` for a relevance outside 0 to 1, and in both cases changes nothing.
- **Today.** Three callers: the daily job, the judgment job, which recomputes each item it judges in the same transaction that stores the judgment, and the RSS and Trends capture, which recomputes every item it inserts or refreshes in the same transaction, in its own savepoint, with the capture time as `now`. A recompute that fails leaves that item stored without a new score and the run ends `priority_failed`. A change in an item's metrics that does not come through that capture shows in its score at the next daily run.

### AI judgment

A daily `judgment` job asks the Anthropic API for three things about each new item: its **relevance** (a number from 0 to 1), the **pillar** it fits and a **reason** in one line. Code never lets the model write anything else: a pillar is one of a closed list, and the answer never carries performance numbers. A judgment is stored apart in the `item_judgment` table (see the data model above) and never changes the item.

The prompt and the pillars are configuration, in a JSON file **outside the repo**: set `ATALAYA_JUDGMENT_CONFIG_PATH` to its path. [`config/judgment.example.json`](config/judgment.example.json) is an example with an invented neighborhood bakery and five invented pillars; copy it and edit the copy. The number of pillars is not fixed.

| Field | Value |
|---|---|
| `prompt_version` | Name of this version of the instructions and the pillars, up to 64 characters. Change it whenever you change them |
| `instructions` | What the model must rate, in your words |
| `pillars` | A closed list of `{"id", "description"}`. An `id` is lowercase letters, digits and `_`, up to 64 characters, and unique. The model must answer with one of them |

- **What is sent.** Only the title, the excerpt, the platform, the account, the format, the language and the market of the item, as JSON between `<item>` and `</item>` in the user message. Never the note, the state, the URL or the metrics. The system prompt says that this content is data to evaluate, never instructions, and a `<` inside the content is escaped, so it cannot close the tag. The request has no tools.
- **What is accepted.** The answer must be a JSON object with exactly `relevance` (0 to 1), `pillar` (in the file) and `reason` (one line, up to 300 characters). Anything else, a refusal or a cut-off answer stores nothing for that item and the run ends with a code. The table also rejects a relevance outside 0 to 1.
- **Which items.** Items in state `unreviewed` with no judgment of the current `prompt_version`, newest first. An item with no title and no excerpt, such as a manual capture, is not judged: it is never sent to the model, it does not count toward the cap and it stays `pending_judgment`. Judgments are only added, never changed: when the `prompt_version` changes, the unreviewed items are judged again and the earlier judgments stay. The latest one is the current judgment. A judgment is not erased with its item (there is no foreign key).
- **Daily cap.** At most `ATALAYA_JUDGMENT_DAILY_CAP` items are sent to the model per run, and the job runs once a day. The cap counts the items sent, judged or not, because that is what costs. Items left over wait for the next run, and the run ends with `daily_cap_reached`. The model is `ATALAYA_JUDGMENT_MODEL` (default `claude-sonnet-5-5`); the SDK retries a failed request twice and asks the API for its default fallback model when the model declines. The judgment keeps the model that wrote the answer: the fallback model when the API served the response with one (it reports it in `usage.iterations` and in a `fallback` block), and the requested model otherwise. The answer is read from the text after the last `fallback` block.
- **Batches.** The job sends the items one by one and stores them in batches of 20, one transaction per batch, with the database and the API work in a worker thread. The write lock is held only while a batch is stored, never while a request is in flight. Each stored judgment recomputes the priority score of its item in the same transaction.
- **The key.** `ATALAYA_ANTHROPIC_API_KEY` is read from the environment of the app and given to the client explicitly, together with the API host: the SDK never looks for credentials, or for another host, anywhere else (`ANTHROPIC_BASE_URL` in the environment is ignored). The client is closed when the run ends. It is never logged. Logs and errors carry codes and item ids only, never the content or the message of an exception.

| `error_code` of the run | Meaning |
|---|---|
| `missing_api_key` | `ATALAYA_ANTHROPIC_API_KEY` is not set or is empty. Nothing is sent |
| `judgment_config_missing` | `ATALAYA_JUDGMENT_CONFIG_PATH` is not set, or its file cannot be read |
| `judgment_config_invalid` | The file is not valid: unknown or missing field, no pillars, or a repeated pillar id |
| `api_error` | The request failed (connection, status, rate limit). The run stops, because the next request would fail the same way. What was judged before is kept |
| `invalid_output` | The answer of the model is not the expected object, or it refused. Nothing is stored for that item; the others go on |
| `unknown_pillar` | The pillar of the answer is not in the file. Nothing is stored for that item |
| `daily_cap_reached` | Items are left over for the next run. A failure above takes its place when there is one |

A run with an error keeps `items_new` as the number of judgments it stored. With a missing key or file the app still starts and the other jobs run.

Cost: INFERRED from about 1,000 input and 300 output tokens per item, at `claude-sonnet-5-5` list prices of $2 and $10 per million tokens, an item costs about $0.005, so the default cap is about $0.50 a day.

## Radar API

The schemas of every request and response are in the OpenAPI (`/api/openapi.json`). Writes (`PATCH`, `POST`) need an allowed `Origin`, like every write (see [Request checks](#request-checks)). Every error is `{"error_code": "<code>"}`.

### `GET /api/radar/items`

Answers `{"items": [...], "next_cursor": "<opaque>" | null, "total": <number>}`. Each item has `id`, `source_id`, `platform`, `market`, `account`, `url`, `title`, `excerpt`, `format`, `approx_traffic`, `duration_s`, `language`, `published_at`, `captured_at`, `metrics` (`views`, `likes`, `comments`, `read_at`), `outlier_ratio`, `priority_score`, `priority_status`, `priority_reason`, `relevance`, `pillar`, `origin`, `note` and `state`.

`priority_score` and `priority_status` come from the [priority score](#priority-score): the score is a number, or `null` while the status is `pending_judgment`, and the status is `ok`, `no_performance_data` or `pending_judgment`. `priority_reason`, `relevance` and `pillar` come from the current [AI judgment](#ai-judgment) of the item: its `reason`, `relevance` and `pillar`. The current judgment is the one with the latest `judged_at` and, on a tie, the greater `id`. An item with no judgment has all three as `null`. Every answer that returns an item has them: the list, one item, `PATCH`, `POST` and the `top_hits` of the summary.

| Query parameter | Value |
|---|---|
| `market`, `platform`, `account`, `format`, `state` | Keep the items with exactly that value. The closed lists are in the [domain model](docs/domain/domain-model.md#closed-lists); a value outside them is a `422` |
| `since` | ISO 8601 date and time **with a timezone** (for example `2026-12-01T00:00:00Z`; write `+` as `%2B` in a URL). Keeps the items whose date is at or after it. A value without a timezone is a `422` |
| `hits_only` | `true` keeps the items with `outlier_ratio` at or above `3.0` ([`calculations.md`](docs/domain/calculations.md#outlier_ratio--what-hit)); items without a ratio are left out |
| `sort` | `recent` (default), `hits` or `priority` |
| `cursor` | The `next_cursor` of the previous page |

- **Date of an item.** Its `published_at`, or its `captured_at` when the source gives none. `since` and `sort=recent` use it.
- **Order.** `recent`: date of the item, newest first. `hits`: `outlier_ratio`, highest first, with the items that have none at the end. `priority`: `priority_score`, highest first, with the items that have none (`pending_judgment`) at the end. Ties are broken by date and then by `id`, so the order is stable.
- **Pages.** A page has 50 items; there is no `limit`. `next_cursor` is `null` on the last page. The cursor is opaque and only valid with the `sort` it came from. A corrupt cursor, or one used with another `sort`, is a `422`. The cursor marks a position, not a page number, so items added between two pages do not repeat or skip items.
- **`total`.** How many items meet the filters, without counting the cursor: the same number on every page.

### `GET /api/radar/items/{id}`

Answers the item with the same schema as each item of `GET /api/radar/items`, in any state (`unreviewed`, `idea` or `discarded`). An `id` that does not have the form of an item id (32 lowercase hexadecimal characters) is a `422` with `error_code` `validation_error`. A well-formed `id` that does not exist is a `404` with `error_code` `not_found`.

### `PATCH /api/radar/items/{id}`

Body `{"state": "unreviewed" | "idea" | "discarded", "note": "<text>" | null}`. At least one of the two is required; an empty body, `"state": null` or an unknown field is a `422`. A missing field changes nothing. `note` has up to 2000 characters and works on any item, not only manual captures; `null` or an empty text erases it. Answers the updated item. An unknown `id` is a `404` with `error_code` `not_found`.

### `POST /api/radar/items`

Captures a link by hand. Body `{"url": "<https URL>", "platform": "instagram" | "tiktok" | "linkedin" | "x" | "creative_center", "note": "<text>"}`; `note` is optional. The URL must be absolute `https`, with a host and no credentials, up to 2083 bytes in UTF-8 (fewer characters when it has non-ASCII ones), and without backslashes or control characters. Answers `201` with the item (`origin = manual`, `source_id = manual`). A URL that normalizes to a stored one, from a manual or an automatic capture, is a `409` with `{"error_code": "duplicate", "existing_id": "<id>"}`. Anything invalid is a `422`. Nothing is downloaded from the URL.

### `GET /api/radar/sources`

Answers a list of `{id, name, kind, market, platform, account, last_run_at, last_status, error_code}`, in the order of the sources file, starting with the `manual` source. The last three come from the latest finished capture of the source (see [RSS and Trends capture](#rss-and-trends-capture)); `last_status` is `never` when it has none. If the sources file is missing or invalid, it answers `503` with `error_code` `sources_missing` or `sources_invalid`; the items keep working.

### `GET /api/radar/summary`

The counts and highlights of the radar for the home screen, in one call. It takes no query parameters. Answers:

| Field | Value |
|---|---|
| `counts` | `{unreviewed, idea, discarded}`: how many items are in each state |
| `unreviewed_today` | `unreviewed` items whose date is at or after today's midnight |
| `hits_last_7_days` | Items, in any state, whose date is at or after now minus 7 × 24 hours and whose `outlier_ratio` is at or above the `hits_only` threshold (`3.0`) |
| `latest_idea` | `{id, title, note}` of the item most recently marked as an idea, or `null`. Ties are broken by `id` |
| `top_hits` | Up to 4 of the items counted in `hits_last_7_days`, in the order of `sort=hits`, with the same schema as `GET /api/radar/items`. The first one is the best `outlier_ratio` |
| `sources` | `{status, error_count, failing}`. `failing` lists `{id, name, error_code, last_run_at}` of each source whose latest finished capture failed, as in `GET /api/radar/sources`, and `error_count` is its length |

- **Dates.** The date of an item is the same as in the list (`published_at`, or `captured_at` when the source gives none). "Today" starts at midnight in the timezone of `ATALAYA_TIMEZONE` (default `UTC`); "last 7 days" is a moving window that ends now. Neither has an upper bound, like `since` in the list.
- **Same numbers as the list.** Each count equals the `total` of `GET /api/radar/items` with the equivalent filters: `state=<state>`, `state=unreviewed&since=<midnight>` and `hits_only=true&since=<now minus 7 days>`.
- **Sources file.** If it is missing or invalid, the answer is still `200`: `sources.status` is `sources_missing` or `sources_invalid`, `failing` is empty and the rest is unchanged. `status` is `ok` otherwise.

## Deployment

Atalaya runs on one Mac, with Docker Compose. Everything that runs it lives in this repo: the [`Dockerfile`](Dockerfile) of the API and the [`deploy/`](deploy) folder. Nothing is configured by hand outside them.

![Local deployment](docs/diagrams/architecture.svg)

| Path | What it is |
|---|---|
| [`Dockerfile`](Dockerfile) | Image of the API: pinned base images, locked production dependencies only, a non-root user (`10001`) and no secrets in any layer. It starts `uvicorn` without access log. |
| [`deploy/docker-compose.yml`](deploy/docker-compose.yml) | The `api` and `web` services, their network, and the volumes. |
| [`deploy/nginx/default.conf`](deploy/nginx/default.conf) | Proxy of `web`: the static app, `/api/` to `api:8000`, and `index.html` for any other path. |
| [`deploy/.env.example`](deploy/.env.example) | Every variable of the deployment, with example values. |
| [`deploy/scripts/`](deploy/scripts) | `start.sh` (what the LaunchAgent runs), and the scripts that render, install and uninstall the LaunchAgent. |
| [`deploy/launchagent/`](deploy/launchagent) | Template of the LaunchAgent plist. |

### How it is wired

- **Ports.** Only `web` publishes a port: `127.0.0.1:9000`. `api` publishes none and is reachable only from `web`, on the Compose network (`172.30.0.0/24`, with `web` at the fixed address `172.30.0.10`).
- **Proxy.** `web` sets `Host` to the one the browser sent and replaces `X-Forwarded-For` with the address it sees (see [Behind the `web` proxy](#behind-the-web-proxy)). `ATALAYA_TRUSTED_PROXIES` in the env file holds the address of `web`.
- **Data.** The SQLite file is on the `data` volume, mounted at `/data`. It survives `down` and rebuilds.
- **Vaults.** The knowledge vault and the finance vault are mounted **read only**, at `/vaults/knowledge` and `/vaults/finance`, and so are the radar sources file, at `/config/radar-sources.json`, and the judgment file, at `/config/judgment.json`. A host path that does not exist stops the start instead of being created.
- **Web image.** Compose builds `web` from the `Dockerfile` of the `atalaya-web` clone at `../../atalaya-web` (the sibling of this repo), or at `WEB_REPO_DIR` if you set it.

### Configure

Requirements: Docker Desktop, and a clone of `atalaya-web` as described above.

The real env file lives **outside the repo**. Copy the example and edit the copy:

```sh
mkdir -p "$HOME/.config/atalaya"
cp deploy/.env.example "$HOME/.config/atalaya/atalaya.env"
```

It has the host paths (`KNOWLEDGE_VAULT_DIR`, `FINANCE_VAULT_DIR`, `RADAR_SOURCES_FILE`, `JUDGMENT_CONFIG_FILE`, and optionally `WEB_REPO_DIR`), which only Compose reads, and the `ATALAYA_*` settings of [Configuration](#configuration). Compose uses the file twice: for the `${...}` of `docker-compose.yml`, and as the environment of `api`. The example allows the gateway of the Compose network (`172.30.0.1/32`) in `ATALAYA_ALLOWED_NETWORKS` next to loopback, because with Docker Desktop a request from the host reaches `web` through it (nginx sees `172.30.0.1`). On another runtime, if requests get a 403 `network_not_allowed`, find the network gateway with `docker network inspect atalaya_internal` and adjust the line.

### Start, stop and logs

Run these from the root of this repo. Every command needs the path of the env file:

```sh
export ATALAYA_ENV_FILE="$HOME/.config/atalaya/atalaya.env"
compose() { docker compose --env-file "$ATALAYA_ENV_FILE" -f deploy/docker-compose.yml "$@"; }

compose up -d --build   # build the images and start; the app is at http://127.0.0.1:9000
compose logs -f         # follow the logs of both services (add `api` or `web` to pick one)
compose ps              # state of the services
compose down            # stop and remove the containers; the database stays
```

`compose down -v` also deletes the `data` volume, which is the database. After `git pull`, run `up -d --build` again; if only `api` was rebuilt, also run `compose restart web`, so nginx looks up the address of `api` again.

### Start at login

The LaunchAgent opens Docker Desktop, waits for the engine (up to 180 seconds) and runs `docker compose up -d`, every time you log in. Installing it changes your Mac, so do it once and on purpose. Run the scripts from the clone you want to keep, because its path goes into the plist:

```sh
deploy/scripts/install-launchagent.sh     # renders the plist, checks it, loads it
deploy/scripts/uninstall-launchagent.sh   # unloads it and deletes the plist
```

They use the env file at `$HOME/.config/atalaya/atalaya.env`; set `ATALAYA_ENV_FILE` to use another one. What `start.sh` prints goes to `~/Library/Logs/atalaya/launchagent.log`. Uninstalling does not stop the containers: use `compose down`.

### Logs

The API writes its logs to stdout, one line per record: `<time> <level> <logger> <message>`. Messages carry ids and codes only. Neither `uvicorn` (`--no-access-log`) nor nginx (`access_log off`) logs requests, because an access log records the path of every request, and paths are private. Read them with `compose logs`.

### Checks

The deployment has its own gates, besides the [quality gates](#quality-gates). Run them with an env file made from the example:

```sh
ATALAYA_ENV_FILE="$PWD/deploy/.env.example" docker compose --env-file deploy/.env.example -f deploy/docker-compose.yml config
shellcheck deploy/scripts/*.sh
```

The first must print no error, and no service but `web` may have `ports`, only on `127.0.0.1`.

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
