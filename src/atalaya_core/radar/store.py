from collections.abc import Sequence

from sqlalchemy import Engine
from sqlmodel import Session, select

from atalaya_core.radar.models import CapturedItem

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


def store_items(engine: Engine, items: Sequence[CapturedItem]) -> int:
    """Insert the items whose normalized URL is new and refresh the source-owned fields of
    the rest, in one transaction. Returns how many were inserted.

    It does not await, so two capture jobs never interleave inside it.
    """
    inserted = 0
    with Session(engine) as session:
        for item in items:
            existing = session.exec(
                select(CapturedItem).where(CapturedItem.url_normalized == item.url_normalized)
            ).first()
            if existing is None:
                session.add(item)
                inserted += 1
                continue
            for field in SOURCE_OWNED_FIELDS:
                setattr(existing, field, getattr(item, field))
            session.add(existing)
        session.commit()
    return inserted
