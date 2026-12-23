# Domain model

Base entities shared by every module. Module entities are added when each module is defined. Terms are defined in [`glossary.md`](glossary.md); rules are cited by id from [`business-rules.md`](business-rules.md).

## Entities

### `Vault`

The two vaults Atalaya knows about. Comes from configuration, not from the database.

| Attribute | Type | Notes |
|---|---|---|
| `id` | `knowledge` \| `finance` | Fixed identifier |
| `root_path` | path | Where the vault is mounted inside the container |
| `writable` | bool | `true` only for `knowledge` (BR-VAULT-001) |

### `Note`

An indexed note. **Rebuildable table.**

| Attribute | Type | Notes |
|---|---|---|
| `id` | text | Stable internal id (for example, a hash of `vault_id` + `path`). The only note identifier allowed in logs (BR-SEC-006) |
| `vault_id` | → `Vault` | |
| `path` | text | Path relative to the vault root |
| `note_hash` | text | SHA-256 of the file bytes at indexing time |
| `frontmatter` | JSON | Parsed YAML |
| `title` | text | File name or first `# H1` |
| `modified_at` | datetime | File modification time |
| `indexed_at` | datetime | When the note was indexed |
| `available` | bool | `false` when the file is an iCloud placeholder (BR-VAULT-013) |

The text of each note also goes into a full-text search table (SQLite FTS5), which is rebuildable too.

### `WriteLog`

Every write, proposed or applied. **Durable table.**

| Attribute | Type | Notes |
|---|---|---|
| `id` | text | Write id |
| `operation` | `create_note` \| `append_to_note` \| `set_frontmatter_fields` \| `complex_edit` | From the catalog (BR-VAULT-002) |
| `vault_id` | → `Vault` | Always `knowledge` |
| `target_path` | text | Path of the target note |
| `payload` | JSON | What will be written: text, fields or new content |
| `origin` | text | Who asked for it: dashboard, radar, chat, … |
| `proposed_by_ai` | bool | When `true`, user confirmation is required (BR-VAULT-009) |
| `hash_before` | text or null | Hash read when the change was proposed. Null for `create_note` |
| `hash_after` | text or null | Hash after writing |
| `status` | `proposed` \| `confirmed` \| `applied` \| `conflict` \| `discarded` \| `failed` \| `superseded` | See the state diagram |
| `created_at`, `confirmed_at`, `applied_at` | datetime | |
| `finalized_at` | datetime or null | When the write reached a final state (`applied`, `discarded`, `failed`, `superseded`). Used for retention (BR-VAULT-018) |
| `superseded_by` | → `WriteLog` or null | The new write created when a conflicted one is proposed again |
| `error_code` | text or null | A code, never a message with paths or content (BR-SEC-006) |

## Radar entities

