from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlmodel import Session, col, select

from atalaya_core.jobs.models import JobRun, JobStatus
from atalaya_core.jobs.scheduler import JobKind
from atalaya_core.radar.sources import Source, SourceKind

type LastStatus = Literal["ok", "error", "never"]


@dataclass(frozen=True)
class LastCapture:
    """How the latest finished capture of a source went."""

    last_run_at: datetime | None
    last_status: LastStatus
    error_code: str | None


NEVER_CAPTURED = LastCapture(last_run_at=None, last_status="never", error_code=None)


def last_capture(session: Session, source: Source) -> LastCapture:
    """The latest finished capture run of the source. A run still `running` is skipped.

    The `manual` source has no capture job, so it is always `never`.
    """
    if source.kind is SourceKind.MANUAL:
        return NEVER_CAPTURED
    run = session.exec(
        select(JobRun)
        .where(
            col(JobRun.job) == JobKind.CAPTURE,
            col(JobRun.source_id) == source.id,
            col(JobRun.status) != JobStatus.RUNNING,
        )
        .order_by(col(JobRun.finished_at).desc(), col(JobRun.started_at).desc())
        .limit(1)
    ).first()
    if run is None:
        return NEVER_CAPTURED
    status: LastStatus = "ok" if run.status == JobStatus.OK else "error"
    return LastCapture(last_run_at=run.finished_at, last_status=status, error_code=run.error_code)
