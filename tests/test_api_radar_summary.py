import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import ClientFactory
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session
from test_api_radar_items import make_item
from test_api_radar_sources import BLOG, CHANNEL, TRENDS, add_run, write_sources

from atalaya_core.api.radar import get_now
from atalaya_core.config import Settings
from atalaya_core.jobs.models import JobStatus
from atalaya_core.main import create_app
from atalaya_core.radar.models import CapturedItem

SUMMARY = "/api/radar/summary"
ITEMS = "/api/radar/items"
NOW = datetime(2026, 12, 16, 15, 0, tzinfo=UTC)
MICROSECOND = timedelta(microseconds=1)
HIT = 3.0

type Start = Callable[..., TestClient]


@pytest.fixture
def start(settings: Settings, make_client: ClientFactory, tmp_path: Path) -> Start:
    """Start an app whose clock reads `now`, with no capture jobs (no network)."""

    def _start(
        *, now: datetime = NOW, timezone: str = "UTC", sources: list[dict[str, Any]] | None = None
    ) -> TestClient:
        path = None if sources is None else write_sources(tmp_path, *sources)
        configured = Settings(db_path=settings.db_path, radar_sources_path=path, timezone=timezone)
        app = create_app(configured, job_factory=lambda *_: [])
        app.dependency_overrides[get_now] = lambda: now
        return make_client(app)

    return _start


def seed(client: TestClient, *items: CapturedItem) -> None:
    app: FastAPI = client.app  # type: ignore[assignment]
    with Session(app.state.engine) as session:
        session.add_all(items)
        session.commit()


def item(name: str, **overrides: Any) -> CapturedItem:
    # The invented blog gives no metrics: the tests set `outlier_ratio` where it matters.
    return make_item(name, **{"captured_at": NOW, **overrides})


def summary_of(client: TestClient) -> dict[str, Any]:
    response = client.get(SUMMARY)
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


def total_of(client: TestClient, **params: str) -> int:
    total: int = client.get(ITEMS, params=params).json()["total"]
    return total


def test_an_empty_radar_gives_zeros_no_idea_no_hits_and_the_sources_state(start: Start) -> None:
    client = start(sources=[BLOG])

    assert summary_of(client) == {
        "counts": {"unreviewed": 0, "idea": 0, "discarded": 0},
        "unreviewed_today": 0,
        "hits_last_7_days": 0,
        "latest_idea": None,
        "top_hits": [],
        "sources": {"status": "ok", "error_count": 0, "failing": []},
    }


def test_the_counts_by_state_add_each_item_once(start: Start) -> None:
    client = start(sources=[BLOG])
    seed(
        client,
        item("a1"),
        item("a2"),
        item("a3"),
        item("b1", state="idea"),
        item("b2", state="idea"),
        item("c1", state="discarded"),
    )

    assert summary_of(client)["counts"] == {"unreviewed": 3, "idea": 2, "discarded": 1}


def test_today_counts_only_unreviewed_items_dated_from_midnight_utc(start: Start) -> None:
    client = start(sources=[BLOG])
    midnight = datetime(2026, 12, 16, tzinfo=UTC)
    seed(
        client,
        item("a_midnight", captured_at=midnight),
        item("a_before_midnight", captured_at=midnight - MICROSECOND),
        item("a_afternoon", captured_at=NOW),
        item("b_idea_today", state="idea", captured_at=NOW),
        item("c_discarded_today", state="discarded", captured_at=NOW),
    )

    assert summary_of(client)["unreviewed_today"] == 2


def test_today_uses_the_publication_date_over_the_capture_date(start: Start) -> None:
    client = start(sources=[BLOG])
    seed(
        client,
        # Published yesterday, captured today: the item belongs to yesterday.
        item("a_old_post", published_at=NOW - timedelta(days=1), captured_at=NOW),
        # Published today, captured later.
        item("b_new_post", published_at=NOW - timedelta(hours=1), captured_at=NOW),
    )

    assert summary_of(client)["unreviewed_today"] == 1