Shared by the content radar and, later, the Tech Radar. Capture is done by code: it stores external data as is, without AI (BR-RAD-001). Rules: `BR-RAD` in [`business-rules.md`](business-rules.md#br-rad--radar). The `CapturedItem` and `Source` fields match the radar API contract one to one (`GET /api/radar/items`, `GET /api/radar/sources`), except `priority_reason`, `relevance` and `pillar`: they are not columns of `CapturedItem`: the API reads them from the current `ItemJudgment` of the item.

### Closed lists

Each list is closed: a value outside it is rejected. Extending a list is a code and docs change, not a configuration change. A new source with an existing `kind`, `market` and `platform` is configuration only.

| List | Values |
|---|---|
| `kind` (of `Source`) | `rss` \| `youtube` \| `trends` \| `manual` |
| `platform` | `youtube` \| `web` \| `google_trends` \| `instagram` \| `tiktok` \| `linkedin` \| `x` \| `creative_center` |
| `platform` for manual captures | `instagram` \| `tiktok` \| `linkedin` \| `x` \| `creative_center` (BR-RAD-007) |
| `market` | `us` \| `cn` \| `mx` |
| `format` | `long_video` \| `short` \| `article` \| `podcast` \| `post` \| `carousel` \| `trend` |

### `Source`

A place the radar reads from. **Comes from Atalaya's configuration outside the repo, not from the database** (like `Vault`). Adding or removing a source needs no code. The real list of sources never lives in this repo.

`GET /api/radar/sources` exposes `id`, `name`, `kind`, `market`, `platform` and `account`, plus the three derived fields below. The other attributes are internal.

| Attribute | Type | Notes |
|---|---|---|
| `id` | text | Stable identifier, for example `src_example_studio`. `CapturedItem` and `JobRun` point to it. Exposed by the API |
| `name` | text | Display name. Exposed by the API |
| `kind` | `rss` \| `youtube` \| `trends` \| `manual` | Which collector reads it. Exposed by the API |
| `market` | `us` \| `cn` \| `mx` or null | Null for the `manual` source: its items carry no market (BR-RAD-007). Exposed by the API |
| `platform` | `web` (for `rss`) \| `youtube` \| `google_trends` or null | Null for the `manual` source: the owner picks the platform of each item. Exposed by the API |
| `account` | text or null | The account the source follows (for example, a channel handle). Null for trends and for `manual`. Exposed by the API, so the dashboard can offer a filter by account |
| `url` | text or null | Feed or channel URL. Null for `manual`. Internal |
| `schedule` | period | How often its capture job runs, for example `daily`. Null for `manual`. Internal |
| `retention_days` | integer or null | How long its original data may be kept. `30` for `youtube`; null (no limit) for `rss`, `trends` and `manual`, unless a source's terms ask for a limit. Internal |

There is always one fixed source with `id = manual` and `kind = manual`: every manual capture belongs to it.

The sources endpoint also exposes three **derived** fields, read from the latest finished capture `JobRun` of the source (a `running` one is skipped); they are not configuration:

| Field | Derived from |
|---|---|
| `last_run_at` | `finished_at` of that run, or null if none finished yet |
| `last_status` | `ok` \| `error` from that run, or `never` if none finished yet |
| `error_code` | `error_code` of that run, or null |

### `CapturedItem`

One post, video, article or trend stored by the radar. **Durable table**: its data does not come from the vaults.

| Attribute | Type | Notes |
|---|---|---|
| `id` | text | Item id |
| `source_id` | → `Source` | `manual` for manual captures |
| `platform` | from the `platform` list | |
| `market` | from the `market` list, or null | Copied from the source; null for manual captures |
| `account` | text or null | Copied from the source or read from the entry |
| `url` | text | The URL as received |
| `url_normalized` | text, **unique** | Canonical form of `url` (BR-RAD-002). Not exposed by the API |
| `title` | text or null | |
| `excerpt` | text or null | Short description or excerpt from the source; never the full content |
| `format` | from the `format` list, or null | |
| `approx_traffic` | text or null | Approximate search traffic of a trend, as the source writes it, for example `500+`. Only `trend` items have it, and only when the feed gives it. Text, not a number: the source gives a range |
| `duration_s` | integer or null | Seconds, for audio and video |
| `language` | text or null | Language code, for example `en` |
| `published_at` | datetime or null | Publication date at the source |
| `captured_at` | datetime | When the radar stored it |
| `metrics` | object | `{views, likes, comments, read_at}`; each value integer or null; `read_at` is when they were read. Public metrics only |
| `outlier_ratio` | number or null | "What hit" ([`calculations.md`](calculations.md#outlier_ratio--what-hit)); null when there is no data |
| `priority_score` | number or null | Priority score ([`calculations.md`](calculations.md#priority_score--what-to-focus-on)), as the dashboard shows it. Null while the item is `pending_judgment`. Exposed by the API |
| `priority_status` | `ok` \| `no_performance_data` \| `pending_judgment` | `no_performance_data`: the item has no metrics, so its score uses the lowest performance. `pending_judgment`: no relevance judgment yet, so no score. Starts as `pending_judgment`. Exposed by the API |
| `priority_reason` | text or null | The reason of the AI judgment, in one line. From `ItemJudgment`; it is not a column of this table. The API gives the value of the current judgment (the latest `judged_at`, then the greatest `id`), or null when the item has none |
| `relevance` | number or null | Relevance of the item from 0 to 1, from the AI judgment. From `ItemJudgment`; it is not a column of this table. The API gives the value of the current judgment (the latest `judged_at`, then the greatest `id`), or null when the item has none |
| `pillar` | text or null | The content pillar the judgment gives the item: one `id` of the closed list in the judgment configuration. From `ItemJudgment`; it is not a column of this table. The API gives the value of the current judgment (the latest `judged_at`, then the greatest `id`), or null when the item has none |
| `performance_score`, `priority_computed_at` | number or null, datetime or null | Intermediate result and date of the last computation of the score. Not exposed by the API |
| `origin` | `auto` \| `manual` | |
| `note` | text or null | The owner's note, on any item: a manual capture can carry one from the start, and the owner can add, edit or erase it on any item with `PATCH` (up to 2000 characters). Never erased by retention |
| `state` | `unreviewed` \| `idea` \| `discarded` | The owner's decision (BR-RAD-006). Starts as `unreviewed` |
| `state_changed_at` | datetime or null | Last change of `state`. Not exposed by the API |
| `expires_at` | datetime or null | `metrics.read_at` (or `captured_at` when there are no metrics) + the source's `retention_days`. Renewed by every re-capture or refresh; null when the source has no limit or after its source fields are erased (BR-RAD-003). Not exposed by the API |

Never stored: user comments, follower data, or the videos and images themselves. Only the link.

**Metrics in the table.** The `metrics` object is stored as four columns: `views`, `likes` and `comments` hold the counts and `metrics_read_at` holds `read_at`. All four are null for sources that give no public metrics, such as RSS feeds and Trends: their items have no `outlier_ratio` either.

**Trend items.** A trend is one search term from a Trends feed (`format = trend`, `platform = google_trends`). The title is the term, `approx_traffic` is its traffic, `account` is null and `published_at` is the date of the entry. Every entry of a Trends feed carries the same link (the feed itself), so the collector builds the `url` from the term and the country: `https://trends.google.com/trends/explore?q=<term>&geo=<country>`, where the country is the `market` of the source in upper case. The same term on another day has the same URL, so it updates the existing item (BR-RAD-002) instead of creating a new one. The pictures and news items of the feed are not stored.

Fields owned by the source (`title`, `excerpt`, `format`, `approx_traffic`, `duration_s`, `language`, `published_at`, `metrics`, `outlier_ratio`) are the ones retention refreshes or erases. Fields owned by the radar or the owner (`id`, `source_id`, `platform`, `market`, `account`, `url`, `url_normalized`, `captured_at`, `origin`, `note`, `state`, `state_changed_at`) are kept (BR-RAD-003).

**AI judgment.** AI judgment is stored apart, in `ItemJudgment`, keyed by item id, and never modifies `CapturedItem` (BR-RAD-009).

### `ItemJudgment`

One AI judgment of an item (BR-RAD-009). **Durable table.** Rows are only added, never changed.

| Attribute | Type | Notes |
|---|---|---|
| `id` | text | Judgment id |
| `item_id` | text | The id of a `CapturedItem`. No foreign key: a judgment outlives its item, which retention may erase. Indexed with `judged_at` and `id` |
| `relevance` | number | From 0 to 1; the table rejects any other value |
| `pillar` | text | An `id` of the closed list in the judgment configuration. The list lives outside the repo and its size is not fixed |
| `reason` | text | One line, up to 300 characters |
| `model` | text | The model that wrote the answer: the fallback model when the API served the response with one, the requested model otherwise |
| `prompt_version` | text | The `prompt_version` of the configuration in force. When it changes, the unreviewed items are judged again and the earlier judgments stay |
| `judged_at` | datetime | UTC. The judgment with the latest `judged_at` (then the greatest `id`) is the current one |

### `JobRun`

One execution of a scheduled job. **Durable table.**

| Attribute | Type | Notes |
|---|---|---|
| `id` | text | Run id |
| `job` | `capture` \| `retention` \| `priority` \| `judgment` | Which job ran |
| `source_id` | → `Source` or null | The source captured; null for the jobs that cover every source (`retention`, `priority`, `judgment`) |
| `started_at` | datetime | |
| `finished_at` | datetime or null | Null while it runs |
| `status` | `running` \| `ok` \| `error` | `running` until `finished_at` is set |
| `items_new` | integer | Items stored for the first time in this run. Re-captured URLs do not count |
| `error_code` | text or null | A code such as `fetch_timeout`, never a message with content (BR-SEC-006) |

### Radar summary

Not an entity: a read-only view over `CapturedItem` and the latest `JobRun` of each source, served by `GET /api/radar/summary` for the home screen. It stores nothing, so it is never out of date.

| Part | Rule |
|---|---|
| Counts by state | Items in each `state`. The three add up to the total of items |
| Unreviewed today | `unreviewed` items whose date is at or after the midnight of now in the configured timezone (`ATALAYA_TIMEZONE`, an IANA name, `UTC` by default), taken as an instant |
| Hits in the last 7 days | Items in any `state` whose date is at or after now minus 7 × 24 hours and whose `outlier_ratio` is at or above the "hits only" threshold (`calculations.md`). A moving window, not calendar days |
| Top hits | The first 4 items of the previous set in `sort=hits` order: `outlier_ratio` highest first, ties by date and then by `id` |
| Latest idea | The `idea` item with the most recent `state_changed_at`, then the highest `id`. An idea with no `state_changed_at` goes last |
| Failing sources | Sources whose latest finished capture run has `status = error`, with that run's `error_code` and `finished_at`. A source that never ran, or whose latest run is `ok`, is not listed |

The date of an item is the same as in the list: `COALESCE(published_at, captured_at)`. Every count uses the filters of `GET /api/radar/items`, so it equals the `total` of that list with the equivalent query. If the sources file is missing or invalid, the summary still answers: its sources part says `sources_missing` or `sources_invalid` and lists no failing source.

## Rebuildable vs durable

| Table | Kind | If it is dropped… |
|---|---|---|
| `Note` and full-text search | Rebuildable | Regenerated by reading the vaults |
| Module caches (for example, computed metrics) | Rebuildable | Recomputed |
| `WriteLog` | **Durable** | The write history is lost: it is backed up |
| `CapturedItem` | **Durable** | Owner notes and states are lost; captured data could be fetched again only while the sources still have it: it is backed up |
| `JobRun` | **Durable** | The capture history and source status are lost: it is backed up |
| Chat conversations (chat module) | **Durable** | Backed up |
| Phase 2 finance data | **Durable, source of truth** | Continuous replication |

## Diagrams

### Entities

```mermaid
erDiagram
    Vault ||--o{ Note : contains
    Vault ||--o{ WriteLog : "target of"
    Note  |o--o{ WriteLog : "written by (by path)"
```

### Radar entities

```mermaid
erDiagram
    Source ||--o{ CapturedItem : "captured from"
    Source |o--o{ JobRun : "captured by"
    Source {
        text id
        text kind
        text market
        text platform
        int retention_days
    }
    CapturedItem {
        text id
        text source_id
        text url_normalized "unique"
        number outlier_ratio
        text origin
        text state
        datetime expires_at
    }
    JobRun {
        text id
        text job
        text source_id
        text status
        int items_new
        text error_code
    }
```

`Source` is configuration, not a table: `source_id` is a reference to it, not a database foreign key. A `retention` run has no source.

### Owner states of a captured item

```mermaid
stateDiagram-v2
    [*] --> unreviewed: captured (auto or manual)
    unreviewed --> idea: save as idea
    unreviewed --> discarded: discard
    idea --> discarded: discard
    discarded --> idea: save as idea
    idea --> unreviewed: undo
    discarded --> unreviewed: undo
```

There is no final state: every change is reversible (BR-RAD-006).

The radar API that exposes these entities (`GET /api/radar/items`, `PATCH` and `POST /api/radar/items`, `GET /api/radar/sources`) is described in the [README](../../README.md#radar-api).

### Write states

```mermaid
stateDiagram-v2
    [*] --> proposed: proposed (AI or module)
    [*] --> confirmed: direct user action
    proposed --> confirmed: user confirms
    proposed --> discarded: user discards
    confirmed --> applied: hash matches and atomic write succeeds
    confirmed --> conflict: hash does not match
    confirmed --> failed: error (invalid path, missing section, …)
    conflict --> discarded: user discards
    conflict --> superseded: user proposes again (creates a new write)
    applied --> [*]
    discarded --> [*]
    failed --> [*]
    superseded --> [*]
```

Notes on the states:

- A direct user action (for example, the "save to Inbox" button) enters as `confirmed` (BR-VAULT-009). Anything an AI proposes enters as `proposed`.
- `failed` is different from `conflict`: a conflict means someone changed the note; a failure means the operation was invalid (for example, the section does not exist).
- Proposing a conflicted change again creates a **new** write (a new row, starting at `proposed` on the current hash, because the user must review it against the current version of the note, even though they asked for it). The old row moves to `superseded` and points to the new one through `superseded_by`. It is never retried.
- Final states: `applied`, `discarded`, `failed`, `superseded`. Reaching one sets `finalized_at`.
