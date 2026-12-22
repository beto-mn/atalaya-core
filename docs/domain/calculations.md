# Calculations

Figures computed by code, never by an AI (see "deterministic figure" in [`glossary.md`](glossary.md)). Each calculation lists its formula, inputs, defaults, rounding and an invented numeric example. Rules are cited by id from [`business-rules.md`](business-rules.md).

Calculations defined so far:

- [`outlier_ratio`](#outlier_ratio--what-hit) — radar: how many times more views an item got than its account usually gets
- [`hit_signal`](#hit_signal--what-hit-on-a-0-to-1-scale) — radar: `outlier_ratio` on a logarithmic 0 to 1 scale
- [`interaction_signal`](#interaction_signal--interaction) — radar: likes and comments per view, against the account's median
- [`consistency_signal`](#consistency_signal--the-accounts-consistency) — radar: the share of the account's recent items that were hits
- [`freshness`](#freshness) — radar: how recent an item is, with a half-life
- [`performance_score`](#performance_score--the-statistical-part) — radar: the weighted mean of the three signals
- [`priority_score`](#priority_score--what-to-focus-on) — radar: relevance, performance and freshness in one number to order items

Module calculations (finance metrics) are added when each module is defined.

## `outlier_ratio` — "what hit"

How many times more views a `CapturedItem` got than the typical item of the same account. It answers "what hit" without an AI (BR-RAD-001).

### Formula

```
outlier_ratio = views / median(baseline)
```

- `views`: `metrics.views` of the item.
- `baseline`: the `metrics.views` of the **N most recently published items of the same account** (same `platform` and `account`), published before this item, excluding the item itself. Items with `metrics.views = null` (for example, erased by retention, BR-RAD-003) are skipped and do not count toward N.
- Median: the middle value of the sorted baseline; with an even count, the mean of the two middle values.

### Defaults

| Parameter | Default | Notes |
|---|---|---|
| N (baseline size) | 20 | Items with views, most recent first |
| Minimum baseline | 5 | With fewer than 5 items with views, `outlier_ratio = null` |
| Rounding | 1 decimal, half up | `4.45` → `4.5`; `2.95` → `3.0` |
| "Hits only" threshold | `outlier_ratio >= 3.0` | Used by `hits_only=true` |

### When it is `null`

- The item has no `metrics.views` (sources without views, such as RSS and Trends, or manual captures, BR-RAD-007).
- The baseline has fewer than 5 items with views.
- The median of the baseline is `0` (division by zero is never attempted).

`null` means "no data", not "did not hit": `hits_only=true` excludes it, and `sort=hits` places it after every item with a value.

### When it is computed

On capture, and again every time the item's metrics change, with the baseline as it is at that moment: on every capture run while the item is still listed in its source's feed (BR-RAD-002), and on each retention refresh after that (BR-RAD-003). The dashboard shows `metrics.read_at`, so the owner sees how fresh the ratio is. The threshold is compared with the **stored, rounded** value, so the filter matches what the dashboard shows.

### Example (invented)

The account `example-studio` on `youtube` has these 8 earlier items with views:

| Item | Views |
|---|---|
| 1 | 1,200 |
| 2 | 900 |
| 3 | 1,500 |
| 4 | 1,100 |
| 5 | 800 |
| 6 | 1,300 |
| 7 | 1,000 |
| 8 | 950 |

- Sorted: 800, 900, 950, 1,000, 1,100, 1,200, 1,300, 1,500.
- Median (even count): (1,000 + 1,100) / 2 = **1,050**.
- A new item with 4,620 views: 4,620 / 1,050 = 4.4 → `outlier_ratio = 4.4`. It is a hit (≥ 3.0).
- A new item with 3,140 views: 3,140 / 1,050 = 2.990… → rounds to `3.0`. It is a hit, because the rounded value is compared.
- A new item with 2,000 views: 2,000 / 1,050 = 1.904… → `1.9`. Not a hit.

**Edge case:** a new account with only 4 earlier items with views → `outlier_ratio = null`, even if the item has 1,000,000 views.

## `hit_signal` — "what hit" on a 0 to 1 scale

`outlier_ratio` rescaled so that a 10× hit counts as the maximum and a 50× hit does not drown everything else.

### Formula

```
hit_signal = clamp(log10(outlier_ratio) / log10(cap), 0, 1)
```

- `outlier_ratio`: the **stored, rounded** value (see [`outlier_ratio`](#outlier_ratio--what-hit)).
- With the default cap of 10, `log10(cap) = 1` and the formula is `clamp(log10(outlier_ratio), 0, 1)`.
- A ratio of 0 gives 0 (there is no logarithm of 0). A ratio at or below 1 (typical or worse) gives 0.

### Defaults

| Parameter | Default | Config variable |
|---|---|---|
| Cap | 10 | `ATALAYA_PRIORITY_HIT_CAP` |

### Rounding

None. The signal keeps its full precision; only `performance_score` and `priority_score` are rounded.

### When it is `null`

- `outlier_ratio` is `null`. That already covers every case in which `outlier_ratio` has no data (no views, baseline too small, median of 0).

### When it is computed

With `performance_score` (see below).

### Example (invented)

| `outlier_ratio` | `hit_signal` |
|---|---|
| 4.4 | log10(4.4) = 0.6435 |
| 1.9 | log10(1.9) = 0.2788 |
| 0.5 | 0 (below the account's typical item) |
| 50 | 1 (capped) |
| `null` | `null` |

## `interaction_signal` — interaction

How much more likes and comments per view an item got than the typical item of its account.

### Formula

```
rate   = (likes + comments) / views
ratio  = rate / median(baseline rates)
interaction_signal = clamp(log10(ratio) / log10(cap), 0, 1)
```

- `rate` comes from the item's `metrics`. If only one of `likes` and `comments` is `null`, it counts as 0; if both are `null`, or `views` is `null` or 0, the item has no rate.
- `baseline`: the rates of the **N most recently published items of the same account** (same `platform` and `account`), published before this item, excluding the item itself. Items without a rate are skipped and do not count toward N.
- Median: the middle value of the sorted baseline; with an even count, the mean of the two middle values.
- A ratio of 0 (no interaction at all) gives 0.

### Defaults

| Parameter | Default | Config variable |
|---|---|---|
| Cap | 3 | `ATALAYA_PRIORITY_INTERACTION_CAP` |
| N (baseline size) | 20 | `ATALAYA_PRIORITY_BASELINE_SIZE` |
| Minimum baseline | 5 | `ATALAYA_PRIORITY_MIN_BASELINE` |

### Rounding

None (see `hit_signal`).

### When it is `null`

- The item has no rate (see above).
- The item has no `published_at` or no `account`: without them its baseline cannot be told.
- The baseline has fewer than 5 items with a rate.
- The median of the baseline is `0`.

### When it is computed

With `performance_score` (see below).

### Example (invented)

The account `example-studio` has 8 earlier items with views, likes and comments:

| Item | Views | Likes + comments | Rate |
|---|---|---|---|
| 1 | 1,200 | 60 | 0.05 |
| 2 | 900 | 36 | 0.04 |
| 3 | 1,500 | 75 | 0.05 |
| 4 | 1,100 | 55 | 0.05 |
| 5 | 800 | 32 | 0.04 |
| 6 | 1,300 | 65 | 0.05 |
| 7 | 1,000 | 50 | 0.05 |
| 8 | 950 | 38 | 0.04 |

- Sorted: 0.04, 0.04, 0.04, 0.05, 0.05, 0.05, 0.05, 0.05. Median (even count): (0.05 + 0.05) / 2 = **0.05**.
- A new item with 4,620 views, 300 likes and 60 comments: rate = 360 / 4,620 = 0.0779. Ratio = 0.0779 / 0.05 = 1.558. Signal = log10(1.558) / log10(3) = 0.1927 / 0.4771 = **0.4039**.
- A new item with a rate of 0.15 (ratio 3): signal = 1 (the cap). With a rate of 0.2 (ratio 4): also 1.
- A new item with 0 likes and 0 comments: ratio 0, signal 0.

## `consistency_signal` — the account's consistency

How often the account lands hits. It rewards a reliable account over a lucky one-off.

### Formula

```
consistency_signal = (items with outlier_ratio >= threshold) / (items in the baseline)
```

- `baseline`: the non-null `outlier_ratio` of the **N most recently published items of the same account**, published before this item, excluding the item itself. Items with a `null` `outlier_ratio` are skipped and do not count toward N.
- The stored, rounded `outlier_ratio` is compared with the threshold, as the "hits only" filter does.

### Defaults

| Parameter | Default | Config variable |
|---|---|---|
| Threshold | 3.0 | `ATALAYA_PRIORITY_HIT_THRESHOLD` |
| N (baseline size) | 20 | `ATALAYA_PRIORITY_BASELINE_SIZE` |
| Minimum baseline | 5 | `ATALAYA_PRIORITY_MIN_BASELINE` |

### Rounding

None. The result is a share between 0 and 1.

### When it is `null`

- The item has no `published_at` or no `account`: without them its baseline cannot be told.
- The baseline has fewer than 5 items with an `outlier_ratio`.

An account whose recent items never hit has a consistency of `0`, not `null`.

### When it is computed

With `performance_score` (see below).

### Example (invented)

The account `example-studio` has 8 earlier items with these `outlier_ratio`: 1.2, 0.9, 3.4, 1.1, 0.8, 3.1, 1.0, 2.9.

- Items with `outlier_ratio >= 3.0`: 3.4 and 3.1 → 2 of 8.
- `consistency_signal` = 2 / 8 = **0.25**.
- With only 4 earlier items with an `outlier_ratio` → `null`.

## `freshness`

Newer items are worth more: a trend loses value as it ages. Freshness halves every `half_life_days`.

### Formula

```
freshness = 0.5 ^ (age_days / half_life_days)
```

- `age_days`: the time between `now` and `published_at`, in days (fractions count). When the item has no `published_at`, it is counted from `captured_at`.
- An age below 0 (a date in the future) counts as 0, so the freshness is 1.
- All datetimes are UTC.

### Defaults

| Parameter | Default | Config variable |
|---|---|---|
| Half-life | 7 days | `ATALAYA_PRIORITY_HALF_LIFE_DAYS` |

### Rounding

None.

### When it is `null`

Never. Every item has a `captured_at`.

### When it is computed

With `priority_score` (see below). It is the only input that changes with time alone, which is why `priority_score` is recomputed every day.

### Example (invented)

| Age | `freshness` |
|---|---|
| 0 days (or a future date) | 1 |
| 7 days | 0.5 |
| 14 days | 0.25 |
| 3.5 days | 0.7071 |

## `performance_score` — the statistical part

The three signals above in one number between 0 and 1. It is the "statistical part" of the priority score.

### Formula

```
performance_score = (w_hit × hit + w_interaction × interaction + w_consistency × consistency)
                    / (the weights of the signals that are present)
```

- `hit` is required. If `hit_signal` is `null`, `performance_score` is `null`.
- A missing `interaction_signal` or `consistency_signal` drops out, and the weights of the signals that are present are scaled to add up to 1 again.

### Defaults

| Parameter | Default | Config variable |
|---|---|---|
| Weights | hit 0.6, interaction 0.25, consistency 0.15 | `ATALAYA_PRIORITY_WEIGHTS` |

The weights are a JSON object and must add up to 1. If they do not, the app does not start.

### Rounding

2 decimals, half up: `0.525` → `0.53`. The rounded value is stored and is the one `priority_score` uses.

### When it is `null`

- `hit_signal` is `null`: the item has no `outlier_ratio` (no views, small baseline, or a manual capture).
- The item has no `views`, even if it kept an `outlier_ratio`.

An item with a `hit_signal` but without a date or an account has no baseline: its `interaction_signal` and `consistency_signal` are `null`, so `performance_score` is its `hit_signal`, rounded.

`null` means "no performance data", not "performed badly".

### When it is computed

Together with `priority_score` (see below).

### Example (invented)

With the signals of the examples above: hit 0.6435, interaction 0.4039, consistency 0.25.

- `0.6 × 0.6435 + 0.25 × 0.4039 + 0.15 × 0.25` = 0.3861 + 0.1010 + 0.0375 ≈ 0.5245 (0.52454 before rounding each term) → `performance_score = 0.52`.
- Without an interaction signal (for example, the source gives no likes): `(0.6 × 0.6435 + 0.15 × 0.25) / (0.6 + 0.15)` = 0.4236 / 0.75 = 0.5648 → `0.56`.
- Without a hit signal: `null`.

## `priority_score` — what to focus on

One number to order the items by what is most worth doing now: how well the item fits what the owner makes, how well it performed, and how recent it is.

### Formula

```
priority_score = 100 × relevance × (0.5 + 0.5 × performance_score) × freshness
```

- `relevance`: a number from 0 to 1 that comes from a judgment stored apart from the item. Code never produces it. A value outside 0 to 1 is rejected.
- `performance_score`: the stored, rounded value, so the result can be reproduced by hand from what the dashboard shows. `freshness` is not rounded.
- Performance moves the score between half (performance 0) and the full value (performance 1): relevance is what decides whether an item is worth looking at, and performance adjusts it.
- Without performance data, the score is half of what relevance and freshness alone would give, the same as the lowest possible performance.

The result comes with a status:

| Status | When | `priority_score` |
|---|---|---|
| `ok` | There is relevance and `performance_score` | The value |
| `no_performance_data` | There is relevance but `performance_score` is `null` | Computed as 100 × relevance × 0.5 × freshness |
| `pending_judgment` | There is no relevance yet | `null` |

### Defaults

| Parameter | Default | Config variable |
|---|---|---|
| Factor when there is no performance data | 0.5 | — (fixed: it replaces `0.5 + 0.5 × performance`) |
| Weights, caps, threshold, half-life, baseline | See each signal | See each signal |

### Rounding

1 decimal, half up: `30.45` → `30.5`.

### When it is `null`

- There is no relevance judgment yet (`pending_judgment`). An item in this state is not recommended.

### When it is computed

Freshness changes with time alone, so a stored score ages: a job runs once a day and recomputes every item, whatever changed.

The calculation for one item is `recompute_priority`. It reads the item and its baseline, sets `performance_score`, `priority_score`, `priority_status` and `priority_computed_at` on the item, and leaves the commit to its caller. A capture, a retention refresh or a judgment can therefore call it inside its own transaction: nothing is stored until the caller commits, and the caller decides what a failed recompute rolls back (the capture rolls back only the score, see BR-RAD-004).

Three things call it today:

- **The RSS and Trends capture**, for every item it inserts or refreshes, in the same transaction that stores the item and with the run's capture time as `now`. A new item is scored as soon as it is stored. If the recompute of one item fails, that item is stored anyway with no new score and the run ends `error` with `priority_failed` (see BR-RAD-004).
- **The judgment job**, for every item it judges, in the same transaction that stores the judgment and with the relevance that was just validated (BR-RAD-009).
- **The daily job**, for every item, because freshness changes with time alone.

A change in metrics that does not come through that capture shows in the score at the next daily run, not at once. Items that were never computed have `priority_status = pending_judgment` and no scores.

The values are stored as the dashboard shows them: `performance_score` with 2 decimals and `priority_score` with 1.

### Example (invented)

The account `example-studio` on `youtube` has the 8 earlier items of the examples above. A new item was published 7 days ago, has 4,620 views, 300 likes and 60 comments, and the judgment gave it a relevance of 0.8.

| Step | Value |
|---|---|
| `outlier_ratio` | 4,620 / 1,050 = 4.4 |
| `hit_signal` | log10(4.4) = 0.6435 |
| `interaction_signal` | 0.4039 |
| `consistency_signal` | 0.25 |
| `performance_score` | 0.52 |
| `freshness` | 0.5 ^ (7 / 7) = 0.5 |
| `priority_score` | 100 × 0.8 × (0.5 + 0.5 × 0.52) × 0.5 = 100 × 0.8 × 0.76 × 0.5 = **30.4**, status `ok` |

Variations:

- The same item with no metrics: `performance_score = null`, so the factor is 0.5: 100 × 0.8 × 0.5 × 0.5 = **20.0**, status `no_performance_data`.
- The same item before the judgment: `priority_score = null`, status `pending_judgment`.
- A week later, with nothing else changed: freshness 0.25, so `priority_score` = 100 × 0.8 × 0.76 × 0.25 = **15.2**.

### What the score is

A heuristic to order items, not a probability: `30.4` does not mean a 30% chance of anything. The weights, caps and half-life are starting values. They will be calibrated later with the owner's own metrics.
