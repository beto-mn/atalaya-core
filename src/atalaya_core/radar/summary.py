from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta, tzinfo
from typing import Final

from sqlmodel import Session, col, select

from atalaya_core.radar.items import ItemFilters, ItemState, count_items, top_items
from atalaya_core.radar.models import CapturedItem
from atalaya_core.radar.source_status import last_capture
from atalaya_core.radar.sources import Source

# "Last 7 days" is a moving window: from now minus this much.
RECENT_WINDOW: Final = timedelta(days=7)
TOP_HITS_SIZE: Final = 4

STATES: Final[tuple[ItemState, ...]] = ("unreviewed", "idea", "discarded")


@dataclass(frozen=True)
class SourceFailure:
    """A source whose latest finished capture failed."""

    id: str
    name: str
    error_code: str | None
    last_run_at: datetime | None


@dataclass(frozen=True)
class Summary:
    count_by_state: dict[ItemState, int]
    unreviewed_today: int
    hits_last_7_days: int
    latest_idea: CapturedItem | None
    top_hits: list[CapturedItem]
    failing_sources: list[SourceFailure]


def _start_of_today(now: datetime, tz: tzinfo) -> datetime:
    """The midnight of `now` in `tz`, as an instant."""
    return datetime.combine(now.astimezone(tz).date(), time.min, tzinfo=tz)


def _latest_idea(session: Session) -> CapturedItem | None:
    # The idea marked most recently. An idea with no change date (it was never moved by the
    # owner) goes last; the id keeps the order stable.
    return session.exec(
        select(CapturedItem)
        .where(col(CapturedItem.state) == "idea")
        .order_by(
            col(CapturedItem.state_changed_at).desc().nulls_last(), col(CapturedItem.id).desc()
        )
        .limit(1)
    ).first()


def _failing_sources(session: Session, sources: Sequence[Source]) -> list[SourceFailure]:
    failing = []
    for source in sources:
        capture = last_capture(session, source)
        if capture.last_status == "error":
            failing.append(
                SourceFailure(
                    id=source.id,
                    name=source.name,
                    error_code=capture.error_code,
                    last_run_at=capture.last_run_at,
                )
            )
    return failing


def build_summary(
    session: Session, sources: Sequence[Source], now: datetime, tz: tzinfo
) -> Summary:
    """The counts and highlights of the radar for the home screen.

    The counts use the same filters as `GET /api/radar/items`, so each one equals the `total` of
    that list with its equivalent query. "Today" starts at the midnight of `now` in `tz`;
    "last 7 days" is the moving window that ends at `now`. `now` and `tz` come from the caller:
    the clock is not read here.
    """
    recent = ItemFilters(since=now - RECENT_WINDOW, hits_only=True)
    return Summary(
        count_by_state={state: count_items(session, ItemFilters(state=state)) for state in STATES},
        unreviewed_today=count_items(
            session, ItemFilters(state="unreviewed", since=_start_of_today(now, tz))
        ),
        hits_last_7_days=count_items(session, recent),
        latest_idea=_latest_idea(session),
        top_hits=top_items(session, recent, "hits", TOP_HITS_SIZE),
        failing_sources=_failing_sources(session, sources),
    )
