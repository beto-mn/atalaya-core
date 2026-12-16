import math
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from atalaya_core.config import PriorityWeights, Settings
from atalaya_core.radar.priority import (
    InvalidRelevanceError,
    PriorityStatus,
    consistency_signal,
    engagement_rate,
    freshness,
    hit_signal,
    interaction_signal,
    performance_score,
    priority_score,
)

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
WEIGHTS = PriorityWeights()


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    for name in Settings.model_fields:
        monkeypatch.delenv(f"ATALAYA_{name.upper()}", raising=False)
    return Settings()


# hit_signal


def test_hit_signal_is_the_log_of_the_ratio_with_the_default_cap() -> None:
    assert hit_signal(4.4, 10) == pytest.approx(math.log10(4.4))
    assert hit_signal(1.9, 10) == pytest.approx(math.log10(1.9))


def test_hit_signal_is_capped_at_one_and_floored_at_zero() -> None:
    assert hit_signal(50, 10) == 1.0
    assert hit_signal(10, 10) == 1.0
    assert hit_signal(0.5, 10) == 0.0
    assert hit_signal(1, 10) == 0.0


def test_hit_signal_of_a_zero_ratio_is_zero() -> None:
    assert hit_signal(0, 10) == 0.0


def test_hit_signal_is_none_without_outlier_ratio() -> None:
    assert hit_signal(None, 10) is None


def test_hit_signal_follows_the_cap() -> None:
    assert hit_signal(5, 5) == 1.0
    assert hit_signal(5, 10) == pytest.approx(math.log10(5))


# engagement_rate


def test_engagement_rate_adds_likes_and_comments_over_views() -> None:
    assert engagement_rate(1000, 40, 10) == 0.05


def test_engagement_rate_counts_one_missing_value_as_zero() -> None:
    assert engagement_rate(1000, 50, None) == 0.05
    assert engagement_rate(1000, None, 50) == 0.05


@pytest.mark.parametrize(
    ("views", "likes", "comments"),
    [(None, 10, 5), (0, 10, 5), (1000, None, None)],
)
def test_engagement_rate_is_none_without_views_or_without_likes_and_comments(
    views: int | None, likes: int | None, comments: int | None
) -> None:
    assert engagement_rate(views, likes, comments) is None


# interaction_signal


def test_interaction_signal_compares_with_the_median_of_the_baseline() -> None:
    baseline = [0.04, 0.05, 0.05, 0.05, 0.04, 0.05, 0.05, 0.04]  # median 0.05

    result = interaction_signal(360 / 4620, baseline, 3, 5)

    assert result == pytest.approx(math.log10(360 / 4620 / 0.05) / math.log10(3))


def test_interaction_signal_uses_the_middle_value_of_an_odd_baseline() -> None:
    assert interaction_signal(0.1, [0.01, 0.05, 0.02, 0.06, 0.04], 3, 5) == pytest.approx(
        math.log10(0.1 / 0.04) / math.log10(3)
    )


def test_interaction_signal_is_capped_and_floored() -> None:
    baseline = [0.05] * 5

    assert interaction_signal(0.15, baseline, 3, 5) == pytest.approx(1.0)
    assert interaction_signal(0.5, baseline, 3, 5) == 1.0
    assert interaction_signal(0.025, baseline, 3, 5) == 0.0


def test_interaction_signal_of_a_zero_rate_is_zero() -> None:
    assert interaction_signal(0.0, [0.05] * 5, 3, 5) == 0.0


def test_interaction_signal_is_none_without_item_rate() -> None:
    assert interaction_signal(None, [0.05] * 5, 3, 5) is None


def test_interaction_signal_is_none_with_a_small_baseline() -> None:
    assert interaction_signal(0.1, [0.05] * 4, 3, 5) is None
    assert interaction_signal(0.1, [0.05] * 5, 3, 5) is not None


def test_interaction_signal_is_none_when_the_median_is_zero() -> None:
    assert interaction_signal(0.1, [0.0, 0.0, 0.0, 0.05, 0.05], 3, 5) is None


# consistency_signal


def test_consistency_signal_is_the_share_of_hits() -> None:
    ratios = [1.2, 0.9, 3.4, 1.1, 0.8, 3.1, 1.0, 2.9]

    assert consistency_signal(ratios, 3.0, 5) == 0.25


def test_consistency_signal_counts_the_threshold_itself_as_a_hit() -> None:
    assert consistency_signal([3.0, 1.0, 1.0, 1.0, 1.0], 3.0, 5) == 0.2


