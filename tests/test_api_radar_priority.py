from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from typing import Any

import pytest
from conftest import ClientFactory
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session
from test_api_radar_items import (
    ITEMS,
    NOW,
    PAGE_SIZE,
    VALIDATION_ERROR,
    cursor_of,
    enum_values,
    ids,
    make_item,
    walk,
)

from atalaya_core.config import Settings
from atalaya_core.main import create_app
from atalaya_core.radar.models import CapturedItem

PRIORITY = {"sort": "priority"}
CURSOR_DATE = "2026-12-16T12:00:00Z"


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


def scored(name: str, score: float, **overrides: Any) -> CapturedItem:
    return make_item(name, priority_score=score, priority_status="ok", **overrides)


def pending(name: str, **overrides: Any) -> CapturedItem:
    return make_item(name, priority_score=None, priority_status="pending_judgment", **overrides)


def expected_order(items: Iterable[CapturedItem]) -> list[str]:
    """Score high to low, items without one last; ties by date and then by id, newest first."""

    def date_of(item: CapturedItem) -> datetime:
        return item.published_at or item.captured_at

    ordered = sorted(items, key=lambda item: (date_of(item), item.id), reverse=True)
    ordered.sort(key=lambda item: (item.priority_score is None, -(item.priority_score or 0.0)))
    return [item.id for item in ordered]


# --- the fields ------------------------------------------------------------------------


