from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from conftest import ClientFactory
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event
from sqlmodel import Session
from test_api_radar_items import ITEMS, NOW, WRITE, make_item

from atalaya_core.api.radar import get_now
from atalaya_core.config import Settings
from atalaya_core.main import create_app
from atalaya_core.radar.models import CapturedItem, ItemJudgment

SUMMARY = "/api/radar/summary"
JUDGMENT_FIELDS = ("relevance", "pillar", "priority_reason")
NO_JUDGMENT = {"relevance": None, "pillar": None, "priority_reason": None}
EARLIER = NOW - timedelta(days=1)
# `GET /items/{id}` only takes ids shaped like the generated ones.
JUDGED_ID = "a" * 32
UNJUDGED_ID = "b" * 32


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    app = create_app(settings)
    # The summary looks at the last 7 days from `now`: the items are dated `NOW`.
    app.dependency_overrides[get_now] = lambda: NOW
    return app


@pytest.fixture
def api(app: FastAPI, make_client: ClientFactory) -> TestClient:
    return make_client(app)


@pytest.fixture
def seed(app: FastAPI, api: TestClient) -> Callable[..., None]:
    """Insert items and judgments into the database of the app. Needs `api`: its start runs the
    migrations."""

    def _seed(*rows: CapturedItem | ItemJudgment) -> None:
        with Session(app.state.engine) as session:
            session.add_all(rows)
            session.commit()

    return _seed


def judgment(item_id: str, **overrides: Any) -> ItemJudgment:
    """An invented judgment of an item. Its id is generated unless the test sets it, so a test
    that needs to control the id order passes one."""
    fields: dict[str, Any] = {
        "item_id": item_id,
        "relevance": 0.8,
        "pillar": "example_pillar",
        "reason": "Example reason",
        "model": "example-model",
        "prompt_version": "v1",
        "judged_at": NOW,
    }
    fields.update(overrides)
    return ItemJudgment(**fields)


def judgment_fields(body: dict[str, Any]) -> dict[str, Any]:
    return {field: body[field] for field in JUDGMENT_FIELDS}


def listed(api: TestClient) -> dict[str, dict[str, Any]]:
    return {item["id"]: item for item in api.get(ITEMS).json()["items"]}


