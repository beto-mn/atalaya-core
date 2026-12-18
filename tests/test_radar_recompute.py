import asyncio
import itertools
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, func
from sqlmodel import Session, col, select

from atalaya_core.config import Settings
from atalaya_core.jobs.models import JobRun, JobStatus
from atalaya_core.jobs.scheduler import Job, JobKind, JobResult, Scheduler
from atalaya_core.radar.models import CapturedItem
from atalaya_core.radar.priority import InvalidRelevanceError
from atalaya_core.radar.recompute import (
    CHUNK_SIZE,
    ItemNotFoundError,
    NoJudgment,
    RelevanceLookup,
    priority_jobs,
    recompute_priority,
)

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
ACCOUNT = "example-studio"
SCENARIO_TIMEOUT = 5.0
_urls = itertools.count(1)


def make_item(**overrides: object) -> CapturedItem:
    number = next(_urls)
    fields: dict[str, object] = {
        "source_id": "src_example_studio",
        "platform": "youtube",
        "account": ACCOUNT,
        "url": f"https://video.example.com/watch/{number}",
        "url_normalized": f"https://video.example.com/watch/{number}",
        "format": "long_video",
        "captured_at": NOW - timedelta(days=30),
        "origin": "auto",
    }
    fields.update(overrides)
    return CapturedItem(**fields)  # type: ignore[arg-type]


def earlier_item(days_before_subject: int, **overrides: object) -> CapturedItem:
    """An earlier item of the account with an engagement rate of 0.05 and an `outlier_ratio`
    of 1.0, published `days_before_subject` days before `subject()`."""
    fields: dict[str, object] = {
        "published_at": NOW - timedelta(days=7 + days_before_subject),
        "views": 1000,
        "likes": 50,
        "comments": 0,
        "outlier_ratio": 1.0,
    }
    fields.update(overrides)
    return make_item(**fields)


def subject(**overrides: object) -> CapturedItem:
    """A hit (`outlier_ratio` 10, hit signal 1) with three times the account's engagement
    rate (interaction signal 1), published 7 days before `NOW` (freshness 0.5)."""
    fields: dict[str, object] = {
        "published_at": NOW - timedelta(days=7),
        "views": 1000,
        "likes": 150,
        "comments": 0,
        "outlier_ratio": 10.0,
    }
    fields.update(overrides)
    return make_item(**fields)


def store(engine: Engine, *items: CapturedItem) -> None:
    # Not expired on commit, so the tests can still read `item.id` afterwards.
    with Session(engine, expire_on_commit=False) as session:
        session.add_all(items)
        session.commit()


def stored(engine: Engine, item: CapturedItem) -> CapturedItem:
    with Session(engine) as session:
        return session.exec(select(CapturedItem).where(CapturedItem.id == item.id)).one()


def judged(relevance: dict[str, float]) -> RelevanceLookup:
    def lookup(item_id: str) -> float | None:
        return relevance.get(item_id)

    return lookup


def recompute(
    engine: Engine,
    settings: Settings,
    item: CapturedItem,
    relevance: float | None = None,
    now: datetime = NOW,
) -> CapturedItem:
    lookup = NoJudgment() if relevance is None else judged({item.id: relevance})
    with Session(engine) as session:
        recompute_priority(session, item.id, now, settings, lookup)
        session.commit()
    return stored(engine, item)


# AC1, AC3, AC5: the example of calculations.md, with a stored baseline


def documented_account() -> list[CapturedItem]:
    """The 8 earlier items of `example-studio` of calculations.md: views, likes + comments and
    `outlier_ratio`, one every 10 days before the item of the example."""
    rows = [
        (1200, 60, 1.2),
        (900, 36, 0.9),
        (1500, 75, 3.4),
        (1100, 55, 1.1),
        (800, 32, 0.8),
        (1300, 65, 3.1),
        (1000, 50, 1.0),
        (950, 38, 2.9),
    ]
    return [
        earlier_item(10 * (number + 1), views=views, likes=interactions, outlier_ratio=ratio)
        for number, (views, interactions, ratio) in enumerate(rows)
    ]


def documented_item() -> CapturedItem:
    return subject(views=4620, likes=300, comments=60, outlier_ratio=4.4)


def test_the_documented_example_is_recomputed_from_a_stored_baseline(
    engine: Engine, settings: Settings
) -> None:
    item = documented_item()
    store(engine, *documented_account(), item)

    result = recompute(engine, settings, item, relevance=0.8)

    assert result.performance_score == 0.52
    assert result.priority_score == 30.4
    assert result.priority_status == "ok"
    assert result.priority_computed_at == NOW