def test_each_status_of_the_score_is_in_the_response_with_its_score_or_null(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(
        scored("with_data", 72.5),
        make_item("no_data", priority_score=31.0, priority_status="no_performance_data"),
        pending("waiting"),
    )

    items = {item["id"]: item for item in api.get(ITEMS).json()["items"]}

    assert items["with_data"]["priority_score"] == 72.5
    assert items["with_data"]["priority_status"] == "ok"
    assert items["no_data"]["priority_score"] == 31.0
    assert items["no_data"]["priority_status"] == "no_performance_data"
    assert items["waiting"]["priority_score"] is None
    assert items["waiting"]["priority_status"] == "pending_judgment"


def test_an_item_that_was_never_computed_is_pending_judgment_without_a_score(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(make_item("fresh"))

    item = api.get(ITEMS).json()["items"][0]

    assert item["priority_score"] is None
    assert item["priority_status"] == "pending_judgment"


def test_the_judgment_fields_are_null_until_the_judgment_exists(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(scored("with_data", 72.5))

    item = api.get(ITEMS).json()["items"][0]

    assert item["priority_reason"] is None
    assert item["relevance"] is None
    assert item["pillar"] is None


# --- sort=priority: order --------------------------------------------------------------


def test_priority_orders_by_score_then_date_then_id_with_pending_items_last_by_date(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(
        scored("a_low", 10.0, published_at=NOW),
        scored("b_high", 90.0, published_at=NOW - timedelta(days=5)),
        scored("c_tie_old", 50.0, published_at=NOW - timedelta(days=2)),
        scored("d_tie_new_a", 50.0, published_at=NOW - timedelta(days=1)),
        scored("e_tie_new_b", 50.0, published_at=NOW - timedelta(days=1)),
        make_item(
            "f_no_data",
            priority_score=0.5,
            priority_status="no_performance_data",
            published_at=NOW - timedelta(days=9),
        ),
        pending("g_pending_old", published_at=NOW - timedelta(days=4)),
        pending("h_pending_new", published_at=NOW),
        # Not published: it sorts by its capture date.
        pending("i_pending_captured", published_at=None, captured_at=NOW - timedelta(days=1)),
    )

    body = api.get(ITEMS, params=PRIORITY).json()

    assert ids(body) == [
        "b_high",
        "e_tie_new_b",
        "d_tie_new_a",
        "c_tie_old",
        "a_low",
        "f_no_data",
        "h_pending_new",
        "i_pending_captured",
        "g_pending_old",
    ]
    assert body["total"] == 9


def test_a_score_of_zero_is_above_the_items_without_a_score(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(pending("waiting", published_at=NOW), scored("zero", 0.0, published_at=NOW))

    assert ids(api.get(ITEMS, params=PRIORITY).json()) == ["zero", "waiting"]


# --- sort=priority: pagination ---------------------------------------------------------


def tied_score_items() -> list[CapturedItem]:
    """120 items share the score 40.0, with repeated and different dates, so the page cuts
    fall inside that group. Around it: better, worse and missing scores."""
    tied = [
        scored(
            f"tied{n:03d}",
            40.0,
            published_at=None if n % 5 == 0 else NOW - timedelta(hours=n % 7),
            captured_at=NOW - timedelta(hours=n % 3),
        )
        for n in range(120)
    ]
    around = [
        *(scored(f"best{n}", 80.0) for n in range(3)),
        *(scored(f"low{n}", 5.5) for n in range(3)),
        *(pending(f"none{n}") for n in range(3)),
    ]
    return [*tied, *around]


def test_the_priority_walk_cuts_pages_inside_a_group_with_the_same_score(
    api: TestClient, seed: Callable[..., None]
) -> None:
    items = tied_score_items()
    seed(*items)

    pages = walk(api, **PRIORITY)

    walked = [item_id for page in pages for item_id in ids(page)]
    assert walked == expected_order(items)
    assert len(walked) == len(set(walked))
    assert [len(page["items"]) for page in pages] == [50, 50, 29]
    # The first two cuts (after 50 and after 100 items) are inside the group of 40.0.
    assert {item["priority_score"] for item in pages[0]["items"][-2:]} == {40.0}
    assert {item["priority_score"] for item in pages[1]["items"][-2:]} == {40.0}


def test_the_priority_walk_cuts_pages_inside_the_items_without_a_score(
    api: TestClient, seed: Callable[..., None]
) -> None:
    items = [
        *(scored(f"scored{n:02d}", float(n)) for n in range(30)),
        *(
            pending(
                f"waiting{n:03d}",
                published_at=None if n % 5 == 0 else NOW - timedelta(hours=n % 7),
                captured_at=NOW - timedelta(hours=n % 3),
            )
            for n in range(120)
        ),
    ]
    seed(*items)

    pages = walk(api, **PRIORITY)

    walked = [item_id for page in pages for item_id in ids(page)]
    assert walked == expected_order(items)
    assert len(walked) == len(set(walked))
    assert [len(page["items"]) for page in pages] == [50, 50, 50]
    # The cut after 100 items is inside the items without a score.
    assert {item["priority_score"] for item in pages[1]["items"][-2:]} == {None}
    assert {item["priority_status"] for item in pages[1]["items"][-2:]} == {"pending_judgment"}


def test_an_item_added_between_two_pages_does_not_repeat_or_skip_items(
    api: TestClient, seed: Callable[..., None]
) -> None:
    items = [scored(f"item{n:03d}", float(n)) for n in range(PAGE_SIZE + 5)]
    seed(*items)
    first = api.get(ITEMS, params=PRIORITY).json()

    seed(scored("brand_new", 99.0))
    second = api.get(ITEMS, params={**PRIORITY, "cursor": first["next_cursor"]}).json()

    assert ids(second) == expected_order(items)[PAGE_SIZE:]
    assert second["total"] == first["total"] + 1


# --- sort=priority: the cursor ---------------------------------------------------------


@pytest.mark.parametrize("used_with", ["recent", "hits"])
def test_a_priority_cursor_cannot_be_used_with_another_order(
    api: TestClient, seed: Callable[..., None], used_with: str
) -> None:
    seed(*(scored(f"item{n:03d}", float(n)) for n in range(PAGE_SIZE + 1)))
    cursor = api.get(ITEMS, params=PRIORITY).json()["next_cursor"]

    response = api.get(ITEMS, params={"sort": used_with, "cursor": cursor})

    assert response.status_code == 422
    assert response.json() == VALIDATION_ERROR


@pytest.mark.parametrize("made_for", ["recent", "hits"])
def test_a_cursor_of_another_order_cannot_be_used_with_priority(
    api: TestClient, seed: Callable[..., None], made_for: str
) -> None:
    seed(*(scored(f"item{n:03d}", float(n), outlier_ratio=float(n)) for n in range(PAGE_SIZE + 1)))
    cursor = api.get(ITEMS, params={"sort": made_for}).json()["next_cursor"]

    response = api.get(ITEMS, params={**PRIORITY, "cursor": cursor})

    assert response.status_code == 422
    assert response.json() == VALIDATION_ERROR


@pytest.mark.parametrize("score", [float("nan"), float("inf"), float("-inf")])
def test_a_priority_cursor_with_a_score_that_is_not_finite_is_a_validation_error(
    api: TestClient, seed: Callable[..., None], score: float
) -> None:
    seed(scored("one", 50.0))
    cursor = cursor_of({"sort": "priority", "date": CURSOR_DATE, "id": "x", "score": score})

    response = api.get(ITEMS, params={**PRIORITY, "cursor": cursor})

    assert response.status_code == 422
    assert response.json() == VALIDATION_ERROR


# --- OpenAPI ---------------------------------------------------------------------------


@pytest.fixture
def openapi(api: TestClient) -> dict[str, Any]:
    document: dict[str, Any] = api.get("/api/openapi.json").json()
    return document


def types_of(schemas: dict[str, Any], node: dict[str, Any]) -> set[str]:
    """The JSON types of a field, following `anyOf` (a nullable field)."""
    types = {node["type"]} if "type" in node else set()
    for branch in node.get("anyOf", []):
        types |= types_of(schemas, branch)
    return types


def test_the_openapi_types_the_priority_fields_of_an_item(openapi: dict[str, Any]) -> None:
    schemas = openapi["components"]["schemas"]
    item = schemas["RadarItem"]
    properties = item["properties"]

    fields = ("priority_score", "priority_status", "priority_reason", "relevance", "pillar")
    assert set(fields) <= set(item["required"])
    assert types_of(schemas, properties["priority_score"]) == {"number", "null"}
    assert types_of(schemas, properties["priority_reason"]) == {"string", "null"}
    assert types_of(schemas, properties["relevance"]) == {"number", "null"}
    assert types_of(schemas, properties["pillar"]) == {"string", "null"}
    assert enum_values(schemas, properties["priority_status"]) == {
        "ok",
        "no_performance_data",
        "pending_judgment",
    }


def test_the_openapi_lists_priority_as_a_sort(openapi: dict[str, Any]) -> None:
    schemas = openapi["components"]["schemas"]
    parameters = {p["name"]: p for p in openapi["paths"]["/api/radar/items"]["get"]["parameters"]}

    assert enum_values(schemas, parameters["sort"]["schema"]) == {"recent", "hits", "priority"}
