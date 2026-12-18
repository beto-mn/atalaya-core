"""Compute the priority score of stored items and keep it up to date."""

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Protocol

from sqlalchemy import ColumnElement, Engine
from sqlmodel import Session, col, select

from atalaya_core.config import Settings
from atalaya_core.jobs.scheduler import Job, JobKind, JobResult, utc_now
from atalaya_core.radar.models import CapturedItem
from atalaya_core.radar.priority import (
    consistency_signal,
    engagement_rate,
    freshness,
    hit_signal,
    interaction_signal,
    performance_score,
    priority_score,
)

PRIORITY_PERIOD = timedelta(days=1)
# Items recomputed per transaction. A write lock is held until the commit, so a capture
# that stores an item meanwhile waits for one chunk, not for the whole run.
CHUNK_SIZE = 200
ITEM_NOT_FOUND = "item_not_found"


class ItemNotFoundError(LookupError):
    """There is no item with the given id. It never carries the id or any content."""


class RelevanceLookup(Protocol):
    """Gives the relevance of an item, a number from 0 to 1, or `None` when the item has not
    been judged yet."""

    def __call__(self, item_id: str) -> float | None: ...


class NoJudgment:
    """The lookup used while no judgment is stored: every item is pending."""

    def __call__(self, item_id: str) -> float | None:
        return None


def _earlier_in_account(
    platform: str, account: str, published_at: datetime
) -> list[ColumnElement[bool]]:
    # Strictly earlier, so the item itself is never in its own baseline.
    return [
        col(CapturedItem.platform) == platform,
        col(CapturedItem.account) == account,
        col(CapturedItem.published_at) < published_at,
    ]


def _baseline_rates(
    session: Session, platform: str, account: str, published_at: datetime, size: int
) -> list[float]:
    # `views > 0` and "likes or comments present" are the cases in which `engagement_rate`
    # gives a rate. They are filtered here, not afterwards, so that an item without a rate
    # does not use up one of the `size` places.
    rows = session.exec(
        select(CapturedItem.views, CapturedItem.likes, CapturedItem.comments)
        .where(
            *_earlier_in_account(platform, account, published_at),
            col(CapturedItem.views) > 0,
            col(CapturedItem.likes).is_not(None) | col(CapturedItem.comments).is_not(None),
        )
        .order_by(col(CapturedItem.published_at).desc(), col(CapturedItem.id).desc())
        .limit(size)
    ).all()
    rates = (engagement_rate(*row) for row in rows)
    return [rate for rate in rates if rate is not None]


def _baseline_outlier_ratios(
    session: Session, platform: str, account: str, published_at: datetime, size: int
) -> list[float]:
    ratios = session.exec(
        select(CapturedItem.outlier_ratio)
        .where(
            *_earlier_in_account(platform, account, published_at),
            col(CapturedItem.outlier_ratio).is_not(None),
        )
        .order_by(col(CapturedItem.published_at).desc(), col(CapturedItem.id).desc())
        .limit(size)
    ).all()
    return [ratio for ratio in ratios if ratio is not None]


def _signals(
    session: Session, item: CapturedItem, settings: Settings
) -> tuple[float | None, float | None, float | None]:
    """The hit, interaction and consistency signals of an item.

    An item without `views` has no statistics. One without `published_at` or `account` has no
    baseline, so its interaction and consistency are `None`. Without a hit signal there is
    no `performance_score` whatever the other two are, so their baseline is not read.
    """
    hit = hit_signal(
        item.outlier_ratio if item.views is not None else None, settings.priority_hit_cap
    )
    if hit is None or item.published_at is None or item.account is None:
        return hit, None, None
    baseline = (
        session,
        item.platform,
        item.account,
        item.published_at,
        settings.priority_baseline_size,
    )
    interaction = interaction_signal(
        engagement_rate(item.views, item.likes, item.comments),
        _baseline_rates(*baseline),
        settings.priority_interaction_cap,
        settings.priority_min_baseline,
    )
    consistency = consistency_signal(
        _baseline_outlier_ratios(*baseline),
        settings.priority_hit_threshold,
        settings.priority_min_baseline,
    )
    return hit, interaction, consistency


def recompute_priority(
    session: Session,
    item_id: str,
    now: datetime,
    settings: Settings,
    relevance: RelevanceLookup,
) -> None:
    """Compute the performance and priority scores of one item and set them on it.

    Sets `performance_score`, `priority_score`, `priority_status` and `priority_computed_at`
    (`now`). It does **not** commit: the caller does, so the recompute joins the transaction
    of whatever changed the item (a capture, a retention refresh, a judgment). Nothing is
    stored until the caller commits, and a rollback discards it.

    Raises `ItemNotFoundError` when `item_id` does not exist, and `InvalidRelevanceError`
    when the lookup gives a value outside 0 to 1. In both cases nothing is changed.
    `now` must be timezone-aware (UTC).
    """
    item = session.get(CapturedItem, item_id)
    if item is None:
        raise ItemNotFoundError(ITEM_NOT_FOUND)
    hit, interaction, consistency = _signals(session, item, settings)
    performance = performance_score(hit, interaction, consistency, settings.priority_weights)
    fresh = freshness(item.published_at, item.captured_at, now, settings.priority_half_life_days)
    score, status = priority_score(relevance(item.id), performance, fresh)
    item.performance_score = performance
    item.priority_score = score
    item.priority_status = status
    item.priority_computed_at = now
    session.add(item)


def _item_ids(engine: Engine) -> list[str]:
    with Session(engine) as session:
        return list(session.exec(select(CapturedItem.id)).all())


def _recompute_chunk(
    engine: Engine,
    item_ids: list[str],
    now: datetime,
    settings: Settings,
    relevance: RelevanceLookup,
) -> None:
    with Session(engine) as session:
        for item_id in item_ids:
            try:
                recompute_priority(session, item_id, now, settings, relevance)
            except ItemNotFoundError:
                # Deleted since the ids were read: there is nothing left to recompute.
                continue
        session.commit()


async def recompute_all(
    engine: Engine, settings: Settings, relevance: RelevanceLookup, now: datetime
) -> None:
    """Recompute every item with the same `now`, committing every `CHUNK_SIZE` items.

    The database work (reading the ids and recomputing each chunk) runs in a worker thread,
    one chunk at a time, so it never blocks the event loop. `relevance` is called from that
    thread.
    """
    item_ids = await asyncio.to_thread(_item_ids, engine)
    for start in range(0, len(item_ids), CHUNK_SIZE):
        chunk = item_ids[start : start + CHUNK_SIZE]
        await asyncio.to_thread(_recompute_chunk, engine, chunk, now, settings, relevance)


def priority_jobs(
    settings: Settings,
    engine: Engine,
    relevance: RelevanceLookup | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> list[Job]:
    """The daily job that recomputes the priority score of every item, because freshness
    changes with time alone. It covers every source and creates no items, so its runs have
    `items_new = 0`.

    `relevance` defaults to `NoJudgment`. `clock` lets tests move time.
    """
    lookup = NoJudgment() if relevance is None else relevance

    async def run() -> JobResult:
        await recompute_all(engine, settings, lookup, clock())
        return JobResult()

    return [Job(JobKind.PRIORITY, None, PRIORITY_PERIOD, run)]