def test_an_item_with_a_judgment_shows_it_and_one_without_shows_null(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(make_item("judged"), make_item("unjudged"), judgment("judged"))

    items = listed(api)

    assert judgment_fields(items["judged"]) == {
        "relevance": 0.8,
        "pillar": "example_pillar",
        "priority_reason": "Example reason",
    }
    assert judgment_fields(items["unjudged"]) == NO_JUDGMENT


def test_the_latest_of_two_judgments_wins(api: TestClient, seed: Callable[..., None]) -> None:
    # The older judgment has the greater `id`, so only `judged_at` can decide.
    seed(
        make_item("one"),
        judgment("one", id="z_old", judged_at=EARLIER, relevance=0.2, pillar="old_pillar"),
        judgment("one", id="a_new", judged_at=NOW, relevance=0.9, pillar="new_pillar"),
    )

    one = listed(api)["one"]

    assert (one["relevance"], one["pillar"]) == (0.9, "new_pillar")


def test_with_the_same_judged_at_the_greater_id_wins(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(
        make_item("one"),
        judgment("one", id="b_second", relevance=0.7, reason="Second reason"),
        judgment("one", id="a_first", relevance=0.3, reason="First reason"),
        judgment("one", id="c_third", relevance=0.5, reason="Third reason", judged_at=EARLIER),
    )

    one = listed(api)["one"]

    assert judgment_fields(one) == {
        "relevance": 0.7,
        "pillar": "example_pillar",
        "priority_reason": "Second reason",
    }


def test_each_item_shows_its_own_judgment(api: TestClient, seed: Callable[..., None]) -> None:
    seed(
        make_item("one"),
        make_item("two"),
        judgment("one", relevance=0.1, pillar="pillar_one", reason="Reason one"),
        judgment("two", relevance=0.6, pillar="pillar_two", reason="Reason two"),
    )

    items = listed(api)

    assert judgment_fields(items["one"]) == {
        "relevance": 0.1,
        "pillar": "pillar_one",
        "priority_reason": "Reason one",
    }
    assert judgment_fields(items["two"]) == {
        "relevance": 0.6,
        "pillar": "pillar_two",
        "priority_reason": "Reason two",
    }


def test_get_one_item_shows_its_judgment(api: TestClient, seed: Callable[..., None]) -> None:
    seed(make_item(JUDGED_ID), make_item(UNJUDGED_ID), judgment(JUDGED_ID))

    judged = api.get(f"{ITEMS}/{JUDGED_ID}").json()
    unjudged = api.get(f"{ITEMS}/{UNJUDGED_ID}").json()

    assert judgment_fields(judged) == {
        "relevance": 0.8,
        "pillar": "example_pillar",
        "priority_reason": "Example reason",
    }
    assert judgment_fields(unjudged) == NO_JUDGMENT


def test_a_patch_answers_with_the_judgment_of_the_item(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(make_item(JUDGED_ID), make_item(UNJUDGED_ID), judgment(JUDGED_ID))

    judged = api.patch(f"{ITEMS}/{JUDGED_ID}", json={"state": "idea"}, headers=WRITE).json()
    unjudged = api.patch(f"{ITEMS}/{UNJUDGED_ID}", json={"state": "idea"}, headers=WRITE).json()

    assert judgment_fields(judged) == {
        "relevance": 0.8,
        "pillar": "example_pillar",
        "priority_reason": "Example reason",
    }
    assert judgment_fields(unjudged) == NO_JUDGMENT


def test_a_new_manual_item_answers_with_null_judgment(api: TestClient) -> None:
    response = api.post(
        ITEMS, json={"url": "https://www.example.com/p/1", "platform": "x"}, headers=WRITE
    )

    assert response.status_code == 201
    assert judgment_fields(response.json()) == NO_JUDGMENT


def test_the_top_hits_show_the_judgment_of_each_item(
    api: TestClient, seed: Callable[..., None]
) -> None:
    seed(
        make_item("judged", outlier_ratio=5.0),
        make_item("unjudged", outlier_ratio=4.0),
        judgment("judged"),
    )

    top = {hit["id"]: hit for hit in api.get(SUMMARY).json()["top_hits"]}

    assert set(top) == {"judged", "unjudged"}
    assert judgment_fields(top["judged"]) == {
        "relevance": 0.8,
        "pillar": "example_pillar",
        "priority_reason": "Example reason",
    }
    assert judgment_fields(top["unjudged"]) == NO_JUDGMENT


def judgment_queries(engine: Engine, call: Callable[[], object]) -> list[str]:
    """The statements `call` sends to the table of the judgments."""
    statements: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _record(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if "item_judgment" in statement:
            statements.append(statement)

    try:
        call()
    finally:
        event.remove(engine, "before_cursor_execute", _record)
    return statements


def test_the_list_reads_the_judgments_in_one_query(
    app: FastAPI, api: TestClient, seed: Callable[..., None]
) -> None:
    names = [f"item{n}" for n in range(5)]
    seed(*(make_item(name) for name in names), *(judgment(name) for name in names[:3]))

    statements = judgment_queries(app.state.engine, lambda: api.get(ITEMS))

    assert len(statements) == 1


def test_the_summary_reads_the_judgments_in_one_query(
    app: FastAPI, api: TestClient, seed: Callable[..., None]
) -> None:
    names = [f"item{n}" for n in range(4)]
    seed(
        *(make_item(name, outlier_ratio=4.0) for name in names),
        *(judgment(name) for name in names[:2]),
    )

    statements = judgment_queries(app.state.engine, lambda: api.get(SUMMARY))

    assert len(statements) == 1


def test_a_list_with_no_items_reads_no_judgments(app: FastAPI, api: TestClient) -> None:
    statements = judgment_queries(app.state.engine, lambda: api.get(ITEMS))

    assert statements == []
