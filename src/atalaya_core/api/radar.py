import logging
import unicodedata
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, Self
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    model_validator,
)
from sqlmodel import Session

from atalaya_core.db import SessionDep
from atalaya_core.radar.items import (
    DuplicateItemError,
    InvalidCursorError,
    ItemChanges,
    ItemFilters,
    ItemFormat,
    ItemState,
    ManualPlatform,
    Platform,
    Sort,
    create_manual,
    get_item,
    list_items,
    update_item,
)
from atalaya_core.radar.judgment import latest_judgments
from atalaya_core.radar.models import CapturedItem, ItemJudgment
from atalaya_core.radar.source_status import LastStatus, last_capture
from atalaya_core.radar.sources import (
    SOURCES_MISSING,
    Market,
    SourceKind,
    SourcePlatform,
    SourcesError,
    load_sources,
)
from atalaya_core.radar.summary import build_summary
from atalaya_core.radar.urls import is_http_url, normalize_url

NOTE_MAX_LENGTH = 2000
DUPLICATE = "duplicate"
# What `CapturedItem.id` generates (`uuid4().hex`).
ITEM_ID_PATTERN = r"^[0-9a-f]{32}$"

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/radar", tags=["radar"])

# Only validates: the URL is stored as the owner sent it.
_HTTP_URL = TypeAdapter(HttpUrl)


class ErrorResponse(BaseModel):
    error_code: str


class DuplicateError(BaseModel):
    error_code: Literal["duplicate"]
    existing_id: str


class SourcesUnavailable(BaseModel):
    error_code: Literal["sources_missing", "sources_invalid"]


class Metrics(BaseModel):
    views: int | None
    likes: int | None
    comments: int | None
    read_at: datetime | None


class RadarItem(BaseModel):
    id: str
    source_id: str
    platform: Platform
    market: Market | None
    account: str | None
    url: str
    title: str | None
    excerpt: str | None
    format: ItemFormat | None
    approx_traffic: str | None
    duration_s: int | None
    language: str | None
    published_at: datetime | None
    captured_at: datetime
    metrics: Metrics
    outlier_ratio: float | None
    priority_score: float | None
    priority_status: Literal["ok", "no_performance_data", "pending_judgment"]
    priority_reason: str | None
    relevance: float | None
    pillar: str | None
    origin: Literal["auto", "manual"]
    note: str | None
    state: ItemState


class RadarItemPage(BaseModel):
    items: list[RadarItem]
    next_cursor: str | None
    total: int


class RadarSource(BaseModel):
    id: str
    name: str
    kind: SourceKind
    market: Market | None
    platform: SourcePlatform | None
    account: str | None
    last_run_at: datetime | None
    last_status: LastStatus
    error_code: str | None


class ItemsQuery(ItemFilters):
    """The query string of `GET /api/radar/items`."""

    sort: Sort = "recent"
    cursor: str | None = None


def _not_nullable(schema: dict[str, Any]) -> None:
    """Show `state` as the closed list: it may be left out but `null` is rejected."""
    schema.update(next(branch for branch in schema.pop("anyOf") if branch.get("type") != "null"))


