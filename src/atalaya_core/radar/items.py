import base64
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Final, Literal, TypedDict

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    FiniteFloat,
)
from sqlalchemy import ColumnElement, and_, func, or_, tuple_, type_coerce
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped
from sqlmodel import Session, col, select

from atalaya_core.radar.models import CapturedItem
from atalaya_core.radar.sources import MANUAL_SOURCE_ID, Market
from atalaya_core.radar.urls import normalize_url

type Platform = Literal[
    "youtube", "web", "google_trends", "instagram", "tiktok", "linkedin", "x", "creative_center"
]
type ManualPlatform = Literal["instagram", "tiktok", "linkedin", "x", "creative_center"]
type ItemFormat = Literal["long_video", "short", "article", "podcast", "post", "carousel", "trend"]
type ItemState = Literal["unreviewed", "idea", "discarded"]
type Sort = Literal["recent", "hits", "priority"]

PAGE_SIZE: Final = 50
# "Hits only" threshold of `outlier_ratio` (docs/domain/calculations.md).
HITS_THRESHOLD: Final = 3.0

# The date of an item: its publication date, or its capture date when the source gives none.
# The migration indexes this same expression (`ix_captured_item_recent_id`).
_date_of_item = func.coalesce(col(CapturedItem.published_at), col(CapturedItem.captured_at))


def _to_utc(moment: datetime) -> datetime:
    try:
        return moment.astimezone(UTC)
    except OverflowError:
        # A valid date near the limits of `datetime` that UTC cannot hold, such as
        # `0001-01-01T00:00:00+05:00`.
        raise ValueError("date out of range") from None


_ISO_DATE_START = re.compile(r"\d{4}-\d{2}-\d{2}")


def _only_iso_text(value: object) -> object:
    # Pydantic would read `1765886400` or `-1` as a Unix timestamp.
    if isinstance(value, datetime) or (isinstance(value, str) and _ISO_DATE_START.match(value)):
        return value
    raise ValueError("date must be ISO 8601 text")


# An ISO 8601 date with a timezone, in UTC. The date of a `since` filter and of a cursor
# goes through it.
type UtcDatetime = Annotated[
    AwareDatetime, BeforeValidator(_only_iso_text), AfterValidator(_to_utc)
]


class InvalidCursorError(ValueError):
    """The cursor is corrupt or was made for another order."""


class DuplicateItemError(Exception):
    """The URL is already stored. Carries the id of the item that has it."""

    def __init__(self, existing_id: str) -> None:
        super().__init__(existing_id)
        self.existing_id = existing_id


class ItemChanges(TypedDict, total=False):
    """What a `PATCH` changes. A key that is absent leaves that field as it is."""

    state: ItemState
    note: str | None


class ItemFilters(BaseModel):
    model_config = ConfigDict(frozen=True)

    market: Market | None = None
    platform: Platform | None = None
    account: str | None = None
    format: ItemFormat | None = None
    state: ItemState | None = None
    since: UtcDatetime | None = None
    hits_only: bool = False


