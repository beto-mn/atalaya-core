from datetime import timedelta
from enum import StrEnum
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from atalaya_core.radar.urls import is_http_url

SOURCES_MISSING = "sources_missing"
SOURCES_INVALID = "sources_invalid"

MANUAL_SOURCE_ID = "manual"

type Market = Literal["us", "cn", "mx"]
type SourcePlatform = Literal["web", "youtube", "google_trends"]
type Schedule = Literal["daily"]

SCHEDULE_PERIODS: dict[Schedule, timedelta] = {"daily": timedelta(days=1)}


class SourceKind(StrEnum):
    RSS = "rss"
    YOUTUBE = "youtube"
    TRENDS = "trends"
    MANUAL = "manual"


# The platform each kind of source captures from.
_PLATFORM_OF_KIND: dict[SourceKind, SourcePlatform] = {
    SourceKind.RSS: "web",
    SourceKind.YOUTUBE: "youtube",
    SourceKind.TRENDS: "google_trends",
}


class SourcesError(Exception):
    """The sources file cannot be used. Carries only a code: never the path, the driver
    message or the content of the file."""

    def __init__(self, error_code: str) -> None:
        super().__init__(error_code)
        self.error_code = error_code


class Source(BaseModel):
    """A place the radar reads from. It comes from the sources file, not from the database."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9_]{1,64}$")
    name: str = Field(min_length=1)
    kind: SourceKind
    market: Market | None
    platform: SourcePlatform | None
    account: str | None = None
    url: str | None
    schedule: Schedule | None
    retention_days: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _check_fields_of_kind(self) -> Self:
        if self.kind is SourceKind.MANUAL:
            return self
        if self.platform != _PLATFORM_OF_KIND[self.kind]:
            raise ValueError("platform does not match kind")
        if self.market is None or self.schedule is None:
            raise ValueError("market and schedule are required")
        if self.url is None or not is_http_url(self.url):
            raise ValueError("url must be an absolute http or https URL")
        if self.kind is SourceKind.TRENDS and self.account is not None:
            raise ValueError("a trends source has no account")
        return self

    @property
    def period(self) -> timedelta:
        if self.schedule is None:
            raise ValueError("source has no schedule")
        return SCHEDULE_PERIODS[self.schedule]


class _SourcesFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sources: list[Source]


# Every manual capture belongs to this fixed source.
MANUAL_SOURCE = Source(
    id=MANUAL_SOURCE_ID,
    name="Manual capture",
    kind=SourceKind.MANUAL,
    market=None,
    platform=None,
    url=None,
    schedule=None,
)


def load_sources(path: Path | None) -> list[Source]:
    """Read the sources file and add the fixed `manual` source.

    Raises `SourcesError` with `sources_missing` when there is no readable file and with
    `sources_invalid` when its content is not valid.
    """
    if path is None:
        raise SourcesError(SOURCES_MISSING)
    try:
        content = path.read_bytes()
    except OSError:
        raise SourcesError(SOURCES_MISSING) from None
    try:
        sources = _SourcesFile.model_validate_json(content).sources
    except ValidationError:
        raise SourcesError(SOURCES_INVALID) from None
    ids = [source.id for source in sources]
    reserved = MANUAL_SOURCE_ID in ids or any(s.kind is SourceKind.MANUAL for s in sources)
    if reserved or len(set(ids)) != len(ids):
        raise SourcesError(SOURCES_INVALID)
    return [MANUAL_SOURCE, *sources]
