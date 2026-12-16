import uuid
from datetime import datetime
from enum import StrEnum

from sqlmodel import Field, SQLModel


class JobStatus(StrEnum):
    RUNNING = "running"
    OK = "ok"
    ERROR = "error"


class JobRun(SQLModel, table=True):
    """One execution of a scheduled job. The CHECK on `status` and the index live in the
    migration, which is what creates the table.

    Datetimes are UTC: SQLModel stores them without a timezone and reads them back as UTC,
    and refuses a naive value.
    """

    __tablename__ = "job_run"

    id: str = Field(default_factory=lambda: uuid.uuid4().hex, primary_key=True)
    job: str
    source_id: str | None = None
    started_at: datetime
    finished_at: datetime | None = None
    status: str = JobStatus.RUNNING
    items_new: int = 0
    # BR-SEC-006: a code such as `fetch_timeout`, never a message.
    error_code: str | None = None
