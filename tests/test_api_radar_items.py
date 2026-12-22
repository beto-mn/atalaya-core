import base64
import json
import socket
import uuid
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from conftest import DASHBOARD_URL, ClientFactory
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event
from sqlmodel import Session

from atalaya_core.config import Settings
from atalaya_core.main import create_app
from atalaya_core.radar.models import CapturedItem

ITEMS = "/api/radar/items"
WRITE = {"Origin": DASHBOARD_URL}
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
PAGE_SIZE = 50
VALIDATION_ERROR = {"error_code": "validation_error"}

ITEM_KEYS = {
    "id",
    "source_id",
    "platform",
    "market",
    "account",
    "url",
    "title",
    "excerpt",
    "format",
    "approx_traffic",
    "duration_s",
    "language",
    "published_at",
    "captured_at",
    "metrics",
    "outlier_ratio",
    "priority_score",
    "priority_status",
    "priority_reason",
    "relevance",
    "pillar",
    "origin",
    "note",
    "state",
}


def make_item(name: str, **overrides: Any) -> CapturedItem:
    """An item from an invented blog. Its id is its name, so tests control the id order."""
    fields: dict[str, Any] = {
        "id": name,
        "source_id": "src_example_blog",
        "platform": "web",
        "market": "us",
        "account": "example-blog",
        "url": f"https://blog.example.com/posts/{name}",
        "url_normalized": f"https://blog.example.com/posts/{name}",
        "captured_at": NOW,
        "origin": "auto",
    }
    fields.update(overrides)
    return CapturedItem(**fields)


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
def api(app: FastAPI, make_client: ClientFactory) -> TestClient:
    return make_client(app)


@pytest.fixture
def seed(app: FastAPI, api: TestClient) -> Callable[..., None]:
    """Insert items into the database of the app. Needs `api`: its start runs the migrations."""

    def _seed(*items: CapturedItem) -> None:
        # The tests read the items they seeded afterwards, so they must stay loaded.
        with Session(app.state.engine, expire_on_commit=False) as session:
            session.add_all(items)
            session.commit()

    return _seed


@pytest.fixture
def stored(app: FastAPI, api: TestClient) -> Callable[[str], CapturedItem]:
    def _stored(item_id: str) -> CapturedItem:
        with Session(app.state.engine) as session:
            item = session.get(CapturedItem, item_id)
            assert item is not None
            return item

    return _stored


def ids(response_json: dict[str, Any]) -> list[str]:
    return [item["id"] for item in response_json["items"]]


def walk(api: TestClient, **params: str) -> list[dict[str, Any]]:
    """Follow `next_cursor` until the last page. Returns every page."""
    pages: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(20):
        query = {**params, **({"cursor": cursor} if cursor else {})}
        response = api.get(ITEMS, params=query)
        assert response.status_code == 200
        pages.append(response.json())
        cursor = pages[-1]["next_cursor"]
        if cursor is None:
            return pages
    raise AssertionError("the cursor never ended")


def cursor_of(payload: Any) -> str:
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()


# --- GET /api/radar/items: shape -------------------------------------------------------


def test_an_empty_radar_gives_an_empty_page(api: TestClient) -> None:
    response = api.get(ITEMS)

    assert response.status_code == 200
    assert response.json() == {"items": [], "next_cursor": None, "total": 0}


def test_an_item_carries_exactly_the_fields_of_the_contract(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(
        make_item(
            "one",
            title="Invented title",
            excerpt="Invented excerpt",
            format="long_video",
            duration_s=600,
            language="en",
            published_at=datetime(2026, 12, 15, 8, 30, tzinfo=UTC),
            views=1200,
            likes=80,
            comments=9,
            metrics_read_at=NOW,
            outlier_ratio=4.5,
            note="keep",
            state="idea",
            state_changed_at=NOW,
            expires_at=NOW,
        )
    )

    item = api.get(ITEMS).json()["items"][0]

    assert set(item) == ITEM_KEYS
    assert item == {
        "id": "one",
        "source_id": "src_example_blog",
        "platform": "web",
        "market": "us",
        "account": "example-blog",
        "url": "https://blog.example.com/posts/one",
        "title": "Invented title",
        "excerpt": "Invented excerpt",
        "format": "long_video",
        "approx_traffic": None,
        "duration_s": 600,
        "language": "en",
        "published_at": "2026-12-15T08:30:00Z",
        "captured_at": "2026-12-16T12:00:00Z",
        "metrics": {"views": 1200, "likes": 80, "comments": 9, "read_at": "2026-12-16T12:00:00Z"},
        "outlier_ratio": 4.5,
        "priority_score": None,
        "priority_status": "pending_judgment",
        "priority_reason": None,
        "relevance": None,
        "pillar": None,
        "origin": "auto",
        "note": "keep",
        "state": "idea",
    }


def test_an_item_without_data_has_nulls_and_an_empty_metrics_object(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(make_item("bare", market=None, account=None))

    item = api.get(ITEMS).json()["items"][0]

    assert item["metrics"] == {"views": None, "likes": None, "comments": None, "read_at": None}
    assert item["outlier_ratio"] is None
    assert item["published_at"] is None
    assert item["state"] == "unreviewed"
    assert item["market"] is None
    assert item["account"] is None


def test_a_trend_item_has_its_approximate_traffic(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(
        make_item(
            "trend",
            platform="google_trends",
            account=None,
            format="trend",
            approx_traffic="500+",
        ),
        make_item("blog"),
    )

    items = {item["id"]: item for item in api.get(ITEMS).json()["items"]}

    assert items["trend"]["approx_traffic"] == "500+"
    assert items["blog"]["approx_traffic"] is None


# --- GET /api/radar/items: filters -----------------------------------------------------


@pytest.fixture
def varied(seed: Callable[..., None]) -> None:
    seed(
        make_item("us_blog", market="us"),
        make_item("mx_blog", market="mx", account="example-newsletter"),
        make_item(
            "yt_short",
            platform="youtube",
            market="cn",
            account="example-channel",
            format="short",
            outlier_ratio=3.0,
        ),
        make_item("yt_long", platform="youtube", account="example-channel", format="long_video"),
        make_item(
            "trend",
            platform="google_trends",
            market="mx",
            account=None,
            format="trend",
            approx_traffic="1K+",
        ),
        make_item(
            "manual",
            source_id="manual",
            platform="tiktok",
            market=None,
            account=None,
            origin="manual",
        ),
        make_item("idea", state="idea"),
        make_item("discarded", state="discarded"),
    )


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"market": "mx"}, {"mx_blog", "trend"}),
        ({"market": "cn"}, {"yt_short"}),
        ({"platform": "youtube"}, {"yt_short", "yt_long"}),
        ({"platform": "tiktok"}, {"manual"}),
        ({"account": "example-channel"}, {"yt_short", "yt_long"}),
        ({"account": "example-newsletter"}, {"mx_blog"}),
        ({"account": "nobody"}, set()),
        ({"format": "trend"}, {"trend"}),
        ({"format": "short"}, {"yt_short"}),
        ({"state": "idea"}, {"idea"}),
        ({"state": "discarded"}, {"discarded"}),
        (
            {"state": "unreviewed"},
            {"us_blog", "mx_blog", "yt_short", "yt_long", "trend", "manual"},
        ),
        ({"market": "us", "platform": "youtube"}, {"yt_long"}),
        ({"market": "us", "platform": "youtube", "format": "short"}, set()),
    ],
)
@pytest.mark.usefixtures("varied")
def test_each_filter_keeps_only_the_items_that_match(
    api: TestClient, params: dict[str, str], expected: set[str]
) -> None:
    body = api.get(ITEMS, params=params).json()

    assert set(ids(body)) == expected
    assert body["total"] == len(expected)