def test_consistency_signal_is_zero_when_nothing_hit() -> None:
    assert consistency_signal([1.0] * 5, 3.0, 5) == 0.0


def test_consistency_signal_is_none_with_a_small_baseline() -> None:
    assert consistency_signal([5.0] * 4, 3.0, 5) is None
    assert consistency_signal([], 3.0, 5) is None


# freshness


def test_freshness_halves_every_half_life() -> None:
    assert freshness(NOW, NOW, NOW, 7) == 1.0
    assert freshness(NOW - timedelta(days=7), NOW, NOW, 7) == 0.5
    assert freshness(NOW - timedelta(days=14), NOW, NOW, 7) == 0.25
    assert freshness(NOW - timedelta(days=3.5), NOW, NOW, 7) == pytest.approx(0.5**0.5)


def test_freshness_of_a_future_date_is_one() -> None:
    assert freshness(NOW + timedelta(days=2), NOW, NOW, 7) == 1.0


def test_freshness_falls_back_to_captured_at_without_published_at() -> None:
    assert freshness(None, NOW - timedelta(days=7), NOW, 7) == 0.5


def test_freshness_prefers_published_at_over_captured_at() -> None:
    assert freshness(NOW - timedelta(days=14), NOW, NOW, 7) == 0.25


def test_freshness_counts_fractions_of_a_day() -> None:
    assert freshness(NOW - timedelta(hours=12), NOW, NOW, 7) == pytest.approx(0.5 ** (0.5 / 7))


# performance_score


def test_performance_score_weights_the_three_signals() -> None:
    assert performance_score(1.0, 0.0, 0.0, WEIGHTS) == 0.6
    assert performance_score(0.0, 1.0, 0.0, WEIGHTS) == 0.25
    assert performance_score(0.0, 0.0, 1.0, WEIGHTS) == 0.15
    assert performance_score(1.0, 1.0, 1.0, WEIGHTS) == 1.0


def test_performance_score_rescales_the_weights_without_interaction() -> None:
    # (0.6 * 0.8 + 0.15 * 0.2) / 0.75 = 0.68
    assert performance_score(0.8, None, 0.2, WEIGHTS) == 0.68


def test_performance_score_rescales_the_weights_without_consistency() -> None:
    # (0.6 * 0.8 + 0.25 * 0.2) / 0.85 = 0.6235...
    assert performance_score(0.8, 0.2, None, WEIGHTS) == 0.62


def test_performance_score_with_only_hit_is_the_hit() -> None:
    assert performance_score(0.4, None, None, WEIGHTS) == 0.4


def test_performance_score_is_none_without_hit() -> None:
    assert performance_score(None, 0.9, 0.9, WEIGHTS) is None


def test_performance_score_rounds_half_up_to_two_decimals() -> None:
    assert performance_score(0.525, None, None, WEIGHTS) == 0.53
    assert performance_score(0.524, None, None, WEIGHTS) == 0.52


def test_performance_score_rounds_an_exact_tie_that_float_arithmetic_leaves_below_it() -> None:
    # (0.6 + 0.15 * 0.625) / 0.75 is exactly 0.925, but the float arrives as 0.92499999999999993.
    assert performance_score(1.0, None, 0.625, WEIGHTS) == 0.93


def test_performance_score_follows_custom_weights() -> None:
    weights = PriorityWeights(hit=0.5, interaction=0.3, consistency=0.2)

    assert performance_score(1.0, 0.0, 0.0, weights) == 0.5


# priority_score


def test_priority_score_without_relevance_is_pending_judgment() -> None:
    assert priority_score(None, 0.9, 1.0) == (None, PriorityStatus.PENDING_JUDGMENT)
    assert priority_score(None, None, 1.0) == (None, PriorityStatus.PENDING_JUDGMENT)


def test_priority_score_without_performance_replaces_the_factor_with_one_half() -> None:
    assert priority_score(0.8, None, 0.5) == (20.0, PriorityStatus.NO_PERFORMANCE_DATA)


def test_priority_score_without_performance_equals_the_lowest_performance() -> None:
    for relevance, fresh in [(0.8, 0.5), (1.0, 1.0), (0.37, 0.81)]:
        without_data, _ = priority_score(relevance, None, fresh)
        lowest, _ = priority_score(relevance, 0.0, fresh)
        assert without_data == lowest


def test_priority_score_with_everything_is_ok() -> None:
    assert priority_score(0.8, 0.52, 0.5) == (30.4, PriorityStatus.OK)