def test_an_item_without_metrics_is_marked_without_performance_data(
    engine: Engine, settings: Settings
) -> None:
    # An RSS item: it has a date and an account, but no views, likes or `outlier_ratio`.
    item = subject(views=None, likes=None, comments=None, outlier_ratio=None)
    store(engine, *documented_account(), item)

    result = recompute(engine, settings, item, relevance=0.8)

    assert result.performance_score is None
    assert result.priority_score == 20.0
    assert result.priority_status == "no_performance_data"
    assert result.priority_computed_at == NOW


def test_an_item_without_a_judgment_has_a_null_score_and_is_pending(
    engine: Engine, settings: Settings
) -> None:
    item = documented_item()
    store(engine, *documented_account(), item)

    result = recompute(engine, settings, item, relevance=None)

    # The statistics do not depend on the judgment, so they are stored anyway.
    assert result.performance_score == 0.52
    assert result.priority_score is None
    assert result.priority_status == "pending_judgment"
    assert result.priority_computed_at == NOW


def test_an_item_with_neither_metrics_nor_judgment_is_pending_judgment(
    engine: Engine, settings: Settings
) -> None:
    item = subject(views=None, likes=None, comments=None, outlier_ratio=None)
    store(engine, item)

    result = recompute(engine, settings, item, relevance=None)

    assert (result.performance_score, result.priority_score) == (None, None)
    assert result.priority_status == "pending_judgment"


def test_a_new_judgment_replaces_the_stored_score(engine: Engine, settings: Settings) -> None:
    item = documented_item()
    store(engine, *documented_account(), item)
    recompute(engine, settings, item, relevance=0.8)

    result = recompute(engine, settings, item, relevance=0.4)

    assert result.priority_score == 15.2
    assert result.priority_status == "ok"


def test_a_relevance_outside_0_to_1_is_rejected_and_nothing_changes(
    engine: Engine, settings: Settings
) -> None:
    item = documented_item()
    store(engine, item)

    with Session(engine) as session, pytest.raises(InvalidRelevanceError):
        recompute_priority(session, item.id, NOW, settings, judged({item.id: 1.5}))

    unchanged = stored(engine, item)
    assert unchanged.priority_status == "pending_judgment"
    assert unchanged.priority_computed_at is None


def test_a_naive_now_is_rejected_and_nothing_changes(engine: Engine, settings: Settings) -> None:
    item = documented_item()
    store(engine, item)

    with Session(engine) as session, pytest.raises(TypeError):
        recompute_priority(session, item.id, NOW.replace(tzinfo=None), settings, NoJudgment())

    assert stored(engine, item).priority_computed_at is None


def test_an_item_that_does_not_exist_raises_and_stores_nothing(
    engine: Engine, settings: Settings
) -> None:
    item = documented_item()
    store(engine, item)

    with Session(engine) as session:
        with pytest.raises(ItemNotFoundError) as error:
            recompute_priority(session, "does-not-exist", NOW, settings, NoJudgment())
        session.commit()

    assert str(error.value) == "item_not_found"
    assert stored(engine, item).priority_computed_at is None
    with Session(engine) as session:
        assert session.exec(select(func.count()).select_from(CapturedItem)).one() == 1


# AC4: the caller owns the transaction


def test_recompute_priority_does_not_commit(engine: Engine, settings: Settings) -> None:
    item = documented_item()
    store(engine, *documented_account(), item)

    with Session(engine) as session:
        recompute_priority(session, item.id, NOW, settings, judged({item.id: 0.8}))
        session.flush()  # even written, it is not visible to others until the commit
        assert stored(engine, item).priority_status == "pending_judgment"
        session.rollback()
        assert stored(engine, item).priority_status == "pending_judgment"

        recompute_priority(session, item.id, NOW, settings, judged({item.id: 0.8}))
        session.commit()

    assert stored(engine, item).priority_score == 30.4


# AC1, decision 8: what counts as the baseline of an item


def performance_of(engine: Engine, settings: Settings, item: CapturedItem) -> float | None:
    return recompute(engine, settings, item, relevance=1.0).performance_score


def test_the_reference_baseline_gives_each_signal_its_full_weight(
    engine: Engine, settings: Settings
) -> None:
    # hit 1.0 and interaction 1.0 (rate 3x the median), consistency 0 (no earlier hit):
    # 0.6 * 1 + 0.25 * 1 + 0.15 * 0 = 0.85. The next tests change one rule at a time.
    item = subject()
    store(engine, *(earlier_item(day) for day in range(1, 6)), item)

    assert performance_of(engine, settings, item) == 0.85


