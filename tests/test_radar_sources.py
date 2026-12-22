import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import ClientFactory
from sqlalchemy import Engine

from atalaya_core.config import Settings
from atalaya_core.jobs.registry import registered_jobs
from atalaya_core.jobs.scheduler import Job, JobKind
from atalaya_core.main import create_app
from atalaya_core.radar.rss import rss_jobs
from atalaya_core.radar.sources import (
    MANUAL_SOURCE,
    SOURCES_INVALID,
    SOURCES_MISSING,
    SourceKind,
    SourcesError,
    load_sources,
)

EXAMPLE_FILE = Path(__file__).parent.parent / "config" / "radar-sources.example.json"


def rss_source(**overrides: Any) -> dict[str, Any]:
    source: dict[str, Any] = {
        "id": "src_blog",
        "name": "Blog",
        "kind": "rss",
        "market": "us",
        "platform": "web",
        "account": "blog",
        "url": "https://blog.example.com/feed.xml",
        "schedule": "daily",
        "retention_days": None,
    }
    source.update(overrides)
    return source


def write_sources(tmp_path: Path, *sources: dict[str, Any]) -> Path:
    path = tmp_path / "sources.json"
    path.write_text(json.dumps({"sources": list(sources)}))
    return path


def test_the_example_file_loads_and_adds_the_manual_source() -> None:
    sources = load_sources(EXAMPLE_FILE)

    assert sources[0] == MANUAL_SOURCE
    assert MANUAL_SOURCE.kind is SourceKind.MANUAL
    assert {source.kind for source in sources[1:]} == {SourceKind.RSS, SourceKind.TRENDS}
    assert len({source.id for source in sources}) == len(sources)


def test_the_example_file_only_has_invented_example_urls() -> None:
    content = EXAMPLE_FILE.read_text()

    hosts = {source.url for source in load_sources(EXAMPLE_FILE) if source.url}
    assert all(
        httpx.URL(url).host.endswith((".example.com", ".example.org", ".example.net"))
        for url in hosts
    )
    assert "@" not in content


def test_a_valid_file_gives_its_sources_in_order(tmp_path: Path) -> None:
    path = write_sources(tmp_path, rss_source(id="src_a"), rss_source(id="src_b"))

    ids = [source.id for source in load_sources(path)]

    assert ids == ["manual", "src_a", "src_b"]


def test_no_configured_path_is_reported_as_missing() -> None:
    with pytest.raises(SourcesError) as error:
        load_sources(None)

    assert error.value.error_code == SOURCES_MISSING


def test_a_path_that_does_not_exist_is_reported_as_missing(tmp_path: Path) -> None:
    with pytest.raises(SourcesError) as error:
        load_sources(tmp_path / "nope.json")

    assert error.value.error_code == SOURCES_MISSING


def test_a_directory_instead_of_a_file_is_reported_as_missing(tmp_path: Path) -> None:
    with pytest.raises(SourcesError) as error:
        load_sources(tmp_path)

    assert error.value.error_code == SOURCES_MISSING


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"not json",
        b"\xff\xfe\x00",
        b"[]",
        b'{"sources": "nope"}',
        b'{"sources": [], "extra": 1}',
        b'{"sources": [{"id": "src_a"}]}',
    ],
)
def test_a_file_that_is_not_valid_is_reported_as_invalid(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "sources.json"
    path.write_bytes(content)

    with pytest.raises(SourcesError) as error:
        load_sources(path)

    assert error.value.error_code == SOURCES_INVALID


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "Has Spaces"},
        {"id": ""},
        {"name": ""},
        {"kind": "carrier_pigeon"},
        {"market": "fr"},
        {"market": None},
        {"platform": "youtube"},
        {"platform": None},
        {"url": None},
        {"url": "feed.xml"},
        {"url": "ftp://blog.example.com/feed.xml"},
        {"url": "https://user:secret@blog.example.com/feed.xml"},
        {"schedule": "hourly"},
        {"schedule": None},
        {"retention_days": 0},
        {"kind": "trends", "platform": "google_trends", "account": "someone"},
        {"unknown_field": 1},
        {"id": "manual"},
        {"kind": "manual", "id": "src_manual_two", "platform": None, "market": None},
    ],
)
def test_a_source_that_breaks_a_rule_makes_the_whole_file_invalid(
    tmp_path: Path, bad: dict[str, Any]
) -> None:
    path = write_sources(tmp_path, rss_source(**bad))

    with pytest.raises(SourcesError) as error:
        load_sources(path)

    assert error.value.error_code == SOURCES_INVALID


def test_two_sources_with_the_same_id_make_the_file_invalid(tmp_path: Path) -> None:
    path = write_sources(tmp_path, rss_source(), rss_source(name="Other"))

    with pytest.raises(SourcesError) as error:
        load_sources(path)

    assert error.value.error_code == SOURCES_INVALID