def test_priority_score_range_goes_from_half_to_full_value() -> None:
    assert priority_score(1.0, 0.0, 1.0) == (50.0, PriorityStatus.OK)
    assert priority_score(1.0, 1.0, 1.0) == (100.0, PriorityStatus.OK)
    assert priority_score(0.0, 1.0, 1.0) == (0.0, PriorityStatus.OK)


def test_priority_score_rounds_half_up_to_one_decimal() -> None:
    # With performance 0 the score is 50 * relevance: 30.25 and 30.45 sit on the rounding edge.
    assert priority_score(0.605, 0.0, 1.0) == (30.3, PriorityStatus.OK)
    assert priority_score(0.609, 0.0, 1.0) == (30.5, PriorityStatus.OK)


def test_priority_score_rounds_an_exact_tie_that_float_arithmetic_leaves_below_it() -> None:
    # 100 * 0.03 * (0.5 + 0.5 * 0.9) * 1 is exactly 2.85, but the float arrives as 2.8499999...
    assert priority_score(0.03, 0.90, 1.0) == (2.9, PriorityStatus.OK)


@pytest.mark.parametrize("relevance", [-0.1, 1.1])
def test_priority_score_rejects_a_relevance_outside_zero_to_one(relevance: float) -> None:
    with pytest.raises(InvalidRelevanceError, match="between 0 and 1"):
        priority_score(relevance, 0.5, 1.0)


# Settings


def test_priority_settings_defaults(settings: Settings) -> None:
    assert settings.priority_weights == PriorityWeights(hit=0.6, interaction=0.25, consistency=0.15)
    assert settings.priority_hit_cap == 10
    assert settings.priority_interaction_cap == 3
    assert settings.priority_half_life_days == 7
    assert settings.priority_baseline_size == 20
    assert settings.priority_min_baseline == 5
    assert settings.priority_hit_threshold == 3.0


def test_priority_weights_are_read_from_a_json_environment_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "ATALAYA_PRIORITY_WEIGHTS", '{"hit": 0.5, "interaction": 0.3, "consistency": 0.2}'
    )

    assert Settings().priority_weights == PriorityWeights(hit=0.5, interaction=0.3, consistency=0.2)


@pytest.mark.parametrize(
    "weights",
    [
        '{"hit": 0.6, "interaction": 0.25, "consistency": 0.25}',
        '{"hit": 0.5, "interaction": 0.25, "consistency": 0.15}',
        '{"hit": 1.2, "interaction": -0.1, "consistency": -0.1}',
    ],
)
def test_weights_that_do_not_add_up_to_one_stop_settings(
    monkeypatch: pytest.MonkeyPatch, weights: str
) -> None:
    monkeypatch.setenv("ATALAYA_PRIORITY_WEIGHTS", weights)

    with pytest.raises(ValidationError):
        Settings()


