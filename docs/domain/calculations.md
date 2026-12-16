# Calculations

Figures computed by code, never by an AI (see "deterministic figure" in [`glossary.md`](glossary.md)). Each calculation lists its formula, inputs, defaults, rounding and an invented numeric example. Rules are cited by id from [`business-rules.md`](business-rules.md).

Calculations defined so far:

- [`outlier_ratio`](#outlier_ratio--what-hit) — radar: how many times more views an item got than its account usually gets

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