def test_the_error_carries_no_path_or_content(tmp_path: Path) -> None:
    path = tmp_path / "secret-folder" / "sources.json"
    path.parent.mkdir()
    path.write_text('{"sources": [{"id": "token=s3cr3t"}]}')

    with pytest.raises(SourcesError) as error:
        load_sources(path)

    assert str(error.value) == SOURCES_INVALID
    assert "secret-folder" not in repr(error.value)
    assert "s3cr3t" not in repr(error.value)


def no_network(request: httpx.Request) -> httpx.Response:
    raise AssertionError("no test of the sources may reach the network")


def jobs_of(settings: Settings, engine: Engine) -> list[Job]:
    return rss_jobs(settings, engine, transport=httpx.MockTransport(no_network))


def test_one_daily_capture_job_per_rss_and_trends_source(
    settings: Settings, tmp_path: Path, engine: Engine
) -> None:
    path = write_sources(
        tmp_path,
        rss_source(id="src_blog"),
        rss_source(
            id="src_trends",
            kind="trends",
            platform="google_trends",
            account=None,
            url="https://trends.example.com/rss?geo=US",
        ),
        rss_source(id="src_video", kind="youtube", platform="youtube", account="channel"),
    )

    jobs = jobs_of(settings.model_copy(update={"radar_sources_path": path}), engine)

    assert [(job.kind, job.source_id, job.period.days) for job in jobs] == [
        (JobKind.CAPTURE, "src_blog", 1),
        (JobKind.CAPTURE, "src_trends", 1),
    ]


def test_the_registry_registers_the_capture_jobs_of_the_sources_file_and_the_daily_jobs(
    settings: Settings, engine: Engine
) -> None:
    configured = settings.model_copy(update={"radar_sources_path": EXAMPLE_FILE})

    jobs = registered_jobs(configured, engine)

    capture_jobs = [job for job in jobs if job.kind is JobKind.CAPTURE]
    assert [job.source_id for job in capture_jobs] == [
        source.id for source in load_sources(EXAMPLE_FILE) if source is not MANUAL_SOURCE
    ]
    assert [job.key for job in jobs if job.kind is not JobKind.CAPTURE] == [
        (JobKind.PRIORITY, None),
        (JobKind.JUDGMENT, None),
    ]


def test_the_registry_registers_the_daily_jobs_even_without_a_sources_file(
    settings: Settings, engine: Engine
) -> None:
    assert settings.radar_sources_path is None

    jobs = registered_jobs(settings, engine)

    assert [job.key for job in jobs] == [(JobKind.PRIORITY, None), (JobKind.JUDGMENT, None)]


@pytest.mark.parametrize(
    ("content", "error_code"),
    [(None, SOURCES_MISSING), (b"{ nope", SOURCES_INVALID)],
)
def test_a_bad_sources_file_gives_no_jobs_and_a_log_with_only_the_code(
    settings: Settings,
    engine: Engine,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    content: bytes | None,
    error_code: str,
) -> None:
    path = tmp_path / "private-folder" / "sources.json"
    if content is not None:
        path.parent.mkdir()
        path.write_bytes(content)

    with caplog.at_level(logging.INFO):
        jobs = jobs_of(settings.model_copy(update={"radar_sources_path": path}), engine)

    assert jobs == []
    assert f"radar_sources_failed error_code={error_code}" in caplog.text
    assert "private-folder" not in caplog.text
    # A path that was set but cannot be used is an error, even when the file is just missing.
    [record] = [r for r in caplog.records if "radar_sources_failed" in r.getMessage()]
    assert record.levelno == logging.ERROR


def test_no_configured_path_is_a_warning_and_not_an_error(
    settings: Settings, engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    assert settings.radar_sources_path is None

    with caplog.at_level(logging.INFO):
        jobs = jobs_of(settings, engine)

    assert jobs == []
    [record] = [r for r in caplog.records if "radar_sources_failed" in r.getMessage()]
    assert record.getMessage() == f"radar_sources_failed error_code={SOURCES_MISSING}"
    assert record.levelno == logging.WARNING


@pytest.mark.parametrize("content", [None, b"{ nope"])
def test_the_app_starts_and_answers_when_the_sources_file_is_bad(
    settings: Settings,
    make_client: ClientFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    content: bytes | None,
) -> None:
    path = tmp_path / "sources.json"
    if content is not None:
        path.write_bytes(content)
    configured = settings.model_copy(update={"radar_sources_path": path})

    with caplog.at_level(logging.INFO):
        client = make_client(create_app(configured))

    assert client.get("/api/health").status_code == 200
    assert "radar_sources_failed" in caplog.text


def test_the_app_starts_without_any_sources_file(
    settings: Settings, make_client: ClientFactory
) -> None:
    assert settings.radar_sources_path is None

    client = make_client(create_app(settings))

    assert client.get("/api/health").status_code == 200


def test_the_sources_path_is_read_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("ATALAYA_RADAR_SOURCES_PATH", str(tmp_path / "sources.json"))

    assert Settings().radar_sources_path == tmp_path / "sources.json"
