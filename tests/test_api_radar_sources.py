import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import ClientFactory
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from atalaya_core.config import Settings
from atalaya_core.jobs.models import JobRun, JobStatus
from atalaya_core.jobs.scheduler import JobKind
from atalaya_core.main import create_app

SOURCES = "/api/radar/sources"
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
EXAMPLE_FILE = Path(__file__).parent.parent / "config" / "radar-sources.example.json"

BLOG: dict[str, Any] = {
    "id": "src_blog",
    "name": "Blog",
    "kind": "rss",
    "market": "us",
    "platform": "web",
    "account": "example-blog",
    "url": "https://blog.example.com/feed.xml",
    "schedule": "daily",
    "retention_days": None,
}
TRENDS: dict[str, Any] = {
    "id": "src_trends_mx",
    "name": "Trending now (MX)",
    "kind": "trends",
    "market": "mx",
    "platform": "google_trends",
    "account": None,
    "url": "https://trends.example.com/rss?geo=MX",
    "schedule": "daily",
    "retention_days": None,
}
CHANNEL: dict[str, Any] = {
    "id": "src_channel",
    "name": "Channel",
    "kind": "youtube",
    "market": "cn",
    "platform": "youtube",
    "account": "example-channel",
    "url": "https://channel.example.com/feed",
    "schedule": "daily",
    "retention_days": 30,
}
MANUAL_FIELDS = {
    "id": "manual",
    "name": "Manual capture",
    "kind": "manual",
    "market": None,
    "platform": None,
    "account": None,
    "last_run_at": None,
    "last_status": "never",
    "error_code": None,
}


def write_sources(tmp_path: Path, *sources: dict[str, Any]) -> Path:
    path = tmp_path / "sources.json"
    path.write_text(json.dumps({"sources": list(sources)}))
    return path


def started(settings: Settings, make_client: ClientFactory, path: Path | None) -> TestClient:
    configured = settings.model_copy(update={"radar_sources_path": path})
    # No capture jobs: the test must not reach the network.
    return make_client(create_app(configured, job_factory=lambda *_: []))


def add_run(
    client: TestClient,
    source_id: str | None,
    status: JobStatus,
    *,
    finished_at: datetime | None,
    error_code: str | None = None,
    job: JobKind = JobKind.CAPTURE,
) -> None:
    app: FastAPI = client.app  # type: ignore[assignment]
    run = JobRun(
        job=job,
        source_id=source_id,
        started_at=(finished_at or NOW) - timedelta(minutes=1),
        finished_at=finished_at,
        status=status,
        error_code=error_code,
    )
    with Session(app.state.engine) as session:
        session.add(run)
        session.commit()