@pytest.mark.parametrize(
    "ignored",
    [
        {"account": "other-studio"},
        {"platform": "web"},
        {"published_at": NOW - timedelta(days=6)},
        {"published_at": NOW - timedelta(days=7)},
    ],
    ids=["other account", "other platform", "published after", "published at the same moment"],
)
def test_items_outside_the_account_or_not_published_before_are_not_in_the_baseline(
    engine: Engine, settings: Settings, ignored: dict[str, object]
) -> None:
    # Six items that would change both signals: a rate 10x the baseline's (the median would
    # move) and hits (the consistency would rise).
    distractors = [
        earlier_item(day, likes=500, outlier_ratio=5.0, **ignored) for day in range(1, 7)
    ]
    item = subject()
    store(engine, *(earlier_item(day) for day in range(1, 6)), *distractors, item)

    assert performance_of(engine, settings, item) == 0.85


def test_the_item_is_not_part_of_its_own_baseline(engine: Engine, settings: Settings) -> None:
    # Its own `outlier_ratio` of 10 would make the consistency 1 / 6 and the result 0.88.
    item = subject()
    store(engine, *(earlier_item(day) for day in range(1, 6)), item)

    assert performance_of(engine, settings, item) == 0.85


def test_the_baseline_is_the_20_most_recent_earlier_items(
    engine: Engine, settings: Settings
) -> None:
    newest = [earlier_item(day) for day in range(1, 21)]
    # Older than the newest 20, and more of them: a rate 10x the baseline's and hits. Counted,
    # they would move the median and the consistency.
    older = [earlier_item(day, likes=500, outlier_ratio=5.0) for day in range(21, 46)]
    item = subject()
    store(engine, *newest, *older, item)

    assert performance_of(engine, settings, item) == 0.85


def test_items_without_a_rate_do_not_count_toward_the_20_of_the_interaction(
    engine: Engine, settings: Settings
) -> None:
    valid = [earlier_item(day) for day in range(26, 31)]
    # Newer, with views but no likes or comments: they have an `outlier_ratio`, no rate.
    without_rate = [earlier_item(day, likes=None, comments=None) for day in range(1, 26)]
    item = subject()
    store(engine, *valid, *without_rate, item)

    # The 5 valid rates are the baseline (interaction 1), and the consistency is the share of
    # hits among the 20 newest ratios (0): 0.6 + 0.25.
    assert performance_of(engine, settings, item) == 0.85


def test_items_without_an_outlier_ratio_do_not_count_toward_the_20_of_the_consistency(
    engine: Engine, settings: Settings
) -> None:
    # 5 older items, 2 of them hits (3.0 is the threshold).
    valid = [earlier_item(day, outlier_ratio=3.0 if day % 2 else 1.0) for day in range(26, 31)]
    # Newer items with no data at all, as an RSS source would give.
    empty = [
        earlier_item(day, views=None, likes=None, comments=None, outlier_ratio=None)
        for day in range(1, 26)
    ]
    item = subject()
    store(engine, *valid, *empty, item)

    # Consistency 2 / 5 = 0.4: 0.6 + 0.25 + 0.15 * 0.4. The empty items took no place.
    assert performance_of(engine, settings, item) == 0.91


def test_a_baseline_of_fewer_than_5_items_leaves_only_the_hit_signal(
    engine: Engine, settings: Settings
) -> None:
    item = subject()
    store(engine, *(earlier_item(day) for day in range(1, 5)), item)

    # Interaction and consistency are null, so the hit carries the whole weight.
    assert performance_of(engine, settings, item) == 1.0


@pytest.mark.parametrize(
    "missing",
    [{"account": None}, {"published_at": None}],
    ids=["no account", "no publication date"],
)
def test_an_item_without_an_account_or_a_date_has_no_baseline(
    engine: Engine, settings: Settings, missing: dict[str, None]
) -> None:
    item = subject(**missing)
    store(engine, *(earlier_item(day) for day in range(1, 6)), item)

    # Only the hit signal: the baseline cannot be told.
    assert performance_of(engine, settings, item) == 1.0


def test_an_item_without_a_publication_date_ages_from_its_capture_date(
    engine: Engine, settings: Settings
) -> None:
    item = subject(published_at=None, captured_at=NOW - timedelta(days=7))
    store(engine, item)

    result = recompute(engine, settings, item, relevance=1.0)

    # 100 * 1 * (0.5 + 0.5 * 1) * 0.5
    assert result.priority_score == 50.0


