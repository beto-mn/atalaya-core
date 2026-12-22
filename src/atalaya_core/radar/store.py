from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Engine
from sqlmodel import Session, select

from atalaya_core.config import Settings
from atalaya_core.radar.models import CapturedItem
from atalaya_core.radar.recompute import RelevanceLookup, recompute_priority

# What a capture may overwrite on an item that already exists. `note`, `state` and the
# radar's own fields (`captured_at`, `source_id`, `url`, ...) are never touched (BR-RAD-002).
SOURCE_OWNED_FIELDS = (
    "title",
    "excerpt",
    "format",
    "approx_traffic",
    "duration_s",
    "language",
    "published_at",
    "expires_at",
)


@dataclass(frozen=True)
class StoreResult:
    inserted: int
    priority_failed: int


def store_items(
    engine: Engine,
    items: Sequence[CapturedItem],
    now: datetime,
    settings: Settings,
    relevance: RelevanceLookup,
) -> StoreResult:
    """Insert the items whose normalized URL is new, refresh the source-owned fields of the
    rest and recompute the priority score of every one of them, in one transaction. Returns
    how many were inserted and how many recomputes failed.

    The write lock is taken before the first read (`BEGIN IMMEDIATE`), so another writer, such
    as a capture on another thread, waits for the commit instead of saving the same URL between
    the read and the insert. It waits up to the busy timeout of the connection and fails if that
    runs out. pysqlite only begins a transaction at the first write.

    Each recompute runs in its own savepoint, after the item is flushed. A recompute that fails
    for any reason rolls back only itself: the item stays stored without a new score and the
    rest of the batch is unaffected. Losing the capture of a whole feed because one score
    failed would be worse than a stale score, which the daily job recomputes anyway.
    """
    inserted = 0
    priority_failed = 0
    with Session(engine) as session:
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        for item in items:
            existing = session.exec(
                select(CapturedItem).where(CapturedItem.url_normalized == item.url_normalized)
            ).first()
            if existing is None:
                stored = item
                session.add(stored)
                inserted += 1
            else:
                stored = existing
                for field in SOURCE_OWNED_FIELDS:
                    setattr(stored, field, getattr(item, field))
                session.add(stored)
            session.flush()
            try:
                with session.begin_nested():
                    recompute_priority(session, stored.id, now, settings, relevance)
            except Exception:
                priority_failed += 1
        session.commit()
    return StoreResult(inserted=inserted, priority_failed=priority_failed)