@pytest.mark.parametrize(
    ("timezone", "now", "midnight_utc"),
    [
        # 21:00 on 15 Dec in Mexico City (UTC-6): today began at 06:00 UTC of the 15th.
        ("America/Mexico_City", datetime(2026, 12, 16, 3, 0, tzinfo=UTC), (2026, 12, 15, 6)),
        # 05:00 on 16 Dec in Tokyo (UTC+9): today began at 15:00 UTC of the 15th.
        ("Asia/Tokyo", datetime(2026, 12, 15, 20, 0, tzinfo=UTC), (2026, 12, 15, 15)),
    ],
)
def test_today_starts_at_local_midnight_in_the_configured_timezone(
    start: Start, timezone: str, now: datetime, midnight_utc: tuple[int, int, int, int]
) -> None:
    client = start(now=now, timezone=timezone, sources=[BLOG])
    midnight = datetime(*midnight_utc, tzinfo=UTC)
    seed(
        client,
        item("a_midnight", captured_at=midnight),
        item("a_before_midnight", captured_at=midnight - MICROSECOND),
        item("a_now", captured_at=now),
    )

    assert summary_of(client)["unreviewed_today"] == 2


def test_the_last_7_days_start_exactly_7_times_24_hours_before_now(start: Start) -> None:
    client = start(sources=[BLOG])
    edge = NOW - timedelta(days=7)
    seed(
        client,
        item("a_edge", published_at=edge, outlier_ratio=HIT),
        item("b_just_before", published_at=edge - MICROSECOND, outlier_ratio=HIT),
        item("c_just_after", published_at=edge + MICROSECOND, outlier_ratio=HIT),
    )

    body = summary_of(client)

    assert body["hits_last_7_days"] == 2
    assert {hit["id"] for hit in body["top_hits"]} == {"a_edge", "c_just_after"}


def test_hits_use_the_default_threshold_and_count_in_any_state(start: Start) -> None:
    client = start(sources=[BLOG])
    seed(
        client,
        item("a_at_threshold", outlier_ratio=HIT),
        item("b_below", outlier_ratio=2.9),
        item("c_no_ratio"),
        item("d_idea", state="idea", outlier_ratio=8.0),
        item("e_discarded", state="discarded", outlier_ratio=4.0),
    )

    assert summary_of(client)["hits_last_7_days"] == 3


def test_the_top_hits_are_at_most_4_in_the_order_of_the_hits_sort(start: Start) -> None:
    client = start(sources=[BLOG])
    seed(
        client,
        item("a_low", outlier_ratio=3.1),
        item("b_best", outlier_ratio=9.5, state="idea"),
        # The same ratio: the newer date goes first, and then the higher id.
        item("c_tie_old", outlier_ratio=5.0, published_at=NOW - timedelta(days=2)),
        item("d_tie_new_a", outlier_ratio=5.0, published_at=NOW - timedelta(days=1)),
        item("e_tie_new_b", outlier_ratio=5.0, published_at=NOW - timedelta(days=1)),
        item("f_no_ratio"),
        item("g_old_hit", outlier_ratio=50.0, published_at=NOW - timedelta(days=8)),
    )

    top = summary_of(client)["top_hits"]

    assert [(hit["id"], hit["outlier_ratio"]) for hit in top] == [
        ("b_best", 9.5),
        ("e_tie_new_b", 5.0),
        ("d_tie_new_a", 5.0),
        ("c_tie_old", 5.0),
    ]


def test_the_top_hits_have_the_schema_and_order_of_the_items_list(start: Start) -> None:
    client = start(sources=[BLOG])
    seed(client, *(item(f"i{n}", outlier_ratio=4.0 + n, title=f"Post {n}") for n in range(6)))
    since = (NOW - timedelta(days=7)).isoformat()

    listed = client.get(ITEMS, params={"sort": "hits", "hits_only": "true", "since": since}).json()[
        "items"
    ]

    assert len(listed) == 6
    assert summary_of(client)["top_hits"] == listed[:4]


