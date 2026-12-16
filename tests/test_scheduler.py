import asyncio
import logging
import sqlite3
import threading
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from conftest import DASHBOARD_URL, LOOPBACK_SOURCE
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from atalaya_core.config import Settings
from atalaya_core.db import create_db_engine, run_migrations
from atalaya_core.jobs.models import JobRun, JobStatus
from atalaya_core.jobs.scheduler import (
    CHECK_INTERVAL,
    INTERRUPTED,
    JOB_FAILED,
    SCHEDULER_ERROR,
    DuplicateJobError,
    Job,
    JobError,
    JobKind,
    JobResult,
    Scheduler,
)
from atalaya_core.main import create_app

PERIOD = timedelta(hours=1)
UTC_MINUS_FIVE = timezone(timedelta(hours=-5))
START = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
# A message a job could raise with content that must never reach the logs (BR-SEC-006).
SENSITIVE_MESSAGE = "token=s3cr3t-value"
# Every wait in these tests is bounded, so a regression that leaves a job or a task
# hanging fails the test instead of hanging the suite. Healthy scenarios take milliseconds.
SCENARIO_TIMEOUT = 5.0


def run_scenario(scenario: Coroutine[Any, Any, None]) -> None:
    asyncio.run(asyncio.wait_for(scenario, timeout=SCENARIO_TIMEOUT))


class FakeClock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


class Probe:
    """A job body that counts its calls and tells the test when it started and ended."""

    def __init__(self, action: Callable[[], Awaitable[JobResult]] | None = None) -> None:
        self.action = action or self._succeed
        self.calls = 0
        self.started = asyncio.Event()
        self.done = asyncio.Event()

    @staticmethod
    async def _succeed() -> JobResult:
        return JobResult(items_new=3)

    async def run(self) -> JobResult:
        self.calls += 1
        self.started.set()
        try:
            return await self.action()
        finally:
            self.done.set()


def dashboard_client(app: FastAPI) -> TestClient:
    """A client that looks like the dashboard, as `make_client` builds it.

    Not `make_client` itself: these tests read the database after the app has shut down,
    so they enter and leave the client in their own `with` block.
    """
    return TestClient(app, base_url=DASHBOARD_URL, client=(LOOPBACK_SOURCE, 50000))