class RadarItemUpdate(BaseModel):
    """`state`, `note` or both. An empty or `null` note erases it."""

    model_config = ConfigDict(extra="forbid")

    state: ItemState | None = Field(default=None, json_schema_extra=_not_nullable)
    note: Annotated[str | None, Field(max_length=NOTE_MAX_LENGTH)] = None

    @model_validator(mode="after")
    def _check_what_changes(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("state or note is required")
        if "state" in self.model_fields_set and self.state is None:
            raise ValueError("state cannot be null")
        return self

    def changes(self) -> ItemChanges:
        changes: ItemChanges = {}
        if self.state is not None:
            changes["state"] = self.state
        if "note" in self.model_fields_set:
            changes["note"] = self.note or None
        return changes


_HIDDEN_CONTROLS = frozenset(
    chr(code) for code in (*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x2028, 0x2029)
)


def _is_control(char: str) -> bool:
    return unicodedata.category(char) == "Cc" or char in _HIDDEN_CONTROLS


def _check_manual_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or not is_http_url(url):
        raise ValueError("url must be an absolute https URL with a host and no credentials")
    # A backslash is a slash for browsers but a different URL for `normalize_url`. Rejects C0/C1
    # controls, bidi embedding/override/isolate characters and line/paragraph separators;
    # other characters (emoji, NBSP) are kept as written.
    if "\\" in url or any(_is_control(ch) for ch in url):
        raise ValueError("url has a backslash or a control character")
    try:
        _HTTP_URL.validate_python(url)  # the host and the port, checked as a browser would
    except ValidationError:
        raise ValueError("url is not valid") from None
    normalize_url(url)  # also raises ValueError, which becomes a 422
    return url


class ManualCapture(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: Annotated[str, StringConstraints(strip_whitespace=True), AfterValidator(_check_manual_url)]
    platform: ManualPlatform
    note: Annotated[str | None, Field(max_length=NOTE_MAX_LENGTH)] = None


ERRORS: dict[int | str, dict[str, object]] = {422: {"model": ErrorResponse}}
ITEM_ERRORS: dict[int | str, dict[str, object]] = {404: {"model": ErrorResponse}, **ERRORS}


def _to_radar_item(item: CapturedItem, judgment: ItemJudgment | None) -> RadarItem:
    # `RadarItem` lists every field that leaves the API: the rest of the row, such as
    # `url_normalized`, stays inside. The CHECK constraints of the table keep the closed
    # lists valid.
    metrics = Metrics(
        views=item.views, likes=item.likes, comments=item.comments, read_at=item.metrics_read_at
    )
    # The judgment of relevance is stored apart from the item: without one, the three fields
    # are null.
    judged: dict[str, str | float | None] = {
        "priority_reason": judgment.reason if judgment else None,
        "relevance": judgment.relevance if judgment else None,
        "pillar": judgment.pillar if judgment else None,
    }
    return RadarItem.model_validate({**item.model_dump(), **judged, "metrics": metrics})


def _to_radar_items(session: Session, items: Sequence[CapturedItem]) -> list[RadarItem]:
    """One query for the judgments of all the items, not one per item."""
    judgments = latest_judgments(session, [item.id for item in items])
    return [_to_radar_item(item, judgments.get(item.id)) for item in items]


def _sources_path(request: Request) -> Path | None:
    path: Path | None = request.app.state.radar_sources_path
    return path


@router.get("/items", response_model=RadarItemPage, responses=ERRORS)
def get_items(query: Annotated[ItemsQuery, Query()], session: SessionDep) -> RadarItemPage:
    try:
        page = list_items(session, query, query.sort, query.cursor)
    except InvalidCursorError:
        raise RequestValidationError([]) from None
    return RadarItemPage(
        items=_to_radar_items(session, page.items),
        next_cursor=page.next_cursor,
        total=page.total,
    )


@router.get("/items/{item_id}", response_model=RadarItem, responses=ITEM_ERRORS)
def get_one_item(
    item_id: Annotated[str, PathParam(pattern=ITEM_ID_PATTERN)], session: SessionDep
) -> RadarItem:
    item = get_item(session, item_id)
    if item is None:
        raise HTTPException(status_code=404)
    return _to_radar_items(session, [item])[0]


@router.patch("/items/{item_id}", response_model=RadarItem, responses=ITEM_ERRORS)
def patch_item(item_id: str, update: RadarItemUpdate, session: SessionDep) -> RadarItem:
    item = update_item(session, item_id, update.changes(), datetime.now(UTC))
    if item is None:
        raise HTTPException(status_code=404)
    return _to_radar_items(session, [item])[0]


@router.post(
    "/items",
    status_code=201,
    response_model=RadarItem,
    responses={409: {"model": DuplicateError}, **ERRORS},
)
def post_item(capture: ManualCapture, session: SessionDep) -> RadarItem | JSONResponse:
    try:
        item = create_manual(
            session, capture.url, capture.platform, capture.note or None, datetime.now(UTC)
        )
    except DuplicateItemError as duplicate:
        return JSONResponse(
            {"error_code": DUPLICATE, "existing_id": duplicate.existing_id}, status_code=409
        )
    return _to_radar_items(session, [item])[0]


@router.get(
    "/sources",
    response_model=list[RadarSource],
    responses={503: {"model": SourcesUnavailable}},
)
def get_sources(
    session: SessionDep, sources_path: Annotated[Path | None, Depends(_sources_path)]
) -> list[RadarSource] | JSONResponse:
    try:
        sources = load_sources(sources_path)
    except SourcesError as error:
        # BR-SEC-006: log only the code, never the path or the content of the file.
        logger.error("radar_sources_failed error_code=%s", error.error_code)
        return JSONResponse({"error_code": error.error_code}, status_code=503)
    radar_sources = []
    for source in sources:
        capture = last_capture(session, source)
        radar_sources.append(
            RadarSource(
                id=source.id,
                name=source.name,
                kind=source.kind,
                market=source.market,
                platform=source.platform,
                account=source.account,
                last_run_at=capture.last_run_at,
                last_status=capture.last_status,
                error_code=capture.error_code,
            )
        )
    return radar_sources


class StateCounts(BaseModel):
    unreviewed: int
    idea: int
    discarded: int


class LatestIdea(BaseModel):
    id: str
    title: str | None
    note: str | None


class FailingSource(BaseModel):
    id: str
    name: str
    error_code: str | None
    last_run_at: datetime | None


class SourcesSummary(BaseModel):
    """`status` is `ok` unless the sources file cannot be used; then `failing` is empty."""

    status: Literal["ok", "sources_missing", "sources_invalid"]
    error_count: int
    failing: list[FailingSource]


class RadarSummary(BaseModel):
    counts: StateCounts
    unreviewed_today: int
    hits_last_7_days: int
    latest_idea: LatestIdea | None
    top_hits: list[RadarItem]
    sources: SourcesSummary


def get_now() -> datetime:
    """The current time. A dependency so the tests can set the clock."""
    return datetime.now(UTC)


def _timezone(request: Request) -> ZoneInfo:
    return ZoneInfo(request.app.state.timezone)


@router.get("/summary", response_model=RadarSummary)
def get_summary(
    session: SessionDep,
    sources_path: Annotated[Path | None, Depends(_sources_path)],
    now: Annotated[datetime, Depends(get_now)],
    tz: Annotated[ZoneInfo, Depends(_timezone)],
) -> RadarSummary:
    status: Literal["ok", "sources_missing", "sources_invalid"] = "ok"
    try:
        sources = load_sources(sources_path)
    except SourcesError as error:
        # BR-SEC-006: log only the code, never the path or the content of the file.
        logger.error("radar_sources_failed error_code=%s", error.error_code)
        status = "sources_missing" if error.error_code == SOURCES_MISSING else "sources_invalid"
        sources = []
    summary = build_summary(session, sources, now, tz)
    idea = summary.latest_idea
    return RadarSummary(
        counts=StateCounts(**summary.count_by_state),
        unreviewed_today=summary.unreviewed_today,
        hits_last_7_days=summary.hits_last_7_days,
        latest_idea=None
        if idea is None
        else LatestIdea(id=idea.id, title=idea.title, note=idea.note),
        top_hits=_to_radar_items(session, summary.top_hits),
        sources=SourcesSummary(
            status=status,
            error_count=len(summary.failing_sources),
            failing=[
                FailingSource(
                    id=failure.id,
                    name=failure.name,
                    error_code=failure.error_code,
                    last_run_at=failure.last_run_at,
                )
                for failure in summary.failing_sources
            ],
        ),
    )