def test_the_latest_idea_is_the_one_marked_most_recently(start: Start) -> None:
    client = start(sources=[BLOG])
    seed(
        client,
        item("a_old", state="idea", state_changed_at=NOW - timedelta(days=3), title="Old"),
        item(
            "b_new",
            state="idea",
            state_changed_at=NOW - timedelta(hours=1),
            title="New one",
            note="Try a short",
        ),
        item("c_never_moved", state="idea", state_changed_at=None, title="Unmoved"),
        # Marked after the idea, but it is not an idea.
        item("d_discarded", state="discarded", state_changed_at=NOW),
    )

    assert summary_of(client)["latest_idea"] == {
        "id": "b_new",
        "title": "New one",
        "note": "Try a short",
    }


def test_the_latest_idea_breaks_a_tie_by_id_and_keeps_a_missing_title_and_note(
    start: Start,
) -> None:
    client = start(sources=[BLOG])
    moment = NOW - timedelta(hours=2)
    seed(
        client,
        item("a_idea", state="idea", state_changed_at=moment, title="A"),
        item("b_idea", state="idea", state_changed_at=moment),
    )

    assert summary_of(client)["latest_idea"] == {"id": "b_idea", "title": None, "note": None}


def test_without_ideas_the_latest_idea_is_null(start: Start) -> None:
    client = start(sources=[BLOG])
    seed(client, item("a"), item("b", state="discarded", state_changed_at=NOW))

    assert summary_of(client)["latest_idea"] is None


def test_a_source_whose_last_capture_failed_is_listed_with_its_error(start: Start) -> None:
    client = start(sources=[BLOG, TRENDS, CHANNEL])
    failed_at = NOW - timedelta(hours=3)
    add_run(client, "src_blog", JobStatus.ERROR, finished_at=failed_at, error_code="fetch_timeout")
    add_run(client, "src_trends_mx", JobStatus.OK, finished_at=NOW - timedelta(hours=1))
    # An old failure followed by a good run: the source is fine now.
    add_run(
        client,
        "src_channel",
        JobStatus.ERROR,
        finished_at=NOW - timedelta(days=2),
        error_code="fetch_failed",
    )
    add_run(client, "src_channel", JobStatus.OK, finished_at=NOW - timedelta(hours=2))

    sources = summary_of(client)["sources"]

    assert sources["status"] == "ok"
    assert sources["error_count"] == 1
    [failing] = sources["failing"]
    assert failing["id"] == "src_blog"
    assert failing["name"] == "Blog"
    assert failing["error_code"] == "fetch_timeout"
    assert datetime.fromisoformat(failing["last_run_at"]) == failed_at


def test_sources_that_never_ran_are_not_failing(start: Start) -> None:
    client = start(sources=[BLOG, TRENDS])

    assert summary_of(client)["sources"] == {"status": "ok", "error_count": 0, "failing": []}


@pytest.mark.parametrize("configured", [False, True])
def test_a_missing_sources_file_gives_the_counts_and_marks_the_sources(
    start: Start,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    configured: bool,
) -> None:
    client = start(sources=None)
    if configured:
        app: FastAPI = client.app  # type: ignore[assignment]
        app.state.radar_sources_path = tmp_path / "private-dir" / "missing.json"
    seed(client, item("a"), item("b", state="idea", state_changed_at=NOW))

    with caplog.at_level(logging.DEBUG):
        response = client.get(SUMMARY)

    assert response.status_code == 200
    body = response.json()
    assert body["sources"] == {"status": "sources_missing", "error_count": 0, "failing": []}
    assert body["counts"] == {"unreviewed": 1, "idea": 1, "discarded": 0}
    assert body["latest_idea"]["id"] == "b"
    assert "private-dir" not in response.text + caplog.text
    assert "radar_sources_failed error_code=sources_missing" in caplog.text