class _Cursor(BaseModel):
    """The sort key of the last item of a page. Opaque to the client."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    sort: Sort
    date: UtcDatetime
    id: str
    ratio: float | None = None
    score: FiniteFloat | None = None


@dataclass(frozen=True)
class ItemPage:
    items: list[CapturedItem]
    next_cursor: str | None
    total: int


def _encode_cursor(item: CapturedItem, sort: Sort) -> str:
    date = item.published_at or item.captured_at
    ratio = item.outlier_ratio if sort == "hits" else None
    score = item.priority_score if sort == "priority" else None
    token = _Cursor(sort=sort, date=date, id=item.id, ratio=ratio, score=score).model_dump_json()
    return base64.urlsafe_b64encode(token.encode()).decode()


def _decode_cursor(token: str, sort: Sort) -> _Cursor:
    try:
        cursor = _Cursor.model_validate_json(base64.urlsafe_b64decode(token.encode("ascii")))
    except ValueError:
        # Also covers bad base64, bad JSON and a failed validation.
        raise InvalidCursorError from None
    if cursor.sort != sort:
        raise InvalidCursorError
    return cursor


def _filter_conditions(filters: ItemFilters) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    for column, value in (
        (CapturedItem.market, filters.market),
        (CapturedItem.platform, filters.platform),
        (CapturedItem.account, filters.account),
        (CapturedItem.format, filters.format),
        (CapturedItem.state, filters.state),
    ):
        if value is not None:
            conditions.append(col(column) == value)
    if filters.since is not None:
        conditions.append(_date_of_item >= filters.since)
    if filters.hits_only:
        conditions.append(col(CapturedItem.outlier_ratio) >= HITS_THRESHOLD)
    return conditions


def _before_in_date_order(cursor: _Cursor) -> ColumnElement[bool]:
    # Row values keep the comparison on the `(date, id)` index. Typing the bound date as the
    # column makes SQLAlchemy store it in UTC, like every other datetime of the table.
    return tuple_(_date_of_item, col(CapturedItem.id)) < tuple_(
        type_coerce(cursor.date, _date_of_item.type), cursor.id
    )


def _score_column(sort: Literal["hits", "priority"]) -> Mapped[float | None]:
    # The orders that rank by a number, with the items that have none at the end.
    if sort == "hits":
        return col(CapturedItem.outlier_ratio)
    return col(CapturedItem.priority_score)


def _after_cursor(cursor: _Cursor) -> ColumnElement[bool]:
    if cursor.sort == "recent":
        return _before_in_date_order(cursor)
    column = _score_column(cursor.sort)
    value = cursor.ratio if cursor.sort == "hits" else cursor.score
    if value is None:
        return and_(column.is_(None), _before_in_date_order(cursor))
    return or_(
        column < value,
        and_(column == value, _before_in_date_order(cursor)),
        column.is_(None),
    )


def _order_by(sort: Sort) -> list[ColumnElement[Any]]:
    by_date: list[ColumnElement[Any]] = [_date_of_item.desc(), col(CapturedItem.id).desc()]
    if sort == "recent":
        return by_date
    return [_score_column(sort).desc().nulls_last(), *by_date]


def list_items(
    session: Session, filters: ItemFilters, sort: Sort, cursor_token: str | None
) -> ItemPage:
    """One page of items in the given order, after the cursor when there is one.

    `total` counts the items that meet the filters, whatever the cursor. Raises
    `InvalidCursorError` for a cursor that is corrupt or made for the other order.
    """
    cursor = None if cursor_token is None else _decode_cursor(cursor_token, sort)
    conditions = _filter_conditions(filters)
    total = session.exec(select(func.count()).select_from(CapturedItem).where(*conditions)).one()
    query = select(CapturedItem).where(*conditions)
    if cursor is not None:
        query = query.where(_after_cursor(cursor))
    # One more row than the page tells whether there is a next page.
    rows = list(session.exec(query.order_by(*_order_by(sort)).limit(PAGE_SIZE + 1)))
    page = rows[:PAGE_SIZE]
    next_cursor = _encode_cursor(page[-1], sort) if len(rows) > PAGE_SIZE else None
    return ItemPage(items=page, next_cursor=next_cursor, total=total)


def get_item(session: Session, item_id: str) -> CapturedItem | None:
    """The item with that id in any state. Returns None when it does not exist."""
    return session.get(CapturedItem, item_id)


def update_item(
    session: Session, item_id: str, changes: ItemChanges, now: datetime
) -> CapturedItem | None:
    """Apply the changes to an item. Returns None when the item does not exist."""
    item = session.get(CapturedItem, item_id)
    if item is None:
        return None
    new_state = changes.get("state")
    if new_state is not None and new_state != item.state:
        item.state = new_state
        item.state_changed_at = now
    if "note" in changes:
        item.note = changes["note"]
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def create_manual(
    session: Session, url: str, platform: ManualPlatform, note: str | None, now: datetime
) -> CapturedItem:
    """Store a link the owner captured by hand. Nothing is fetched from the URL.

    Raises `DuplicateItemError` when the normalized URL is already stored, whatever its origin,
    and `ValueError` when the URL cannot be normalized.
    """
    normalized_url = normalize_url(url)
    item = CapturedItem(
        source_id=MANUAL_SOURCE_ID,
        platform=platform,
        url=url,
        url_normalized=normalized_url,
        captured_at=now,
        origin="manual",
        note=note,
    )
    session.add(item)
    try:
        session.commit()
    except IntegrityError:
        # Inserting first and reading after leaves no gap for a second request to slip in.
        session.rollback()
        existing_id = session.exec(
            select(CapturedItem.id).where(CapturedItem.url_normalized == normalized_url)
        ).first()
        if existing_id is None:
            raise
        raise DuplicateItemError(existing_id) from None
    session.refresh(item)
    return item


def count_items(session: Session, filters: ItemFilters) -> int:
    """How many items meet the filters: the `total` of `list_items` without fetching a page."""
    return session.exec(
        select(func.count()).select_from(CapturedItem).where(*_filter_conditions(filters))
    ).one()


def top_items(session: Session, filters: ItemFilters, sort: Sort, limit: int) -> list[CapturedItem]:
    """The first `limit` items that meet the filters, in the order of `list_items`."""
    query = select(CapturedItem).where(*_filter_conditions(filters))
    return list(session.exec(query.order_by(*_order_by(sort)).limit(limit)))
