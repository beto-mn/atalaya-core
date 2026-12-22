import uuid
from datetime import datetime

from sqlmodel import Field, SQLModel

from atalaya_core.radar.priority import PriorityStatus


class CapturedItem(SQLModel, table=True):
    """One post, video, article or trend stored by the radar. The CHECK constraints, the
    unique key on `url_normalized` and the indexes live in the migration, which is what
    creates the table.

    Datetimes are UTC: SQLModel stores them without a timezone, reads them back as UTC and
    refuses a naive value.
    """

    __tablename__ = "captured_item"

    id: str = Field(default_factory=lambda: uuid.uuid4().hex, primary_key=True)
    source_id: str
    platform: str
    market: str | None = None
    account: str | None = None
    url: str
    url_normalized: str
    title: str | None = None
    excerpt: str | None = None
    format: str | None = None
    # Text as the source writes it, for example `500+`. Only trend items have it.
    approx_traffic: str | None = None
    duration_s: int | None = None
    language: str | None = None
    published_at: datetime | None = None
    captured_at: datetime
    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    metrics_read_at: datetime | None = None
    outlier_ratio: float | None = None
    origin: str
    note: str | None = None
    state: str = "unreviewed"
    state_changed_at: datetime | None = None
    expires_at: datetime | None = None
    # The priority score (docs/domain/calculations.md), stored as the dashboard shows it.
    performance_score: float | None = None
    priority_score: float | None = None
    priority_status: str = PriorityStatus.PENDING_JUDGMENT
    priority_computed_at: datetime | None = None


class ItemJudgment(SQLModel, table=True):
    """One AI judgment of an item. Rows are only added, never changed: a new prompt version
    adds a row and the latest one is the current judgment. `item_id` has no foreign key, so a
    judgment outlives its item. The CHECK on `relevance` and the index live in the migration.

    Datetimes are UTC: SQLModel stores them without a timezone, reads them back as UTC and
    refuses a naive value.
    """

    __tablename__ = "item_judgment"

    id: str = Field(default_factory=lambda: uuid.uuid4().hex, primary_key=True)
    item_id: str
    relevance: float
    pillar: str
    reason: str
    model: str
    prompt_version: str
    judged_at: datetime