@pytest.mark.usefixtures("varied")
def test_without_filters_every_item_is_listed(api: TestClient) -> None:
    body = api.get(ITEMS).json()

    assert body["total"] == 8
    assert len(body["items"]) == 8


def test_since_keeps_items_from_that_moment_on_using_the_publication_or_the_capture_date(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(
        # Published long ago, captured today: its date is the publication date.
        make_item("old_published", published_at=NOW - timedelta(days=30), captured_at=NOW),
        make_item("recent_published", published_at=NOW - timedelta(days=1), captured_at=NOW),
        # No publication date: the capture date counts.
        make_item("captured_only", published_at=None, captured_at=NOW - timedelta(days=2)),
        make_item("captured_old", published_at=None, captured_at=NOW - timedelta(days=20)),
    )

    since = (NOW - timedelta(days=5)).isoformat()
    body = api.get(ITEMS, params={"since": since}).json()

    assert set(ids(body)) == {"recent_published", "captured_only"}
    assert body["total"] == 2


def test_since_is_inclusive(api: TestClient, seed: Callable[..., None]) -> None:
    seed(
        make_item("on_the_limit", published_at=NOW),
        make_item("just_before", published_at=NOW - timedelta(microseconds=1)),
    )

    body = api.get(ITEMS, params={"since": NOW.isoformat()}).json()

    assert ids(body) == ["on_the_limit"]


@pytest.mark.parametrize(
    "since",
    ["2026-12-16T07:00:00-05:00", "2026-12-16T12:00:00Z", "2026-12-16T13:30:00+01:30"],
)
def test_since_accepts_any_offset_and_compares_in_utc(
    api: TestClient, seed: Callable[..., None], since: str
) -> None:
    # All three values are 12:00 UTC.
    seed(
        make_item("at_noon", published_at=NOW),
        make_item("before", published_at=NOW - timedelta(minutes=1)),
    )

    assert ids(api.get(ITEMS, params={"since": since}).json()) == ["at_noon"]


@pytest.mark.parametrize(
    "since",
    [
        "2026-12-16T12:00:00",
        "2026-12-16",
        "yesterday",
        "",
        # Numbers are not dates: pydantic would read them as Unix timestamps.
        "1765886400",
        "-1",
        "1765886400.5",
        # Valid dates that fall outside the range of UTC when converted.
        "0001-01-01T00:00:00+05:00",
        "9999-12-31T23:59:59-05:00",
    ],
)
def test_since_without_a_timezone_or_not_a_date_is_a_validation_error(
    api: TestClient, since: str
) -> None:
    response = api.get(ITEMS, params={"since": since})

    assert response.status_code == 422
    assert response.json() == VALIDATION_ERROR


def test_hits_only_keeps_items_at_or_over_the_threshold(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(
        make_item("hit", outlier_ratio=4.4),
        make_item("on_the_threshold", outlier_ratio=3.0),
        make_item("miss", outlier_ratio=2.9),
        make_item("no_data", outlier_ratio=None),
    )

    body = api.get(ITEMS, params={"hits_only": "true"}).json()

    assert set(ids(body)) == {"hit", "on_the_threshold"}
    assert body["total"] == 2


def test_hits_only_false_keeps_every_item(api: TestClient, seed: Callable[..., None]) -> None:
    seed(make_item("hit", outlier_ratio=4.4), make_item("no_data"))

    assert api.get(ITEMS, params={"hits_only": "false"}).json()["total"] == 2


@pytest.mark.parametrize(
    "params",
    [
        {"market": "jp"},
        {"platform": "myspace"},
        {"format": "story"},
        {"state": "approved"},
        {"sort": "popular"},
        {"hits_only": "maybe"},
    ],
)
def test_a_value_outside_a_closed_list_is_a_validation_error(
    api: TestClient, params: dict[str, str]
) -> None:
    response = api.get(ITEMS, params=params)

    assert response.status_code == 422
    assert response.json() == VALIDATION_ERROR


# --- GET /api/radar/items: order -------------------------------------------------------


def test_recent_is_the_default_and_orders_by_the_date_of_the_item_then_id(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(
        make_item("a_old", published_at=NOW - timedelta(days=3)),
        make_item("b_tie", published_at=NOW - timedelta(days=1)),
        make_item("c_tie", published_at=NOW - timedelta(days=1)),
        # Not published: it sorts by its capture date.
        make_item("d_captured", published_at=None, captured_at=NOW - timedelta(days=2)),
        make_item("e_newest", published_at=NOW),
    )

    default = ids(api.get(ITEMS).json())
    explicit = ids(api.get(ITEMS, params={"sort": "recent"}).json())

    assert default == explicit == ["e_newest", "c_tie", "b_tie", "d_captured", "a_old"]


def test_hits_orders_by_ratio_with_the_items_without_one_last(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(
        make_item("low", outlier_ratio=1.2, published_at=NOW),
        make_item("top", outlier_ratio=9.9, published_at=NOW - timedelta(days=9)),
        make_item("mid_new", outlier_ratio=4.0, published_at=NOW),
        make_item("mid_old", outlier_ratio=4.0, published_at=NOW - timedelta(days=1)),
        make_item("zero", outlier_ratio=0.0, published_at=NOW),
        make_item("none_new", outlier_ratio=None, published_at=NOW),
        make_item("none_old", outlier_ratio=None, published_at=NOW - timedelta(days=1)),
    )

    body = api.get(ITEMS, params={"sort": "hits"}).json()

    assert ids(body) == [
        "top",
        "mid_new",
        "mid_old",
        "low",
        "zero",
        "none_new",
        "none_old",
    ]


# --- GET /api/radar/items: pagination --------------------------------------------------


def bulk_items(count: int) -> list[CapturedItem]:
    """Items with repeated dates and ratios, so the tie-breaks decide the order."""
    return [
        make_item(
            f"item{n:03d}",
            published_at=None if n % 7 == 0 else NOW - timedelta(hours=n % 9),
            captured_at=NOW - timedelta(hours=n % 5),
            outlier_ratio=None if n % 4 == 0 else float(n % 6),
            market="us" if n % 2 == 0 else "mx",
            state="idea" if n % 10 == 0 else "unreviewed",
        )
        for n in range(count)
    ]


def expected_order(items: Iterable[CapturedItem], sort: str) -> list[str]:
    def date_of(item: CapturedItem) -> datetime:
        return item.published_at or item.captured_at

    ordered = sorted(items, key=lambda item: (date_of(item), item.id), reverse=True)
    if sort == "hits":
        ordered.sort(key=lambda item: (item.outlier_ratio is None, -(item.outlier_ratio or 0.0)))
    return [item.id for item in ordered]


@pytest.mark.parametrize("sort", ["recent", "hits"])
def test_a_page_has_fifty_items_and_the_walk_covers_every_item_once_in_order(
    api: TestClient, seed: Callable[..., None], sort: str
) -> None:
    items = bulk_items(2 * PAGE_SIZE + 20)
    seed(*items)

    pages = walk(api, sort=sort)

    assert [len(page["items"]) for page in pages] == [50, 50, 20]
    assert [page["next_cursor"] is None for page in pages] == [False, False, True]
    walked = [item_id for page in pages for item_id in ids(page)]
    assert len(walked) == len(set(walked))
    assert walked == expected_order(items, sort)


def tied_ratio_items() -> list[CapturedItem]:
    """120 items share the ratio 4.0, with repeated and different dates, so the page cuts of
    `sort=hits` fall inside that group. Around it: better, worse and missing ratios."""
    tied = [
        make_item(
            f"tied{n:03d}",
            outlier_ratio=4.0,
            published_at=None if n % 5 == 0 else NOW - timedelta(hours=n % 7),
            captured_at=NOW - timedelta(hours=n % 3),
        )
        for n in range(120)
    ]
    around = [
        *(make_item(f"best{n}", outlier_ratio=5.0) for n in range(3)),
        *(make_item(f"low{n}", outlier_ratio=1.0) for n in range(3)),
        *(make_item(f"none{n}", outlier_ratio=None) for n in range(3)),
    ]
    return [*tied, *around]


@pytest.mark.parametrize("hits_only", ["false", "true"])
def test_the_hits_walk_cuts_pages_inside_a_group_with_the_same_ratio(
    api: TestClient, seed: Callable[..., None], hits_only: str
) -> None:
    items = tied_ratio_items()
    seed(*items)
    wanted = [item for item in items if hits_only == "false" or (item.outlier_ratio or 0) >= 3.0]

    pages = walk(api, sort="hits", hits_only=hits_only)

    walked = [item_id for page in pages for item_id in ids(page)]
    assert walked == expected_order(wanted, "hits")
    assert len(walked) == len(set(walked))
    # The first two cuts (after 50 and after 100 items) are inside the group of 4.0.
    assert {item["outlier_ratio"] for item in pages[0]["items"][-2:]} == {4.0}
    assert {item["outlier_ratio"] for item in pages[1]["items"][-2:]} == {4.0}


def test_exactly_one_page_of_items_has_no_next_cursor(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(*bulk_items(PAGE_SIZE))

    body = api.get(ITEMS).json()

    assert len(body["items"]) == PAGE_SIZE
    assert body["next_cursor"] is None


@pytest.mark.parametrize("sort", ["recent", "hits"])
def test_the_walk_with_filters_follows_the_filtered_order(
    api: TestClient, seed: Callable[..., None], sort: str
) -> None:
    items = bulk_items(2 * PAGE_SIZE + 20)
    seed(*items)
    wanted = [item for item in items if item.market == "us"]

    pages = walk(api, sort=sort, market="us")

    assert [item_id for page in pages for item_id in ids(page)] == expected_order(wanted, sort)


@pytest.mark.parametrize("sort", ["recent", "hits"])
def test_total_counts_the_filtered_items_in_every_page_and_ignores_the_cursor(
    api: TestClient, seed: Callable[..., None], sort: str
) -> None:
    items = bulk_items(2 * PAGE_SIZE + 20)
    seed(*items)

    unfiltered = walk(api, sort=sort)
    filtered = walk(api, sort=sort, market="us")
    hits = walk(api, sort=sort, hits_only="true")

    assert {page["total"] for page in unfiltered} == {len(items)}
    assert {page["total"] for page in filtered} == {
        len([item for item in items if item.market == "us"])
    }
    assert {page["total"] for page in hits} == {
        len([item for item in items if (item.outlier_ratio or 0) >= 3.0])
    }


@pytest.mark.parametrize("sort", ["recent", "hits"])
def test_items_added_between_pages_do_not_repeat_or_skip_items(
    api: TestClient, seed: Callable[..., None], sort: str
) -> None:
    original = bulk_items(2 * PAGE_SIZE)
    seed(*original)
    first = api.get(ITEMS, params={"sort": sort}).json()
    # The newest and best item ever, which sorts before the cursor, and a very old one with
    # a low ratio, which sorts after it (on a later page, or on this one).
    added = [
        make_item("brand_new", published_at=NOW + timedelta(days=1), outlier_ratio=99.0),
        make_item("ancient", published_at=NOW - timedelta(days=900), outlier_ratio=0.1),
    ]
    seed(*added)

    second = api.get(ITEMS, params={"sort": sort, "cursor": first["next_cursor"]}).json()

    assert ids(first) == expected_order(original, sort)[:PAGE_SIZE]
    full = expected_order([*original, *added], sort)
    after_first_page = full[full.index(ids(first)[-1]) + 1 :]
    assert ids(second) == after_first_page[:PAGE_SIZE]
    assert "brand_new" not in ids(second)
    assert second["total"] == first["total"] + 2


def test_the_cursor_is_opaque_text_that_can_travel_in_a_url(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(*bulk_items(PAGE_SIZE + 1))

    cursor = api.get(ITEMS).json()["next_cursor"]

    assert isinstance(cursor, str)
    assert cursor.isascii()
    assert not set(cursor) & set("+/ &?#")


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "not a cursor",
        "!!!!",
        base64.urlsafe_b64encode(b"not json").decode(),
        cursor_of({"sort": "recent"}),
        cursor_of({"sort": "recent", "date": "2026-12-16T12:00:00", "id": "x"}),
        cursor_of({"sort": "recent", "date": "yesterday", "id": "x"}),
        cursor_of({"sort": "recent", "date": "2026-12-16T12:00:00Z", "id": "x", "extra": 1}),
        cursor_of({"sort": "popular", "date": "2026-12-16T12:00:00Z", "id": "x"}),
        cursor_of({"sort": "recent", "date": "2026-12-16T12:00:00Z", "id": 7}),
        cursor_of(["recent"]),
        cursor_of({"sort": "recent", "date": 1765886400, "id": "x"}),
        cursor_of({"sort": "recent", "date": "0001-01-01T00:00:00+05:00", "id": "x"}),
        cursor_of({"sort": "recent", "date": "9999-12-31T23:59:59-05:00", "id": "x"}),
    ],
)
def test_a_corrupt_cursor_is_a_validation_error(
    api: TestClient, seed: Callable[..., None], cursor: str
) -> None:
    seed(make_item("one"))

    response = api.get(ITEMS, params={"cursor": cursor})

    assert response.status_code == 422
    assert response.json() == VALIDATION_ERROR


@pytest.mark.parametrize(("made_for", "used_with"), [("recent", "hits"), ("hits", "recent")])
def test_a_cursor_cannot_be_used_with_another_order(
    api: TestClient, seed: Callable[..., None], made_for: str, used_with: str
) -> None:
    seed(*bulk_items(PAGE_SIZE + 1))
    cursor = api.get(ITEMS, params={"sort": made_for}).json()["next_cursor"]

    response = api.get(ITEMS, params={"sort": used_with, "cursor": cursor})

    assert response.status_code == 422
    assert response.json() == VALIDATION_ERROR


def test_the_recent_listing_uses_the_index_of_the_date_of_the_item(
    app: FastAPI, api: TestClient, seed: Callable[..., None]
) -> None:
    seed(*bulk_items(PAGE_SIZE + 1))
    cursor = api.get(ITEMS).json()["next_cursor"]
    engine: Engine = app.state.engine
    statements: list[tuple[str, Any]] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _record(_conn: Any, _cursor: Any, statement: str, parameters: Any, *_: Any) -> None:
        statements.append((statement, parameters))

    since = (NOW - timedelta(days=1)).isoformat()
    api.get(ITEMS, params={"cursor": cursor, "since": since})

    # The query of the judgments also has an ORDER BY, inside its window.
    listing = [
        (sql, params)
        for sql, params in statements
        if "ORDER BY" in sql and "item_judgment" not in sql
    ]
    assert len(listing) == 1
    sql, params = listing[0]
    with engine.connect() as connection:
        plan = " ".join(
            str(row[3]) for row in connection.exec_driver_sql(f"EXPLAIN QUERY PLAN {sql}", params)
        )
    assert "ix_captured_item_recent_id" in plan
    # The page takes the rows after the cursor and the limit of 50, no more.
    assert "USE TEMP B-TREE" not in plan


# --- PATCH /api/radar/items/{id} -------------------------------------------------------


def patch(api: TestClient, item_id: str, body: Any, headers: dict[str, str] = WRITE) -> Any:
    return api.patch(f"{ITEMS}/{item_id}", json=body, headers=headers)


def test_a_state_goes_round_trip_between_all_three_states(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(make_item("one"))

    for state in ["idea", "discarded", "idea", "unreviewed", "discarded", "unreviewed"]:
        response = patch(api, "one", {"state": state})

        assert response.status_code == 200
        assert response.json()["state"] == state
        assert api.get(ITEMS, params={"state": state}).json()["total"] == 1


def test_a_state_change_returns_the_updated_item_and_sets_its_change_date(
    api: TestClient, seed: Callable[..., None], stored: Callable[[str], CapturedItem]
) -> None:
    seed(make_item("one", title="Invented title"))
    before = datetime.now(UTC)

    response = patch(api, "one", {"state": "idea"})

    assert set(response.json()) == ITEM_KEYS
    assert response.json()["title"] == "Invented title"
    changed_at = stored("one").state_changed_at
    assert changed_at is not None
    assert before <= changed_at <= datetime.now(UTC)


def test_setting_the_state_the_item_already_has_does_not_move_the_change_date(
    api: TestClient, seed: Callable[..., None], stored: Callable[[str], CapturedItem]
) -> None:
    seed(make_item("one", state="idea", state_changed_at=NOW))

    patch(api, "one", {"state": "idea"})
    patch(api, "one", {"note": "only the note"})

    assert stored("one").state_changed_at == NOW


def test_a_state_change_works_on_an_item_whose_source_fields_were_erased(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(make_item("erased", title=None, excerpt=None, format=None, published_at=None))

    response = patch(api, "erased", {"state": "discarded"})

    assert response.status_code == 200
    assert response.json()["state"] == "discarded"


def test_a_note_can_be_set_with_the_state_edited_and_erased_on_any_item(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(make_item("auto_item"), make_item("manual_item", origin="manual", source_id="manual"))

    for item_id in ("auto_item", "manual_item"):
        saved = patch(api, item_id, {"state": "idea", "note": "angle to try"}).json()
        edited = patch(api, item_id, {"note": "better angle"}).json()
        erased = patch(api, item_id, {"note": None}).json()

        assert (saved["state"], saved["note"]) == ("idea", "angle to try")
        assert (edited["state"], edited["note"]) == ("idea", "better angle")
        assert (erased["state"], erased["note"]) == ("idea", None)


def test_an_empty_note_erases_it(api: TestClient, seed: Callable[..., None]) -> None:
    seed(make_item("one", note="old"))

    response = patch(api, "one", {"note": ""})

    assert response.status_code == 200
    assert response.json()["note"] is None


def test_a_missing_note_leaves_it_as_it_is(api: TestClient, seed: Callable[..., None]) -> None:
    seed(make_item("one", note="keep me"))

    response = patch(api, "one", {"state": "discarded"})

    assert response.json()["note"] == "keep me"


def test_a_missing_state_leaves_it_as_it_is(api: TestClient, seed: Callable[..., None]) -> None:
    seed(make_item("one", state="idea"))

    response = patch(api, "one", {"note": "x"})

    assert response.json()["state"] == "idea"


def test_a_note_can_have_up_to_2000_characters(api: TestClient, seed: Callable[..., None]) -> None:
    seed(make_item("one"))

    ok = patch(api, "one", {"note": "n" * 2000})
    too_long = patch(api, "one", {"note": "n" * 2001})

    assert ok.status_code == 200
    assert len(ok.json()["note"]) == 2000
    assert too_long.status_code == 422
    assert too_long.json() == VALIDATION_ERROR


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"state": None},
        {"state": None, "note": "kept out"},
        {"state": "approved"},
        {"state": 3},
        {"note": 3},
        {"title": "Not editable"},
        {"state": "idea", "outlier_ratio": 9.0},
        [],
        "idea",
    ],
)
def test_an_invalid_body_is_a_validation_error_and_changes_nothing(
    api: TestClient,
    seed: Callable[..., None],
    stored: Callable[[str], CapturedItem],
    body: Any,
) -> None:
    seed(make_item("one", note="keep", title="Invented title"))

    response = patch(api, "one", body)

    assert response.status_code == 422
    assert response.json() == VALIDATION_ERROR
    after = stored("one")
    assert (after.state, after.note, after.title) == ("unreviewed", "keep", "Invented title")


def test_a_missing_body_is_a_validation_error(api: TestClient, seed: Callable[..., None]) -> None:
    seed(make_item("one"))

    response = api.patch(f"{ITEMS}/one", headers=WRITE)

    assert response.status_code == 422
    assert response.json() == VALIDATION_ERROR


def test_an_unknown_id_is_a_404_with_an_error_code(api: TestClient) -> None:
    response = patch(api, "missing", {"state": "idea"})

    assert response.status_code == 404
    assert response.json() == {"error_code": "not_found"}


# --- GET /api/radar/items/{id} ---------------------------------------------------------


def real_id() -> str:
    """An id as `CapturedItem` generates it."""
    return uuid.uuid4().hex


def one_item(api: TestClient, item_id: str) -> Any:
    return api.get(f"{ITEMS}/{item_id}")


@pytest.mark.parametrize("state", ["unreviewed", "idea", "discarded"])
def test_an_item_in_any_state_is_returned_as_it_is_in_the_list(
    api: TestClient, seed: Callable[..., None], state: str
) -> None:
    item_id = real_id()
    seed(
        make_item(
            item_id,
            state=state,
            outlier_ratio=4.5,
            priority_score=0.75,
            priority_status="ok",
            note="keep",
        ),
        make_item(real_id()),
    )

    response = one_item(api, item_id)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == ITEM_KEYS
    assert body["state"] == state
    assert body["priority_score"] == 0.75
    assert body["priority_status"] == "ok"
    listed = [item for item in api.get(ITEMS).json()["items"] if item["id"] == item_id]
    assert listed == [body]


def test_a_well_formed_id_that_does_not_exist_is_a_404_with_an_error_code(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(make_item(real_id()))

    response = one_item(api, real_id())

    assert response.status_code == 404
    assert response.json() == {"error_code": "not_found"}


@pytest.mark.parametrize(
    "item_id",
    [
        "a" * 31,
        "a" * 33,
        "not-an-id",
        "g" * 32,
        "A" * 32,
        "a" * 32 + "%0A",
        " " + "a" * 32,
    ],
)
def test_an_id_that_is_not_32_lowercase_hex_characters_is_a_validation_error(
    api: TestClient, item_id: str
) -> None:
    response = one_item(api, item_id)

    assert response.status_code == 422
    assert response.json() == VALIDATION_ERROR


def test_a_read_of_one_item_does_not_need_an_origin(
    api: TestClient, seed: Callable[..., None]
) -> None:
    item_id = real_id()
    seed(make_item(item_id))

    assert one_item(api, item_id).status_code == 200


def test_a_read_of_one_item_from_a_network_or_a_host_not_allowed_is_rejected(
    app: FastAPI, make_client: ClientFactory
) -> None:
    path = f"{ITEMS}/{real_id()}"
    other_network = make_client(app, source="192.168.1.20")
    other_host = make_client(app, headers={"Host": "evil.example"})

    network_response = other_network.get(path)
    host_response = other_host.get(path)

    assert network_response.status_code == 403
    assert network_response.json() == {"error_code": "network_not_allowed"}
    assert host_response.status_code == 403
    assert host_response.json() == {"error_code": "host_not_allowed"}


# --- POST /api/radar/items -------------------------------------------------------------


def post(api: TestClient, body: Any, headers: dict[str, str] = WRITE) -> Any:
    return api.post(ITEMS, json=body, headers=headers)


def test_a_manual_capture_stores_the_link_with_its_platform_and_note(
    api: TestClient, stored: Callable[[str], CapturedItem]
) -> None:
    before = datetime.now(UTC)

    response = post(
        api,
        {"url": "https://www.example.com/p/abc123", "platform": "instagram", "note": "carousel"},
    )

    assert response.status_code == 201
    item = response.json()
    assert set(item) == ITEM_KEYS
    assert item["url"] == "https://www.example.com/p/abc123"
    assert item["platform"] == "instagram"
    assert item["note"] == "carousel"
    assert item["origin"] == "manual"
    assert item["source_id"] == "manual"
    assert item["state"] == "unreviewed"
    for empty in ("market", "account", "title", "excerpt", "format", "approx_traffic"):
        assert item[empty] is None
    assert item["metrics"] == {"views": None, "likes": None, "comments": None, "read_at": None}
    assert item["outlier_ratio"] is None
    assert before <= datetime.fromisoformat(item["captured_at"]) <= datetime.now(UTC)
    assert stored(item["id"]).url_normalized == "https://www.example.com/p/abc123"
    assert api.get(ITEMS).json()["items"][0]["id"] == item["id"]


@pytest.mark.parametrize("platform", ["instagram", "tiktok", "linkedin", "x", "creative_center"])
def test_a_manual_capture_accepts_every_platform_of_the_closed_list(
    api: TestClient, platform: str
) -> None:
    response = post(api, {"url": f"https://www.example.com/{platform}", "platform": platform})

    assert response.status_code == 201
    assert response.json()["platform"] == platform


@pytest.mark.parametrize("note", [None, ""])
def test_a_manual_capture_without_a_note_or_with_an_empty_one_has_no_note(
    api: TestClient, note: str | None
) -> None:
    response = post(api, {"url": "https://www.example.com/p/1", "platform": "x", "note": note})

    assert response.status_code == 201
    assert response.json()["note"] is None


def test_a_manual_capture_may_leave_the_note_out(api: TestClient) -> None:
    response = post(api, {"url": "https://www.example.com/p/2", "platform": "x"})

    assert response.status_code == 201
    assert response.json()["note"] is None


def test_a_manual_capture_trims_the_spaces_around_the_url(api: TestClient) -> None:
    response = post(api, {"url": "  https://www.example.com/p/3\n", "platform": "x"})

    assert response.status_code == 201
    assert response.json()["url"] == "https://www.example.com/p/3"


@pytest.mark.parametrize(
    "variant",
    [
        "https://www.example.com/p/abc123",
        "https://WWW.EXAMPLE.COM/p/abc123/",
        "https://www.example.com:443/p/abc123#comments",
        "https://www.example.com/p/abc123?utm_source=newsletter&utm_medium=email",
    ],
)
def test_a_url_that_normalizes_to_a_stored_one_is_a_duplicate(
    api: TestClient, variant: str
) -> None:
    first = post(
        api, {"url": "https://www.example.com/p/abc123", "platform": "tiktok", "note": "a"}
    )

    response = post(api, {"url": variant, "platform": "linkedin", "note": "b"})

    assert response.status_code == 409
    assert response.json() == {"error_code": "duplicate", "existing_id": first.json()["id"]}
    body = api.get(ITEMS).json()
    assert body["total"] == 1
    assert body["items"][0]["note"] == "a"


def test_a_manual_capture_of_a_url_already_captured_automatically_is_a_duplicate(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(make_item("auto_post", url_normalized="https://blog.example.com/posts/auto_post"))

    response = post(
        api, {"url": "https://blog.example.com/posts/auto_post/?utm_campaign=x", "platform": "x"}
    )

    assert response.status_code == 409
    assert response.json() == {"error_code": "duplicate", "existing_id": "auto_post"}


@pytest.mark.parametrize(
    "body",
    [
        {"url": "http://www.example.com/p/1", "platform": "x"},
        {"url": "ftp://www.example.com/p/1", "platform": "x"},
        {"url": "https://user:secret@www.example.com/p/1", "platform": "x"},
        {"url": "https://user@www.example.com/p/1", "platform": "x"},
        {"url": "https:///p/1", "platform": "x"},
        {"url": "https://", "platform": "x"},
        {"url": "www.example.com/p/1", "platform": "x"},
        {"url": "/p/1", "platform": "x"},
        {"url": "", "platform": "x"},
        {"url": "   ", "platform": "x"},
        {"url": "https://www.example.com:99999/p/1", "platform": "x"},
        {"url": "https://www.example.com:abc/p/1", "platform": "x"},
        {"url": "https://[not-an-ip/p/1", "platform": "x"},
        {"url": "https://:p@www.example.com/p/1", "platform": "x"},
        {"url": "https://@www.example.com/p/1", "platform": "x"},
        {"url": "https://:@www.example.com/p/1", "platform": "x"},
        {"url": "https://exa mple.com/p/1", "platform": "x"},
        {"url": "https://exa\tmple.com/p/1", "platform": "x"},
        {"url": "https://exa\nmple.com/p/1", "platform": "x"},
        {"url": "https://exa\x00mple.com/p/1", "platform": "x"},
        {"url": "https://%20/p/1", "platform": "x"},
        {"url": "https://ex<script>.com/p/1", "platform": "x"},
        {"url": "\x00https://www.example.com/p/1", "platform": "x"},
        {"url": "https://www.example.com/a\nb", "platform": "x"},
        {"url": "https://www.example.com/a\x7fb", "platform": "x"},
        {"url": "https://www.example.com\\foo", "platform": "x"},
        {"url": "https://www.example.com/a\\b", "platform": "x"},
        {"url": "https:www.example.com/p/1", "platform": "x"},
        {"url": None, "platform": "x"},
        {"url": 7, "platform": "x"},
        {"platform": "x"},
        {"url": "https://www.example.com/p/1", "platform": "youtube"},
        {"url": "https://www.example.com/p/1", "platform": "web"},
        {"url": "https://www.example.com/p/1", "platform": "google_trends"},
        {"url": "https://www.example.com/p/1", "platform": "myspace"},
        {"url": "https://www.example.com/p/1", "platform": None},
        {"url": "https://www.example.com/p/1"},
        {"url": "https://www.example.com/p/1", "platform": "x", "note": "n" * 2001},
        {"url": "https://www.example.com/p/1", "platform": "x", "note": 5},
        {"url": "https://www.example.com/p/1", "platform": "x", "state": "idea"},
        {"url": "https://www.example.com/p/1", "platform": "x", "market": "us"},
        {},
        [],
    ],
)
def test_an_invalid_capture_is_a_validation_error_and_stores_nothing(
    api: TestClient, body: Any
) -> None:
    response = post(api, body)

    assert response.status_code == 422
    assert response.json() == VALIDATION_ERROR
    assert api.get(ITEMS).json()["total"] == 0


@pytest.mark.parametrize(
    "path",
    ["/p/\U0001f468\u200d\U0001f469\u200d\U0001f467", "/a\u00a0b"],
    ids=["compound emoji with ZWJ", "no-break space"],
)
def test_a_manual_capture_accepts_an_unencoded_path_with_printable_unicode(
    api: TestClient, stored: Callable[[str], CapturedItem], path: str
) -> None:
    url = f"https://www.example.com{path}"

    response = post(api, {"url": url, "platform": "x"})

    assert response.status_code == 201
    assert response.json()["url"] == url
    assert stored(response.json()["id"]).url_normalized == url


@pytest.mark.parametrize(
    "char",
    ["\t", "\n", "\x00", "\x7f", "\u202e", "\u2066", "\u2028", "\u2029"],
    ids=["tab", "newline", "nul", "del", "U+202E", "U+2066", "U+2028", "U+2029"],
)
@pytest.mark.parametrize(
    "template",
    [
        "https://www.exa{}mple.com/p/1",
        "https://www.example.com/p{}/1",
        "https://www.example.com/p/1?q={}1",
        "https://www.example.com/p/1#a{}b",
    ],
    ids=["host", "path", "query", "fragment"],
)
def test_a_control_character_anywhere_in_the_url_is_a_validation_error(
    api: TestClient, template: str, char: str
) -> None:
    response = post(api, {"url": template.format(char), "platform": "x"})

    assert response.status_code == 422
    assert response.json() == VALIDATION_ERROR
    assert api.get(ITEMS).json()["total"] == 0


def test_a_manual_capture_url_can_have_up_to_2083_characters(api: TestClient) -> None:
    prefix = "https://www.example.com/"

    accepted = post(api, {"url": prefix + "a" * (2083 - len(prefix)), "platform": "x"})
    rejected = post(api, {"url": prefix + "a" * (2084 - len(prefix)), "platform": "x"})

    assert accepted.status_code == 201
    assert rejected.status_code == 422
    assert rejected.json() == VALIDATION_ERROR
    assert api.get(ITEMS).json()["total"] == 1


def test_the_url_limit_of_2083_counts_utf8_bytes_not_characters(api: TestClient) -> None:
    prefix = "https://www.example.com/"
    room = 2083 - len(prefix)  # "é" takes two bytes
    at_limit = prefix + "é" * (room // 2) + "a" * (room % 2)
    over_limit = prefix + "é" * (room // 2 + 1)

    accepted = post(api, {"url": at_limit, "platform": "x"})
    rejected = post(api, {"url": over_limit, "platform": "x"})

    assert (len(at_limit.encode()), len(over_limit.encode())) == (2083, 2084)
    assert len(at_limit) < 2083
    assert accepted.status_code == 201
    assert rejected.status_code == 422
    assert rejected.json() == VALIDATION_ERROR
    assert api.get(ITEMS).json()["total"] == 1


def test_a_manual_capture_accepts_a_note_of_2000_characters(api: TestClient) -> None:
    response = post(
        api, {"url": "https://www.example.com/p/1", "platform": "x", "note": "n" * 2000}
    )

    assert response.status_code == 201


def test_a_manual_capture_downloads_nothing(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_network(*_: object, **__: object) -> None:
        raise AssertionError("the capture tried to resolve a host name")

    monkeypatch.setattr(socket, "getaddrinfo", no_network)

    response = post(api, {"url": "https://www.example.com/p/offline", "platform": "x"})

    assert response.status_code == 201


# --- Origin check on writes (BR-SEC-003) -----------------------------------------------


def test_writes_without_an_origin_are_rejected_and_change_nothing(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(make_item("one"))

    patched = patch(api, "one", {"state": "idea"}, headers={})
    posted = post(api, {"url": "https://www.example.com/p/1", "platform": "x"}, headers={})

    for response in (patched, posted):
        assert response.status_code == 403
        assert response.json() == {"error_code": "origin_not_allowed"}
    body = api.get(ITEMS).json()
    assert body["total"] == 1
    assert body["items"][0]["state"] == "unreviewed"


def test_writes_with_a_foreign_origin_are_rejected_and_change_nothing(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(make_item("one"))
    foreign = {"Origin": "http://evil.example.com"}

    patched = patch(api, "one", {"state": "idea"}, headers=foreign)
    posted = post(api, {"url": "https://www.example.com/p/1", "platform": "x"}, headers=foreign)

    for response in (patched, posted):
        assert response.status_code == 403
        assert response.json() == {"error_code": "origin_not_allowed"}
    body = api.get(ITEMS).json()
    assert body["total"] == 1
    assert body["items"][0]["state"] == "unreviewed"


def test_reads_need_no_origin(api: TestClient) -> None:
    assert api.get(ITEMS).status_code == 200
    assert api.get("/api/radar/sources").status_code != 403


# --- OpenAPI (AC6) ---------------------------------------------------------------------


@pytest.fixture
def openapi(api: TestClient) -> dict[str, Any]:
    openapi: dict[str, Any] = api.get("/api/openapi.json").json()
    return openapi


def schema_ref(media: dict[str, Any]) -> str:
    reference: str = media["content"]["application/json"]["schema"]["$ref"]
    return reference.rsplit("/", 1)[-1]


def enum_values(schemas: dict[str, Any], node: dict[str, Any]) -> set[str]:
    """The values of a closed list, following `$ref` and `anyOf` (a nullable field)."""
    values: set[str] = set(node.get("enum", []))
    if "$ref" in node:
        values |= enum_values(schemas, schemas[node["$ref"].rsplit("/", 1)[-1]])
    for branch in node.get("anyOf", []):
        values |= enum_values(schemas, branch)
    return values


def test_the_openapi_has_the_routes_of_the_radar(openapi: dict[str, Any]) -> None:
    paths = openapi["paths"]

    assert set(paths["/api/radar/items"]) == {"get", "post"}
    assert set(paths["/api/radar/items/{item_id}"]) == {"get", "patch"}
    assert set(paths["/api/radar/sources"]) == {"get"}


def test_the_openapi_types_the_query_parameters_of_the_list(openapi: dict[str, Any]) -> None:
    parameters = {p["name"]: p for p in openapi["paths"]["/api/radar/items"]["get"]["parameters"]}

    assert set(parameters) == {
        "market",
        "platform",
        "account",
        "format",
        "state",
        "since",
        "hits_only",
        "sort",
        "cursor",
    }
    assert not any(p["required"] for p in parameters.values())
    schemas = openapi["components"]["schemas"]
    enums = {name: enum_values(schemas, p["schema"]) for name, p in parameters.items()}
    assert enums["sort"] == {"recent", "hits", "priority"}
    assert enums["state"] == {"unreviewed", "idea", "discarded"}
    assert enums["market"] == {"us", "cn", "mx"}
    assert "trend" in enums["format"]
    assert "creative_center" in enums["platform"]


def test_the_openapi_types_every_response_of_the_radar(openapi: dict[str, Any]) -> None:
    paths = openapi["paths"]
    listing = paths["/api/radar/items"]["get"]["responses"]
    created = paths["/api/radar/items"]["post"]["responses"]
    fetched = paths["/api/radar/items/{item_id}"]["get"]["responses"]
    patched = paths["/api/radar/items/{item_id}"]["patch"]["responses"]
    sources = paths["/api/radar/sources"]["get"]["responses"]

    assert schema_ref(listing["200"]) == "RadarItemPage"
    assert schema_ref(listing["422"]) == "ErrorResponse"
    assert schema_ref(created["201"]) == "RadarItem"
    assert schema_ref(created["409"]) == "DuplicateError"
    assert schema_ref(created["422"]) == "ErrorResponse"
    assert schema_ref(fetched["200"]) == "RadarItem"
    assert schema_ref(fetched["404"]) == "ErrorResponse"
    assert schema_ref(fetched["422"]) == "ErrorResponse"
    assert schema_ref(patched["200"]) == "RadarItem"
    assert schema_ref(patched["404"]) == "ErrorResponse"
    assert schema_ref(patched["422"]) == "ErrorResponse"
    assert sources["200"]["content"]["application/json"]["schema"]["items"]["$ref"].endswith(
        "/RadarSource"
    )
    assert schema_ref(sources["503"]) == "SourcesUnavailable"


def test_the_openapi_schemas_have_the_fields_of_the_contract(openapi: dict[str, Any]) -> None:
    schemas = openapi["components"]["schemas"]

    assert set(schemas["RadarItem"]["properties"]) == ITEM_KEYS
    assert set(schemas["RadarItem"]["required"]) == ITEM_KEYS
    assert set(schemas["Metrics"]["properties"]) == {"views", "likes", "comments", "read_at"}
    assert set(schemas["RadarItemPage"]["properties"]) == {"items", "next_cursor", "total"}
    assert set(schemas["RadarItemPage"]["required"]) == {"items", "next_cursor", "total"}
    assert set(schemas["DuplicateError"]["properties"]) == {"error_code", "existing_id"}
    assert set(schemas["RadarSource"]["properties"]) == {
        "id",
        "name",
        "kind",
        "market",
        "platform",
        "account",
        "last_run_at",
        "last_status",
        "error_code",
    }
    assert set(schemas["ManualCapture"]["properties"]) == {"url", "platform", "note"}
    assert set(schemas["RadarItemUpdate"]["properties"]) == {"state", "note"}
    assert schemas["RadarItemUpdate"]["properties"]["note"]["anyOf"][0]["maxLength"] == 2000
    # `state` may be left out but never `null`, and no field is required.
    state_schema = schemas["RadarItemUpdate"]["properties"]["state"]
    assert "anyOf" not in state_schema
    assert enum_values(schemas, state_schema) == {"unreviewed", "idea", "discarded"}
    assert "required" not in schemas["RadarItemUpdate"]
    properties = schemas["RadarItem"]["properties"]
    assert enum_values(schemas, properties["state"]) == {"unreviewed", "idea", "discarded"}
    assert enum_values(schemas, properties["origin"]) == {"auto", "manual"}
    assert "trend" in enum_values(schemas, properties["format"])