def test_an_item_without_views_has_no_performance_even_with_an_outlier_ratio(
    engine: Engine, settings: Settings
) -> None:
    item = subject(views=None)
    store(engine, *(earlier_item(day) for day in range(1, 6)), item)

    result = recompute(engine, settings, item, relevance=1.0)

    assert result.performance_score is None
    assert result.priority_status == "no_performance_data"


def test_an_exact_rounding_tie_is_stored_rounded_up(engine: Engine, settings: Settings) -> None:
    # Hit 1 (ratio 12 is above the cap), no interaction (the item has no likes or comments),
    # consistency 5 / 8: (0.6 + 0.15 * 0.625) / 0.75 = 0.925 exactly, so 0.93.
    ratios = [5.0] * 5 + [1.0] * 3
    earlier = [earlier_item(day, outlier_ratio=ratio) for day, ratio in enumerate(ratios, 1)]
    item = subject(outlier_ratio=12.0, likes=None, comments=None)
    store(engine, *earlier, item)

    # Computed at its publication date, the freshness is 1.
    result = recompute(engine, settings, item, relevance=1.0, now=NOW - timedelta(days=7))

    assert result.performance_score == 0.93
    # 100 * 1 * (0.5 + 0.5 * 0.93) * 1 = 96.5
    assert result.priority_score == 96.5
    assert result.priority_status == "ok"


def test_the_settings_choose_the_minimum_of_the_baseline(
    engine: Engine, settings: Settings
) -> None:
    item = subject()
    store(engine, *(earlier_item(day) for day in range(1, 6)), item)
    stricter = settings.model_copy(update={"priority_min_baseline": 6})

    # With 5 items the baseline is too small for a minimum of 6: only the hit signal.
    assert performance_of(engine, stricter, item) == 1.0


def test_the_settings_choose_the_size_of_the_baseline(engine: Engine, settings: Settings) -> None:
    newest = [earlier_item(day) for day in range(1, 6)]
    older = [earlier_item(day, likes=500, outlier_ratio=5.0) for day in range(6, 16)]
    item = subject()
    store(engine, *newest, *older, item)
    smaller = settings.model_copy(update={"priority_baseline_size": 5})

    # A size of 5 keeps the 5 newest items and drops the 10 older ones.
    assert performance_of(engine, smaller, item) == 0.85


# AC4: the daily job


def job_of(engine: Engine, settings: Settings, clock_now: datetime, **kwargs: object) -> Job:
    [job] = priority_jobs(settings, engine, clock=lambda: clock_now, **kwargs)  # type: ignore[arg-type]
    return job


def run_job(job: Job) -> JobResult:
    async def run() -> JobResult:
        return await job.run()

    return asyncio.run(run())


def test_the_priority_job_runs_daily_for_every_source(engine: Engine, settings: Settings) -> None:
    job = job_of(engine, settings, NOW)

    assert (job.kind, job.source_id, job.period) == (JobKind.PRIORITY, None, timedelta(days=1))


def test_the_priority_job_recomputes_every_item_and_reports_no_new_items(
    engine: Engine, settings: Settings
) -> None:
    item = documented_item()
    store(engine, *documented_account(), item)
    job = job_of(engine, settings, NOW, relevance=judged({item.id: 0.8}))

    result = run_job(job)

    assert (result.items_new, result.error_code) == (0, None)
    assert stored(engine, item).priority_score == 30.4
    with Session(engine) as session:
        computed = session.exec(
            select(func.count()).where(col(CapturedItem.priority_computed_at) == NOW)
        ).one()
    assert computed == 9  # the 8 earlier items and the item itself


def test_the_priority_job_marks_every_item_pending_until_there_is_a_judgment(
    engine: Engine, settings: Settings
) -> None:
    item = documented_item()
    store(engine, *documented_account(), item)

    run_job(job_of(engine, settings, NOW))

    result = stored(engine, item)
    assert (result.priority_score, result.priority_status) == (None, "pending_judgment")
    assert result.performance_score == 0.52
    assert result.priority_computed_at == NOW


def test_the_priority_job_of_an_empty_table_succeeds(engine: Engine, settings: Settings) -> None:
    result = run_job(job_of(engine, settings, NOW))

    assert (result.items_new, result.error_code) == (0, None)