def by_id(response_json: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {source["id"]: source for source in response_json}


@pytest.fixture
def sources_file(tmp_path: Path) -> Path:
    return write_sources(tmp_path, BLOG, TRENDS, CHANNEL)


@pytest.fixture
def api(settings: Settings, make_client: ClientFactory, sources_file: Path) -> TestClient:
    return started(settings, make_client, sources_file)


def test_the_sources_come_in_file_order_with_the_manual_one_first(api: TestClient) -> None:
    response = api.get(SOURCES)

    assert response.status_code == 200
    assert [source["id"] for source in response.json()] == [
        "manual",
        "src_blog",
        "src_trends_mx",
        "src_channel",
    ]


def test_a_source_that_never_ran_is_never_with_no_date_and_no_code(api: TestClient) -> None:
    sources = by_id(api.get(SOURCES).json())

    for source_id in ("src_blog", "src_trends_mx", "src_channel"):
        assert sources[source_id]["last_status"] == "never"
        assert sources[source_id]["last_run_at"] is None
        assert sources[source_id]["error_code"] is None


def test_the_manual_source_is_listed_with_no_platform_market_or_account(api: TestClient) -> None:
    assert by_id(api.get(SOURCES).json())["manual"] == MANUAL_FIELDS


def test_every_source_exposes_its_kind_market_platform_and_account(api: TestClient) -> None:
    sources = by_id(api.get(SOURCES).json())

    assert sources["src_blog"] == {
        "id": "src_blog",
        "name": "Blog",
        "kind": "rss",
        "market": "us",
        "platform": "web",
        "account": "example-blog",
        "last_run_at": None,
        "last_status": "never",
        "error_code": None,
    }
    assert (sources["src_trends_mx"]["platform"], sources["src_trends_mx"]["account"]) == (
        "google_trends",
        None,
    )
    assert (sources["src_channel"]["platform"], sources["src_channel"]["account"]) == (
        "youtube",
        "example-channel",
    )
    assert sources["src_channel"]["kind"] == "youtube"
    assert sources["src_channel"]["market"] == "cn"


def test_the_internal_fields_of_a_source_are_not_exposed(api: TestClient) -> None:
    for source in api.get(SOURCES).json():
        assert set(source) == set(MANUAL_FIELDS)
    assert "example.com" not in api.get(SOURCES).text


def test_a_finished_ok_run_gives_its_end_time_and_status_ok(api: TestClient) -> None:
    finished = NOW - timedelta(hours=2)
    add_run(api, "src_blog", JobStatus.OK, finished_at=finished)

    source = by_id(api.get(SOURCES).json())["src_blog"]

    assert source["last_status"] == "ok"
    assert source["last_run_at"] == "2026-12-16T10:00:00Z"
    assert source["error_code"] is None


def test_a_finished_failed_run_gives_status_error_and_its_code(api: TestClient) -> None:
    add_run(api, "src_blog", JobStatus.ERROR, finished_at=NOW, error_code="fetch_timeout")

    source = by_id(api.get(SOURCES).json())["src_blog"]

    assert source["last_status"] == "error"
    assert source["error_code"] == "fetch_timeout"
    assert source["last_run_at"] == "2026-12-16T12:00:00Z"


def test_a_source_that_fails_does_not_change_the_state_of_the_others(api: TestClient) -> None:
    add_run(api, "src_blog", JobStatus.ERROR, finished_at=NOW, error_code="parse_error")
    add_run(api, "src_trends_mx", JobStatus.OK, finished_at=NOW)

    sources = by_id(api.get(SOURCES).json())

    assert sources["src_blog"]["last_status"] == "error"
    assert sources["src_trends_mx"]["last_status"] == "ok"
    assert sources["src_channel"]["last_status"] == "never"


def test_the_latest_finished_run_wins_over_older_ones(api: TestClient) -> None:
    add_run(api, "src_blog", JobStatus.ERROR, finished_at=NOW - timedelta(days=2), error_code="x")
    add_run(api, "src_blog", JobStatus.OK, finished_at=NOW - timedelta(days=1))
    add_run(api, "src_blog", JobStatus.ERROR, finished_at=NOW - timedelta(days=3), error_code="y")

    source = by_id(api.get(SOURCES).json())["src_blog"]

    assert source["last_status"] == "ok"
    assert source["error_code"] is None
    assert source["last_run_at"] == "2026-12-15T12:00:00Z"


def test_a_run_still_running_is_skipped(api: TestClient) -> None:
    add_run(api, "src_blog", JobStatus.ERROR, finished_at=NOW - timedelta(days=1), error_code="x")
    add_run(api, "src_blog", JobStatus.RUNNING, finished_at=None)
    add_run(api, "src_trends_mx", JobStatus.RUNNING, finished_at=None)

    sources = by_id(api.get(SOURCES).json())

    assert sources["src_blog"]["last_status"] == "error"
    assert sources["src_blog"]["error_code"] == "x"
    assert sources["src_trends_mx"]["last_status"] == "never"
    assert sources["src_trends_mx"]["last_run_at"] is None


def test_runs_of_other_jobs_and_other_sources_do_not_count(api: TestClient) -> None:
    add_run(api, None, JobStatus.OK, finished_at=NOW, job=JobKind.RETENTION)
    add_run(api, "src_blog", JobStatus.OK, finished_at=NOW, job=JobKind.RETENTION)
    add_run(api, "src_unknown", JobStatus.OK, finished_at=NOW)

    sources = by_id(api.get(SOURCES).json())

    assert {s["last_status"] for s in sources.values()} == {"never"}
    assert "src_unknown" not in sources


def test_the_manual_source_is_never_even_with_a_run_that_names_it(api: TestClient) -> None:
    add_run(api, "manual", JobStatus.OK, finished_at=NOW)

    assert by_id(api.get(SOURCES).json())["manual"] == MANUAL_FIELDS


def test_the_example_file_lists_its_sources(settings: Settings, make_client: ClientFactory) -> None:
    api = started(settings, make_client, EXAMPLE_FILE)

    sources = api.get(SOURCES).json()

    assert sources[0]["id"] == "manual"
    assert {source["kind"] for source in sources[1:]} == {"rss", "trends"}


@pytest.mark.parametrize("configured", [False, True])
def test_a_missing_sources_file_is_a_503_with_a_code_and_the_items_keep_working(
    settings: Settings,
    make_client: ClientFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    configured: bool,
) -> None:
    path = tmp_path / "private-dir" / "missing.json" if configured else None
    api = started(settings, make_client, path)

    with caplog.at_level(logging.DEBUG):
        response = api.get(SOURCES)

    assert response.status_code == 503
    assert response.json() == {"error_code": "sources_missing"}
    assert "private-dir" not in response.text + caplog.text
    assert "radar_sources_failed error_code=sources_missing" in caplog.text
    assert api.get("/api/radar/items").status_code == 200


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "{}",
        json.dumps({"sources": [{"id": "x"}]}),
        json.dumps({"sources": [BLOG, BLOG]}),
    ],
)
def test_an_invalid_sources_file_is_a_503_with_a_code_and_the_items_keep_working(
    settings: Settings,
    make_client: ClientFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    content: str,
) -> None:
    path = tmp_path / "sources.json"
    path.write_text(content)
    api = started(settings, make_client, path)

    with caplog.at_level(logging.DEBUG):
        response = api.get(SOURCES)

    assert response.status_code == 503
    assert response.json() == {"error_code": "sources_invalid"}
    assert str(tmp_path) not in response.text + caplog.text
    assert "radar_sources_failed error_code=sources_invalid" in caplog.text
    assert api.get("/api/radar/items").status_code == 200
