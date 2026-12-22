import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import Engine, func
from sqlmodel import Session, col, select

from atalaya_core.jobs.models import JobRun, JobStatus

logger = logging.getLogger(__name__)

CHECK_INTERVAL = timedelta(seconds=60)

JOB_FAILED = "job_failed"
INTERRUPTED = "interrupted"
SCHEDULER_ERROR = "scheduler_error"


class JobKind(StrEnum):
    CAPTURE = "capture"
    RETENTION = "retention"
    PRIORITY = "priority"
    JUDGMENT = "judgment"


@dataclass(frozen=True)
class JobResult:
    """What a job reports when it returns. A result with an `error_code` ends the run as
    `error` and keeps `items_new`, for jobs that fail after storing part of their items."""

    items_new: int = 0
    error_code: str | None = None


class JobError(Exception):
    """A failure a job expects. Carries only a code: never a message with content."""

    def __init__(self, error_code: str) -> None:
        super().__init__(error_code)
        self.error_code = error_code


type JobKey = tuple[JobKind, str | None]


@dataclass(frozen=True)
class Job:
    """A scheduled job. `source_id` is null for jobs that cover every source."""

    kind: JobKind
    source_id: str | None
    period: timedelta
    run: Callable[[], Awaitable[JobResult]]

    @property
    def key(self) -> JobKey:
        return (self.kind, self.source_id)


class DuplicateJobError(Exception):
    """Two jobs share the same kind and source."""


@dataclass(frozen=True)
class _InFlight:
    task: asyncio.Task[None]
    run_id: str


def utc_now() -> datetime:
    return datetime.now(UTC)


@contextmanager
def _logged_failures() -> Iterator[None]:
    # The scheduler must outlive any single failure, so it logs a code and carries on.
    # BR-SEC-006: never the message or the traceback, which can carry paths or content.
    try:
        yield
    except Exception:
        logger.error("scheduler_error error_code=%s", SCHEDULER_ERROR)


class Scheduler:
    """Runs jobs inside the `api` process.

    A job is overdue when the `started_at` of its latest `JobRun` is older than its period,
    or when it never ran. An overdue job runs once, however many periods it missed.
    `clock` returns the current time in UTC.
    """

    def __init__(
        self,
        engine: Engine,
        jobs: Sequence[Job],
        clock: Callable[[], datetime] = utc_now,
        check_interval: timedelta = CHECK_INTERVAL,
    ) -> None:
        keys = [job.key for job in jobs]
        if len(set(keys)) != len(keys):
            raise DuplicateJobError("duplicate_job")
        self._engine = engine
        self._jobs = list(jobs)
        self._clock = clock
        self._check_interval = check_interval
        self._in_flight: dict[JobKey, _InFlight] = {}
        self._loop_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        with _logged_failures():
            self._close_orphans()
        await self.check()
        self._loop_task = asyncio.create_task(self._loop())
        logger.info("scheduler_started jobs=%d", len(self._jobs))

    async def stop(self) -> None:
        in_flight = list(self._in_flight.values())
        tasks = [flight.task for flight in in_flight]
        if self._loop_task is not None:
            tasks.append(self._loop_task)
            self._loop_task = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._in_flight.clear()
        # A cancelled task that never got to run cannot close its own row.
        for flight in in_flight:
            self._interrupt(flight.run_id)
        logger.info("scheduler_stopped")

    async def check(self) -> None:
        """Start every overdue job that is not already running. Never raises."""
        now = self._clock()
        for job in self._jobs:
            with _logged_failures():
                self._start_if_due(job, now)

    async def _loop(self) -> None:
        # `start()` already made the first check.
        while True:
            await asyncio.sleep(self._check_interval.total_seconds())
            await self.check()

    def _start_if_due(self, job: Job, now: datetime) -> None:
        if not self._is_due(job, now):
            return
        if job.key in self._in_flight:
            logger.info(
                "job_skipped job=%s source_id=%s reason=still_running", job.kind, job.source_id
            )
            return
        run_id = self._open_run(job, now)
        task = asyncio.create_task(self._run(job, run_id))
        self._in_flight[job.key] = _InFlight(task, run_id)
        logger.info("job_started job=%s source_id=%s run_id=%s", job.kind, job.source_id, run_id)

    def _is_due(self, job: Job, now: datetime) -> bool:
        source = (
            col(JobRun.source_id).is_(None)
            if job.source_id is None
            else col(JobRun.source_id) == job.source_id
        )
        with Session(self._engine) as session:
            latest = session.exec(
                select(func.max(JobRun.started_at)).where(JobRun.job == job.kind, source)
            ).one()
        return latest is None or now - latest > job.period

    def _open_run(self, job: Job, now: datetime) -> str:
        run = JobRun(job=job.kind, source_id=job.source_id, started_at=now)
        with Session(self._engine) as session:
            session.add(run)
            session.commit()
            return run.id

    async def _run(self, job: Job, run_id: str) -> None:
        try:
            result = await self._execute(job)
            with _logged_failures():
                self._finish(run_id, result)
                logger.log(
                    logging.WARNING if result.error_code else logging.INFO,
                    "job_finished job=%s source_id=%s run_id=%s items_new=%d error_code=%s",
                    job.kind,
                    job.source_id,
                    run_id,
                    result.items_new,
                    result.error_code,
                )
        finally:
            self._in_flight.pop(job.key, None)

    @staticmethod
    async def _execute(job: Job) -> JobResult:
        try:
            return await job.run()
        except JobError as error:
            return JobResult(error_code=error.error_code)
        except Exception:
            return JobResult(error_code=JOB_FAILED)

    def _close_orphans(self) -> None:
        # Rows left `running` by a process that died before it could close them.
        with Session(self._engine) as session:
            run_ids = session.exec(
                select(JobRun.id).where(col(JobRun.status) == JobStatus.RUNNING)
            ).all()
        for run_id in run_ids:
            self._interrupt(run_id)

    def _interrupt(self, run_id: str) -> None:
        with _logged_failures():
            if self._finish(run_id, JobResult(error_code=INTERRUPTED)):
                logger.warning("job_interrupted run_id=%s error_code=%s", run_id, INTERRUPTED)

    def _finish(self, run_id: str, result: JobResult) -> bool:
        """Close a `running` row. False when there is nothing to close."""
        with Session(self._engine) as session:
            run = session.get(JobRun, run_id)
            if run is None or run.status != JobStatus.RUNNING:
                return False
            run.finished_at = self._clock()
            run.status = JobStatus.ERROR if result.error_code else JobStatus.OK
            run.items_new = result.items_new
            run.error_code = result.error_code
            session.add(run)
            session.commit()
        return True
