"""Priority score of a captured item (docs/domain/calculations.md).

Pure functions: no database and no clock. The caller reads the item and its account baseline
and passes `now`. Ratios are log-scaled and capped, so one runaway item cannot dominate.
"""

import math
from collections.abc import Sequence
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from statistics import median

from atalaya_core.config import PriorityWeights

SECONDS_PER_DAY = 86_400
PERFORMANCE_PLACES = 2
PRIORITY_PLACES = 1
# What replaces the whole `(0.5 + 0.5 * performance)` factor when an item has no performance data.
# It equals the factor of the lowest possible performance (0).
NO_PERFORMANCE_FACTOR = 0.5


class PriorityStatus(StrEnum):
    OK = "ok"
    NO_PERFORMANCE_DATA = "no_performance_data"
    PENDING_JUDGMENT = "pending_judgment"


class InvalidRelevanceError(ValueError):
    """The relevance is outside [0, 1]."""


def _clamp_unit(value: float) -> float:
    return min(max(value, 0.0), 1.0)


def _round_half_up(value: float, places: int) -> float:
    # The value comes from float arithmetic, so a result that is exactly half (0.925) can
    # arrive as 0.92499999999999993. Fixing it to 10 decimals, far below any rounding place
    # and far above the noise (about 1e-16), restores the exact decimal before it is rounded.
    exact = Decimal(format(value, ".10f"))
    return float(exact.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def _log_signal(ratio: float, cap: float) -> float:
    """`log10(ratio) / log10(cap)` clamped to [0, 1]. A ratio of 0 or less is 0: no log of 0.

    `cap` must be greater than 1; `Settings` guarantees it.
    """
    if ratio <= 0:
        return 0.0
    return _clamp_unit(math.log10(ratio) / math.log10(cap))


def hit_signal(outlier_ratio: float | None, cap: float) -> float | None:
    """What hit: the log of `outlier_ratio` scaled so that `cap` gives 1.

    With the default cap of 10, this is `clamp(log10(outlier_ratio), 0, 1)`.
    """
    if outlier_ratio is None:
        return None
    return _log_signal(outlier_ratio, cap)


def engagement_rate(views: int | None, likes: int | None, comments: int | None) -> float | None:
    """`(likes + comments) / views`. A missing likes or comments counts as 0 when the other is
    present; with both missing, or without views, there is no rate.
    """
    if not views or (likes is None and comments is None):
        return None
    return ((likes or 0) + (comments or 0)) / views


def interaction_signal(
    item_rate: float | None, baseline_rates: Sequence[float], cap: float, min_baseline: int
) -> float | None:
    """The item's engagement rate against the median rate of the account's baseline."""
    if item_rate is None or len(baseline_rates) < min_baseline:
        return None
    baseline_median = median(baseline_rates)
    if baseline_median == 0:
        return None
    return _log_signal(item_rate / baseline_median, cap)


def consistency_signal(
    baseline_outlier_ratios: Sequence[float], threshold: float, min_baseline: int
) -> float | None:
    """The share of the account's earlier items whose `outlier_ratio` reached `threshold`.

    The caller passes the non-null ratios of the account's latest items, without the item itself.
    """
    if len(baseline_outlier_ratios) < min_baseline:
        return None
    hits = sum(1 for ratio in baseline_outlier_ratios if ratio >= threshold)
    return hits / len(baseline_outlier_ratios)


def freshness(
    published_at: datetime | None, captured_at: datetime, now: datetime, half_life_days: float
) -> float:
    """`0.5 ** (age_days / half_life_days)`. The age counts from `published_at`, or from
    `captured_at` when the item has no publication date. A future date counts as age 0.

    All datetimes must be timezone-aware (UTC).
    """
    reference = captured_at if published_at is None else published_at
    age_days = max((now - reference).total_seconds() / SECONDS_PER_DAY, 0.0)
    return math.pow(0.5, age_days / half_life_days)


def performance_score(
    hit: float | None,
    interaction: float | None,
    consistency: float | None,
    weights: PriorityWeights,
) -> float | None:
    """Weighted mean of the signals that are present, rounded to 2 decimals half up.

    Without `hit` there is no score. A missing `interaction` or `consistency` drops out and the
    weights of the others are scaled to add up to 1 again.
    """
    if hit is None:
        return None
    signals = [(hit, weights.hit)]
    if interaction is not None:
        signals.append((interaction, weights.interaction))
    if consistency is not None:
        signals.append((consistency, weights.consistency))
    total_weight = sum(weight for _, weight in signals)
    weighted = sum(signal * weight for signal, weight in signals)
    return _round_half_up(weighted / total_weight, PERFORMANCE_PLACES)


def priority_score(
    relevance: float | None, performance: float | None, freshness_factor: float
) -> tuple[float | None, PriorityStatus]:
    """`100 * relevance * (0.5 + 0.5 * performance) * freshness`, rounded to 1 decimal half up.

    `performance` is the already rounded `performance_score`, so the result can be reproduced by
    hand from the stored values. Without relevance the score is `None`. Without performance
    the factor `(0.5 + 0.5 * performance)` is replaced by `NO_PERFORMANCE_FACTOR`, and the status
    says so.
    """
    if relevance is None:
        return None, PriorityStatus.PENDING_JUDGMENT
    if not 0 <= relevance <= 1:
        raise InvalidRelevanceError("relevance must be between 0 and 1")
    if performance is None:
        performance_factor, status = NO_PERFORMANCE_FACTOR, PriorityStatus.NO_PERFORMANCE_DATA
    else:
        performance_factor, status = 0.5 + 0.5 * performance, PriorityStatus.OK
    score = 100 * relevance * performance_factor * freshness_factor
    return _round_half_up(score, PRIORITY_PLACES), status