def test_weights_that_add_up_to_one_within_float_error_are_accepted() -> None:
    PriorityWeights(hit=0.1, interaction=0.2, consistency=0.7)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PRIORITY_HIT_CAP", "1"),
        ("PRIORITY_INTERACTION_CAP", "0.5"),
        ("PRIORITY_HALF_LIFE_DAYS", "0"),
        ("PRIORITY_BASELINE_SIZE", "0"),
        ("PRIORITY_MIN_BASELINE", "0"),
        ("PRIORITY_HIT_THRESHOLD", "0"),
    ],
)
def test_priority_settings_reject_values_that_break_the_formulas(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(f"ATALAYA_{name}", value)

    with pytest.raises(ValidationError):
        Settings()


def test_a_baseline_minimum_above_the_baseline_size_stops_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ATALAYA_PRIORITY_BASELINE_SIZE", "4")
    monkeypatch.setenv("ATALAYA_PRIORITY_MIN_BASELINE", "5")

    with pytest.raises(ValidationError, match="must not exceed"):
        Settings()


def test_a_baseline_minimum_equal_to_the_baseline_size_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ATALAYA_PRIORITY_BASELINE_SIZE", "5")
    monkeypatch.setenv("ATALAYA_PRIORITY_MIN_BASELINE", "5")

    assert Settings().priority_min_baseline == 5


@pytest.mark.parametrize("value", ["inf", "-inf", "nan"])
@pytest.mark.parametrize(
    "name",
    [
        "PRIORITY_HIT_CAP",
        "PRIORITY_INTERACTION_CAP",
        "PRIORITY_HALF_LIFE_DAYS",
        "PRIORITY_HIT_THRESHOLD",
    ],
)
def test_priority_settings_reject_infinity_and_nan(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(f"ATALAYA_{name}", value)

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize("bad", [math.inf, -math.inf, math.nan])
@pytest.mark.parametrize("weight", ["hit", "interaction", "consistency"])
def test_priority_weights_reject_infinity_and_nan(weight: str, bad: float) -> None:
    weights = {"hit": 0.6, "interaction": 0.25, "consistency": 0.15, weight: bad}

    with pytest.raises(ValidationError):
        PriorityWeights(**weights)


def test_a_different_hit_cap_changes_the_signal(monkeypatch: pytest.MonkeyPatch) -> None:
    default_cap = Settings().priority_hit_cap
    monkeypatch.setenv("ATALAYA_PRIORITY_HIT_CAP", "5")

    assert hit_signal(4.4, Settings().priority_hit_cap) != hit_signal(4.4, default_cap)
    assert hit_signal(5, Settings().priority_hit_cap) == 1.0


def test_a_different_interaction_cap_changes_the_signal(monkeypatch: pytest.MonkeyPatch) -> None:
    baseline = [0.05] * 5
    default_cap = Settings().priority_interaction_cap
    monkeypatch.setenv("ATALAYA_PRIORITY_INTERACTION_CAP", "6")

    assert interaction_signal(0.15, baseline, default_cap, 5) == pytest.approx(1.0)
    assert interaction_signal(
        0.15, baseline, Settings().priority_interaction_cap, 5
    ) == pytest.approx(math.log10(3) / math.log10(6))


def test_a_different_half_life_changes_the_freshness(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ATALAYA_PRIORITY_HALF_LIFE_DAYS", "14")
    published = NOW - timedelta(days=14)

    assert freshness(published, NOW, NOW, Settings().priority_half_life_days) == 0.5


def test_a_different_threshold_and_minimum_change_the_consistency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ATALAYA_PRIORITY_HIT_THRESHOLD", "2")
    monkeypatch.setenv("ATALAYA_PRIORITY_MIN_BASELINE", "8")
    settings = Settings()
    ratios = [1.2, 0.9, 3.4, 1.1, 0.8, 3.1, 1.0, 2.9]

    assert consistency_signal(
        ratios, settings.priority_hit_threshold, settings.priority_min_baseline
    ) == pytest.approx(3 / 8)
    assert (
        consistency_signal(
            ratios[:7], settings.priority_hit_threshold, settings.priority_min_baseline
        )
        is None
    )


# End to end: the example in docs/domain/calculations.md


def test_the_documented_example(settings: Settings) -> None:
    # The 8 earlier items of `example-studio`: (views, likes + comments, outlier_ratio).
    earlier = [
        (1200, 60, 1.2),
        (900, 36, 0.9),
        (1500, 75, 3.4),
        (1100, 55, 1.1),
        (800, 32, 0.8),
        (1300, 65, 3.1),
        (1000, 50, 1.0),
        (950, 38, 2.9),
    ]
    baseline_rates = [
        rate
        for views, interactions, _ in earlier
        if (rate := engagement_rate(views, interactions, 0)) is not None
    ]
    baseline_ratios = [ratio for _, _, ratio in earlier]
    published_at = NOW - timedelta(days=7)

    hit = hit_signal(4.4, settings.priority_hit_cap)
    item_rate = engagement_rate(4620, 300, 60)
    interaction = interaction_signal(
        item_rate,
        baseline_rates,
        settings.priority_interaction_cap,
        settings.priority_min_baseline,
    )
    consistency = consistency_signal(
        baseline_ratios, settings.priority_hit_threshold, settings.priority_min_baseline
    )
    fresh = freshness(published_at, NOW, NOW, settings.priority_half_life_days)
    performance = performance_score(hit, interaction, consistency, settings.priority_weights)

    assert hit == pytest.approx(0.6435, abs=5e-5)
    assert interaction == pytest.approx(0.4039, abs=5e-5)
    assert consistency == 0.25
    assert fresh == 0.5
    assert performance == 0.52
    assert priority_score(0.8, performance, fresh) == (30.4, PriorityStatus.OK)
    # Variations listed in the document.
    assert priority_score(0.8, None, fresh) == (20.0, PriorityStatus.NO_PERFORMANCE_DATA)
    assert priority_score(None, performance, fresh) == (None, PriorityStatus.PENDING_JUDGMENT)
    week_later = freshness(published_at, NOW, NOW + timedelta(days=7), 7)
    assert priority_score(0.8, performance, week_later) == (15.2, PriorityStatus.OK)
    # Without interaction (documented): (0.6 * 0.6435 + 0.15 * 0.25) / 0.75 -> 0.56.
    assert performance_score(hit, None, consistency, settings.priority_weights) == 0.56