def test_an_invalid_sources_file_gives_the_counts_and_marks_the_sources(
    start: Start, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    client = start(sources=[BLOG])
    (tmp_path / "sources.json").write_text(json.dumps({"sources": [{"id": "x"}]}))
    seed(client, item("a"))

    with caplog.at_level(logging.DEBUG):
        response = client.get(SUMMARY)

    assert response.status_code == 200
    body = response.json()
    assert body["sources"] == {"status": "sources_invalid", "error_count": 0, "failing": []}
    assert body["counts"]["unreviewed"] == 1
    assert str(tmp_path) not in response.text + caplog.text
    assert "radar_sources_failed error_code=sources_invalid" in caplog.text


def test_every_count_equals_the_total_of_the_items_list_with_the_equivalent_filters(
    start: Start,
) -> None:
    now = datetime(2026, 12, 16, 3, 0, tzinfo=UTC)
    client = start(now=now, timezone="America/Mexico_City", sources=[BLOG])
    midnight = datetime(2026, 12, 15, 6, tzinfo=UTC)
    week_ago = now - timedelta(days=7)
    seed(
        client,
        item("a1", captured_at=now),
        item("a2", captured_at=midnight, outlier_ratio=4.0),
        item("a3", captured_at=midnight - MICROSECOND, outlier_ratio=12.0),
        item("a4", published_at=week_ago, captured_at=now, outlier_ratio=3.0),
        item("a5", published_at=week_ago - MICROSECOND, captured_at=now, outlier_ratio=3.0),
        item("b1", state="idea", captured_at=now, outlier_ratio=6.0),
        item("b2", state="idea", published_at=week_ago - timedelta(days=1), outlier_ratio=2.0),
        item("c1", state="discarded", captured_at=now, outlier_ratio=7.0),
    )

    body = summary_of(client)

    assert body["counts"] == {
        state: total_of(client, state=state) for state in ("unreviewed", "idea", "discarded")
    }
    assert body["unreviewed_today"] == total_of(
        client, state="unreviewed", since=midnight.isoformat()
    )
    assert body["hits_last_7_days"] == total_of(
        client, hits_only="true", since=week_ago.isoformat()
    )
    assert body["unreviewed_today"] == 2
    assert body["hits_last_7_days"] == 5


def test_the_summary_takes_no_query_parameters(start: Start) -> None:
    client = start(sources=[BLOG])
    seed(client, item("a"), item("b", state="idea", state_changed_at=NOW))

    filtered = client.get(SUMMARY, params={"state": "idea", "since": "2026-12-16T00:00:00Z"})

    assert filtered.status_code == 200
    assert filtered.json() == summary_of(client)


def test_the_summary_is_typed_in_the_openapi(start: Start) -> None:
    client = start()

    openapi = client.get("/api/openapi.json").json()
    operation = openapi["paths"][SUMMARY]["get"]
    schemas = openapi["components"]["schemas"]

    assert set(openapi["paths"][SUMMARY]) == {"get"}
    assert "parameters" not in operation
    ok = operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert ok == {"$ref": "#/components/schemas/RadarSummary"}
    summary = schemas["RadarSummary"]
    assert set(summary["required"]) == {
        "counts",
        "unreviewed_today",
        "hits_last_7_days",
        "latest_idea",
        "top_hits",
        "sources",
    }
    assert summary["properties"]["top_hits"]["items"] == {"$ref": "#/components/schemas/RadarItem"}
    assert set(schemas["StateCounts"]["properties"]) == {"unreviewed", "idea", "discarded"}
    assert set(schemas["LatestIdea"]["properties"]) == {"id", "title", "note"}
    assert set(schemas["FailingSource"]["properties"]) == {
        "id",
        "name",
        "error_code",
        "last_run_at",
    }
    sources = schemas["SourcesSummary"]["properties"]
    assert set(sources) == {"status", "error_count", "failing"}
    assert sources["status"]["enum"] == ["ok", "sources_missing", "sources_invalid"]


def test_the_summary_checks_the_network_and_the_host(
    settings: Settings, make_client: ClientFactory
) -> None:
    app = create_app(settings, job_factory=lambda *_: [])

    outside = make_client(app, source="192.168.1.20")
    assert outside.get(SUMMARY).status_code == 403
    assert outside.get(SUMMARY).json() == {"error_code": "network_not_allowed"}
    foreign_host = make_client(app).get(SUMMARY, headers={"Host": "evil.example"})
    assert foreign_host.status_code == 403
    assert foreign_host.json() == {"error_code": "host_not_allowed"}