def make_job(
    probe: Probe,
    source_id: str | None = "src_a",
    kind: JobKind = JobKind.CAPTURE,
    period: timedelta = PERIOD,
) -> Job:
    return Job(kind=kind, source_id=source_id, period=period, run=probe.run)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = create_db_engine(tmp_path / "jobs.db")
    run_migrations(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def stored_runs(engine: Engine) -> list[JobRun]:
    with Session(engine) as session:
        return list(session.exec(select(JobRun).order_by(col(JobRun.started_at))).all())


def seed_run(
    engine: Engine,
    started_at: datetime,
    status: JobStatus = JobStatus.OK,
    source_id: str | None = "src_a",
    job: JobKind = JobKind.CAPTURE,
) -> None:
    with Session(engine) as session:
        session.add(JobRun(job=job, source_id=source_id, started_at=started_at, status=status))
        session.commit()


# AC2: registry


def test_a_registered_job_runs_and_its_run_is_recorded(engine: Engine, clock: FakeClock) -> None:
    probe = Probe()
    scheduler = Scheduler(engine, [make_job(probe)], clock)

    async def scenario() -> None:
        await scheduler.check()
        await probe.done.wait()

    run_scenario(scenario())

    [run] = stored_runs(engine)
    assert run.job == "capture"
    assert run.source_id == "src_a"
    assert run.status == JobStatus.OK
    assert run.items_new == 3
    assert run.error_code is None
    assert run.started_at == START
    assert run.finished_at is not None
    assert run.finished_at == START


def test_a_job_without_source_is_stored_with_a_null_source(
    engine: Engine, clock: FakeClock
) -> None:
    probe = Probe()
    job = make_job(probe, source_id=None, kind=JobKind.RETENTION)
    scheduler = Scheduler(engine, [job], clock)

    async def scenario() -> None:
        await scheduler.check()
        await probe.done.wait()
        # The next check finds the null-source run as the latest one: no second run.
        await scheduler.check()

    run_scenario(scenario())

    [run] = stored_runs(engine)
    assert (run.job, run.source_id) == ("retention", None)
    assert probe.calls == 1


def test_two_jobs_with_the_same_kind_and_source_are_rejected(engine: Engine) -> None:
    first, second = make_job(Probe()), make_job(Probe())

    with pytest.raises(DuplicateJobError):
        Scheduler(engine, [first, second])


def test_jobs_that_differ_in_kind_or_source_are_accepted(engine: Engine) -> None:
    jobs = [
        make_job(Probe(), source_id="src_a"),
        make_job(Probe(), source_id="src_b"),
        make_job(Probe(), source_id="src_a", kind=JobKind.RETENTION),
    ]

    Scheduler(engine, jobs)


# AC4: recovery


def test_a_job_that_never_ran_runs_on_the_first_check(engine: Engine, clock: FakeClock) -> None:
    probe = Probe()
    scheduler = Scheduler(engine, [make_job(probe)], clock)

    async def scenario() -> None:
        await scheduler.check()
        await probe.done.wait()

    run_scenario(scenario())

    assert probe.calls == 1


def test_a_job_that_missed_three_periods_runs_once(engine: Engine, clock: FakeClock) -> None:
    seed_run(engine, START - 3 * PERIOD - timedelta(minutes=5))
    probe = Probe()
    scheduler = Scheduler(engine, [make_job(probe)], clock)

    async def scenario() -> None:
        await scheduler.check()
        await probe.done.wait()
        await scheduler.check()
        await scheduler.check()

    run_scenario(scenario())

    assert probe.calls == 1
    assert len(stored_runs(engine)) == 2


def test_a_job_that_is_not_overdue_does_not_run(engine: Engine, clock: FakeClock) -> None:
    seed_run(engine, START - PERIOD / 2)
    probe = Probe()
    scheduler = Scheduler(engine, [make_job(probe)], clock)

    asyncio.run(scheduler.check())

    assert probe.calls == 0
    assert len(stored_runs(engine)) == 1


def test_a_job_is_overdue_only_once_its_latest_run_is_older_than_the_period(
    engine: Engine, clock: FakeClock
) -> None:
    seed_run(engine, START - PERIOD)
    probe = Probe()
    scheduler = Scheduler(engine, [make_job(probe)], clock)

    async def scenario() -> None:
        # Exactly one period old is not older than the period (BR-RAD-005).
        await scheduler.check()
        # `check()` opens the row before it returns, so a started run is already visible.
        assert len(stored_runs(engine)) == 1
        clock.advance(timedelta(microseconds=1))
        await scheduler.check()
        await probe.done.wait()

    run_scenario(scenario())

    assert probe.calls == 1
    assert len(stored_runs(engine)) == 2


def test_a_check_after_the_clock_jumps_forward_runs_the_job_once(
    engine: Engine, clock: FakeClock
) -> None:
    # What a Mac that slept for days looks like to the scheduler: the next check sees a
    # much later time (BR-RAD-005).
    probe = Probe()
    scheduler = Scheduler(engine, [make_job(probe)], clock)

    async def scenario() -> None:
        await scheduler.check()
        await probe.done.wait()
        clock.advance(5 * PERIOD)
        probe.done.clear()
        await scheduler.check()
        await probe.done.wait()

    run_scenario(scenario())

    assert probe.calls == 2


def test_the_latest_run_decides_whatever_its_status(engine: Engine, clock: FakeClock) -> None:
    seed_run(engine, START - 5 * PERIOD)
    seed_run(engine, START - PERIOD / 2, status=JobStatus.ERROR)
    probe = Probe()
    scheduler = Scheduler(engine, [make_job(probe)], clock)

    asyncio.run(scheduler.check())

    assert probe.calls == 0


def test_a_job_is_overdue_only_for_its_own_kind_and_source(
    engine: Engine, clock: FakeClock
) -> None:
    seed_run(engine, START - PERIOD / 2, source_id="src_b")
    seed_run(engine, START - PERIOD / 2, source_id=None, job=JobKind.RETENTION)
    probe = Probe()
    scheduler = Scheduler(engine, [make_job(probe, source_id="src_a")], clock)

    async def scenario() -> None:
        await scheduler.check()
        await probe.done.wait()

    run_scenario(scenario())

    assert probe.calls == 1


def test_start_runs_the_overdue_jobs_and_only_those(engine: Engine, clock: FakeClock) -> None:
    seed_run(engine, START - 3 * PERIOD)
    overdue, fresh = Probe(), Probe()
    jobs = [make_job(overdue, source_id="src_a"), make_job(fresh, source_id="src_b")]
    seed_run(engine, START - PERIOD / 2, source_id="src_b")
    scheduler = Scheduler(engine, jobs, clock)

    async def scenario() -> None:
        await scheduler.start()
        await overdue.done.wait()
        await scheduler.stop()

    run_scenario(scenario())

    assert (overdue.calls, fresh.calls) == (1, 0)


def test_the_loop_checks_again_on_every_interval(engine: Engine, clock: FakeClock) -> None:
    async def run_and_let_the_job_fall_due() -> JobResult:
        clock.advance(2 * PERIOD)
        return JobResult()

    probe = Probe(run_and_let_the_job_fall_due)
    # A zero interval makes the loop yield to the event loop instead of waiting.
    scheduler = Scheduler(engine, [make_job(probe)], clock, check_interval=timedelta(0))

    async def scenario() -> None:
        await scheduler.start()
        while probe.calls < 3:
            await asyncio.sleep(0)
        await scheduler.stop()

    run_scenario(scenario())

    assert probe.calls >= 3


def test_the_check_interval_is_60_seconds_by_default() -> None:
    assert timedelta(seconds=60) == CHECK_INTERVAL


# AC5: runs never overlap


def test_a_job_still_running_when_it_falls_due_again_is_skipped(
    engine: Engine, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    release = asyncio.Event()

    async def block_until_released() -> JobResult:
        await release.wait()
        return JobResult(items_new=1)

    slow = Probe(block_until_released)
    scheduler = Scheduler(engine, [make_job(slow)], clock)

    async def scenario() -> None:
        await scheduler.check()
        await slow.started.wait()
        clock.advance(2 * PERIOD)
        await scheduler.check()
        await scheduler.check()
        assert slow.calls == 1
        assert [run.status for run in stored_runs(engine)] == [JobStatus.RUNNING]
        release.set()
        await slow.done.wait()
        # Free again, and long overdue: it runs again, once.
        slow.done.clear()
        await scheduler.check()
        await slow.done.wait()

    with caplog.at_level(logging.INFO, logger="atalaya_core"):
        run_scenario(scenario())

    assert slow.calls == 2
    assert "job_skipped job=capture source_id=src_a reason=still_running" in caplog.text


def test_a_slow_job_does_not_hold_back_other_jobs(engine: Engine, clock: FakeClock) -> None:
    async def never_ends() -> JobResult:
        await asyncio.Event().wait()
        return JobResult()

    slow = Probe(never_ends)
    other = Probe()
    jobs = [make_job(slow, source_id="src_a"), make_job(other, source_id="src_b")]
    scheduler = Scheduler(engine, jobs, clock)

    async def scenario() -> None:
        await scheduler.check()
        await other.done.wait()
        await scheduler.stop()

    run_scenario(scenario())

    assert (slow.calls, other.calls) == (1, 1)


# AC6: failures


def test_a_job_error_is_recorded_with_its_code_and_the_other_jobs_still_run(
    engine: Engine, clock: FakeClock
) -> None:
    async def time_out() -> JobResult:
        raise JobError("fetch_timeout")

    failing, healthy = Probe(time_out), Probe()
    jobs = [make_job(failing, source_id="src_a"), make_job(healthy, source_id="src_b")]
    scheduler = Scheduler(engine, jobs, clock)

    async def scenario() -> None:
        await scheduler.check()
        await failing.done.wait()
        await healthy.done.wait()

    run_scenario(scenario())

    by_source = {run.source_id: run for run in stored_runs(engine)}
    assert by_source["src_a"].status == JobStatus.ERROR
    assert by_source["src_a"].error_code == "fetch_timeout"
    assert by_source["src_a"].finished_at is not None
    assert by_source["src_b"].status == JobStatus.OK
    assert by_source["src_b"].items_new == 3


def test_an_unexpected_exception_is_job_failed_and_its_message_is_never_logged(
    engine: Engine, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    async def explode() -> JobResult:
        raise RuntimeError(SENSITIVE_MESSAGE)

    failing, healthy = Probe(explode), Probe()
    jobs = [make_job(failing, source_id="src_a"), make_job(healthy, source_id="src_b")]
    scheduler = Scheduler(engine, jobs, clock)

    async def scenario() -> None:
        await scheduler.check()
        await failing.done.wait()
        await healthy.done.wait()

    with caplog.at_level(logging.DEBUG):
        run_scenario(scenario())

    by_source = {run.source_id: run for run in stored_runs(engine)}
    assert by_source["src_a"].status == JobStatus.ERROR
    assert by_source["src_a"].error_code == JOB_FAILED
    assert by_source["src_b"].status == JobStatus.OK
    assert "error_code=job_failed" in caplog.text
    assert "s3cr3t" not in caplog.text
    assert "RuntimeError" not in caplog.text
    assert "Traceback" not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


def test_a_job_error_code_is_logged_without_any_message(
    engine: Engine, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    async def fail() -> JobResult:
        raise JobError("parse_error") from RuntimeError(SENSITIVE_MESSAGE)

    probe = Probe(fail)
    scheduler = Scheduler(engine, [make_job(probe)], clock)

    async def scenario() -> None:
        await scheduler.check()
        await probe.done.wait()

    with caplog.at_level(logging.DEBUG):
        run_scenario(scenario())

    assert "job_finished job=capture source_id=src_a" in caplog.text
    assert "error_code=parse_error" in caplog.text
    assert "s3cr3t" not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


def test_a_partial_result_ends_in_error_and_keeps_the_items_it_stored(
    engine: Engine, clock: FakeClock
) -> None:
    async def store_49_and_fail_one() -> JobResult:
        return JobResult(items_new=49, error_code="parse_error")

    probe = Probe(store_49_and_fail_one)
    scheduler = Scheduler(engine, [make_job(probe)], clock)

    async def scenario() -> None:
        await scheduler.check()
        await probe.done.wait()

    run_scenario(scenario())

    [run] = stored_runs(engine)
    assert run.status == JobStatus.ERROR
    assert run.error_code == "parse_error"
    assert run.items_new == 49


def test_a_failed_job_is_tried_again_in_its_next_period(engine: Engine, clock: FakeClock) -> None:
    async def explode() -> JobResult:
        raise RuntimeError(SENSITIVE_MESSAGE)

    probe = Probe(explode)
    scheduler = Scheduler(engine, [make_job(probe)], clock)

    async def scenario() -> None:
        await scheduler.check()
        await probe.done.wait()
        probe.done.clear()
        clock.advance(PERIOD + timedelta(seconds=1))
        await scheduler.check()
        await probe.done.wait()

    run_scenario(scenario())

    assert [run.error_code for run in stored_runs(engine)] == [JOB_FAILED, JOB_FAILED]


def drop_job_run_table(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE job_run"))


def test_a_check_that_cannot_read_the_database_logs_only_a_code(
    engine: Engine, clock: FakeClock, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    healthy = Probe()
    scheduler = Scheduler(engine, [make_job(healthy)], clock)
    drop_job_run_table(engine)

    with caplog.at_level(logging.DEBUG):
        asyncio.run(scheduler.check())

    assert healthy.calls == 0
    assert f"scheduler_error error_code={SCHEDULER_ERROR}" in caplog.text
    assert "job_run" not in caplog.text
    assert str(tmp_path) not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


def test_a_run_that_cannot_be_closed_logs_only_a_code_and_frees_the_job(
    engine: Engine, clock: FakeClock, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async def drop_the_table_then_finish() -> JobResult:
        drop_job_run_table(engine)
        return JobResult()

    probe = Probe(drop_the_table_then_finish)
    scheduler = Scheduler(engine, [make_job(probe)], clock)

    async def scenario() -> None:
        await scheduler.check()
        await probe.done.wait()
        # Let the task end: it closes its run and frees the job right after the body.
        await asyncio.sleep(0)

    with caplog.at_level(logging.DEBUG):
        run_scenario(scenario())

    assert f"scheduler_error error_code={SCHEDULER_ERROR}" in caplog.text
    assert str(tmp_path) not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


# Interrupted runs


def test_stop_cancels_a_running_job_and_closes_its_run_as_interrupted(
    engine: Engine, clock: FakeClock
) -> None:
    cancelled = False

    async def wait_forever() -> JobResult:
        nonlocal cancelled
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled = True
            raise
        return JobResult()

    probe = Probe(wait_forever)
    scheduler = Scheduler(engine, [make_job(probe)], clock)

    async def scenario() -> None:
        await scheduler.start()
        await probe.started.wait()
        clock.advance(timedelta(minutes=5))
        await scheduler.stop()

    run_scenario(scenario())

    assert cancelled
    [run] = stored_runs(engine)
    assert run.status == JobStatus.ERROR
    assert run.error_code == INTERRUPTED
    assert run.finished_at is not None
    assert run.finished_at == START + timedelta(minutes=5)


def test_stop_closes_the_run_of_a_job_that_had_not_started_yet(
    engine: Engine, clock: FakeClock
) -> None:
    probe = Probe()
    scheduler = Scheduler(engine, [make_job(probe)], clock)

    async def scenario() -> None:
        # No await between `start()` and `stop()`: the job task never got to run.
        await scheduler.start()
        await scheduler.stop()

    run_scenario(scenario())

    assert probe.calls == 0
    [run] = stored_runs(engine)
    assert (run.status, run.error_code) == (JobStatus.ERROR, INTERRUPTED)


def test_a_run_left_running_by_a_dead_process_is_closed_as_interrupted_on_start(
    engine: Engine, clock: FakeClock
) -> None:
    seed_run(engine, START - 10 * PERIOD, status=JobStatus.RUNNING, source_id="src_gone")
    seed_run(engine, START - 10 * PERIOD, status=JobStatus.OK, source_id="src_done")
    scheduler = Scheduler(engine, [], clock)

    async def scenario() -> None:
        await scheduler.start()
        await scheduler.stop()

    run_scenario(scenario())

    by_source = {run.source_id: run for run in stored_runs(engine)}
    assert by_source["src_gone"].status == JobStatus.ERROR
    assert by_source["src_gone"].error_code == INTERRUPTED
    assert by_source["src_gone"].finished_at is not None
    assert by_source["src_gone"].finished_at == START
    assert by_source["src_done"].status == JobStatus.OK
    assert by_source["src_done"].error_code is None


def test_an_orphaned_run_does_not_block_the_job_after_a_restart(
    engine: Engine, clock: FakeClock
) -> None:
    seed_run(engine, START - 3 * PERIOD, status=JobStatus.RUNNING)
    probe = Probe()
    scheduler = Scheduler(engine, [make_job(probe)], clock)

    async def scenario() -> None:
        await scheduler.start()
        await probe.done.wait()
        await scheduler.stop()

    run_scenario(scenario())

    assert probe.calls == 1
    statuses = [(run.status, run.error_code) for run in stored_runs(engine)]
    assert statuses == [(JobStatus.ERROR, INTERRUPTED), (JobStatus.OK, None)]


# AC1: starts and stops with the app


def test_the_app_starts_the_scheduler_with_the_settings_and_stops_it_on_shutdown(
    settings: Settings,
) -> None:
    ran = threading.Event()
    seen: list[tuple[Settings, Engine]] = []

    async def block_until_cancelled() -> JobResult:
        ran.set()
        await asyncio.Event().wait()
        return JobResult()

    def factory(received_settings: Settings, engine: Engine) -> list[Job]:
        seen.append((received_settings, engine))
        return [Job(JobKind.CAPTURE, "src_a", PERIOD, block_until_cancelled)]

    with dashboard_client(create_app(settings, job_factory=factory)) as client:
        assert ran.wait(timeout=SCENARIO_TIMEOUT)
        assert client.get("/api/health").status_code == 200

    assert [received for received, _ in seen] == [settings]
    with sqlite3.connect(settings.db_path) as connection:
        rows = connection.execute(
            "SELECT job, source_id, status, error_code FROM job_run"
        ).fetchall()
    assert rows == [("capture", "src_a", "error", INTERRUPTED)]


def test_a_failing_job_does_not_take_the_app_down(settings: Settings) -> None:
    failed = threading.Event()

    async def explode() -> JobResult:
        try:
            raise RuntimeError(SENSITIVE_MESSAGE)
        finally:
            failed.set()

    def factory(_settings: Settings, _engine: Engine) -> list[Job]:
        return [Job(JobKind.CAPTURE, "src_a", PERIOD, explode)]

    with dashboard_client(create_app(settings, job_factory=factory)) as client:
        assert failed.wait(timeout=SCENARIO_TIMEOUT)
        assert client.get("/api/health").status_code == 200

    with sqlite3.connect(settings.db_path) as connection:
        rows = connection.execute("SELECT status, error_code FROM job_run").fetchall()
    assert rows == [("error", JOB_FAILED)]


# AC3: the table


def test_the_migration_creates_the_job_run_table(engine: Engine) -> None:
    with engine.connect() as connection:
        columns = {
            row.name: (row.type, bool(row.notnull))
            for row in connection.execute(text("PRAGMA table_info(job_run)"))
        }
        indexes = connection.execute(text("PRAGMA index_info(ix_job_run_job_source_started)"))
        indexed_columns = [row.name for row in indexes]

    assert set(columns) == {
        "id",
        "job",
        "source_id",
        "started_at",
        "finished_at",
        "status",
        "items_new",
        "error_code",
    }
    assert columns["source_id"][1] is False
    assert columns["finished_at"][1] is False
    assert columns["error_code"][1] is False
    assert columns["started_at"][1] is True
    assert indexed_columns == ["job", "source_id", "started_at"]


def test_the_table_rejects_a_status_that_is_not_running_ok_or_error(engine: Engine) -> None:
    with Session(engine) as session:
        session.add(JobRun(job="capture", started_at=START, status="done"))
        with pytest.raises(IntegrityError):
            session.commit()


def test_datetimes_are_stored_as_utc_without_a_zone_and_read_back_as_utc(
    engine: Engine,
) -> None:
    # An aware value in another zone: the same instant as START.
    seed_run(engine, datetime(2026, 12, 1, 3, 0, tzinfo=UTC_MINUS_FIVE))
    with engine.connect() as connection:
        connection.execute(
            text(
                "INSERT INTO job_run (id, job, started_at, status) "
                "VALUES ('raw', 'retention', '2026-12-01 08:00:00.000000', 'ok')"
            )
        )
        connection.commit()

    stored = {run.job: run for run in stored_runs(engine)}

    assert stored["capture"].started_at == START
    assert stored["capture"].started_at.utcoffset() == timedelta(0)
    assert stored["retention"].started_at == START
    assert stored["retention"].started_at.utcoffset() == timedelta(0)
    with sqlite3.connect(engine.url.database or "") as raw:
        [(text_value,)] = raw.execute("SELECT started_at FROM job_run WHERE job = 'capture'")
    assert text_value.startswith("2026-12-01 08:00:00")