def test_the_priority_job_recomputes_the_items_of_every_chunk(
    engine: Engine, settings: Settings
) -> None:
    total = 2 * CHUNK_SIZE + 50
    store(engine, *(make_item(published_at=NOW - timedelta(days=n)) for n in range(total)))

    run_job(job_of(engine, settings, NOW))

    with Session(engine) as session:
        computed = session.exec(
            select(func.count()).where(col(CapturedItem.priority_computed_at) == NOW)
        ).one()
    assert computed == total


def test_an_item_deleted_while_the_job_runs_does_not_stop_it(
    engine: Engine, settings: Settings
) -> None:
    total = CHUNK_SIZE + 50
    items = [make_item(published_at=NOW - timedelta(days=n)) for n in range(total)]
    store(engine, *items)
    all_ids = {item.id for item in items}
    seen: list[str] = []
    deleted: list[str] = []

    def lookup(item_id: str) -> float | None:
        # The first item of the second chunk: the first one is already committed, and the
        # chunk has not written anything yet. Delete an item the job has not reached.
        seen.append(item_id)
        if len(seen) == CHUNK_SIZE + 1:
            [gone, *_] = sorted(all_ids - set(seen))
            with Session(engine) as session:
                session.delete(session.get(CapturedItem, gone))
                session.commit()
            deleted.append(gone)
        return None

    result = run_job(job_of(engine, settings, NOW, relevance=lookup))

    assert result.error_code is None
    with Session(engine) as session:
        recomputed = session.exec(
            select(func.count()).where(col(CapturedItem.priority_computed_at) == NOW)
        ).one()
        assert session.get(CapturedItem, deleted[0]) is None
    assert recomputed == total - 1


def test_the_priority_job_does_its_database_work_off_the_event_loop(
    engine: Engine, settings: Settings
) -> None:
    total = CHUNK_SIZE + 50
    store(engine, *(make_item(published_at=NOW - timedelta(days=n)) for n in range(total)))
    lookup_threads: set[int] = set()

    def lookup(item_id: str) -> float | None:
        # Called inside the recompute of an item, so it runs where the database work runs.
        lookup_threads.add(threading.get_ident())
        return None

    async def scenario() -> int:
        await job_of(engine, settings, NOW, relevance=lookup).run()
        return threading.get_ident()

    loop_thread = asyncio.run(scenario())

    assert lookup_threads
    assert loop_thread not in lookup_threads


def finished_runs(engine: Engine) -> list[JobRun]:
    with Session(engine) as session:
        return list(
            session.exec(
                select(JobRun)
                .where(col(JobRun.status) != JobStatus.RUNNING)
                .order_by(col(JobRun.started_at))
            ).all()
        )


async def wait_for_finished_runs(engine: Engine, expected: int) -> list[JobRun]:
    deadline = time.monotonic() + SCENARIO_TIMEOUT
    while time.monotonic() < deadline:
        runs = finished_runs(engine)
        if len(runs) == expected:
            return runs
        await asyncio.sleep(0.01)
    raise AssertionError("the runs did not finish")


def test_the_daily_job_updates_the_freshness_as_time_passes(
    engine: Engine, settings: Settings
) -> None:
    item = documented_item()
    store(engine, *documented_account(), item)
    clock = [NOW]

    async def scenario() -> list[JobRun]:
        [job] = priority_jobs(
            settings, engine, relevance=judged({item.id: 0.8}), clock=lambda: clock[0]
        )
        scheduler = Scheduler(engine, [job], lambda: clock[0])
        await scheduler.start()
        try:
            await wait_for_finished_runs(engine, 1)
            assert stored(engine, item).priority_score == 30.4
            # Less than a day later: it is not due, nothing is recomputed.
            clock[0] = NOW + timedelta(hours=23)
            await scheduler.check()
            await asyncio.sleep(0.1)
            assert len(finished_runs(engine)) == 1
            assert stored(engine, item).priority_computed_at == NOW
            # A week later: the freshness went from 0.5 to 0.25.
            clock[0] = NOW + timedelta(days=7)
            await scheduler.check()
            return await wait_for_finished_runs(engine, 2)
        finally:
            await scheduler.stop()

    runs = asyncio.run(asyncio.wait_for(scenario(), timeout=2 * SCENARIO_TIMEOUT))

    assert [(run.job, run.source_id, run.status, run.items_new) for run in runs] == [
        (JobKind.PRIORITY, None, JobStatus.OK, 0)
    ] * 2
    result = stored(engine, item)
    assert result.priority_score == 15.2
    assert result.priority_status == "ok"
    assert result.priority_computed_at == NOW + timedelta(days=7)
