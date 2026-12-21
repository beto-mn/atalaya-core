import asyncio
import io
import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from time import struct_time
from typing import Any
from urllib.parse import urlencode, urljoin

import feedparser
import httpx
from sqlalchemy import Engine

from atalaya_core.config import Settings
from atalaya_core.jobs.scheduler import Job, JobError, JobKind, JobResult, utc_now
from atalaya_core.radar.models import CapturedItem
from atalaya_core.radar.recompute import NoJudgment, RelevanceLookup
from atalaya_core.radar.sources import Source, SourceKind, SourcesError, load_sources
from atalaya_core.radar.store import store_items
from atalaya_core.radar.urls import is_http_url, normalize_url

logger = logging.getLogger(__name__)

FETCH_TIMEOUT_S = 20.0
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
EXCERPT_MAX_CHARS = 500
USER_AGENT = "Atalaya-feed-reader/0.1"
TRENDS_EXPLORE_URL = "https://trends.google.com/trends/explore"

FETCH_TIMEOUT = "fetch_timeout"
FETCH_ERROR = "fetch_error"
HTTP_STATUS = "http_status"
RESPONSE_TOO_LARGE = "response_too_large"
PARSE_ERROR = "parse_error"
PRIORITY_FAILED = "priority_failed"

_DURATION = re.compile(r"^\d{1,9}(:\d{1,9}){0,2}$")


class InvalidEntryError(ValueError):
    """A feed entry that cannot become an item. It never carries the entry's content."""


async def fetch_feed(client: httpx.AsyncClient, url: str) -> bytes:
    """Download a feed. Raises `JobError` with `fetch_timeout`, `http_status`,
    `response_too_large` or `fetch_error`.

    The timeout covers the whole download, so a server that sends a byte at a time cannot
    hold the job. The size limit counts the bytes after decompression.
    """
    try:
        async with asyncio.timeout(FETCH_TIMEOUT_S), client.stream("GET", url) as response:
            if not response.is_success:
                raise JobError(HTTP_STATUS)
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
                raise JobError(RESPONSE_TOO_LARGE)
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > MAX_RESPONSE_BYTES:
                    raise JobError(RESPONSE_TOO_LARGE)
            return bytes(body)
    except (TimeoutError, httpx.TimeoutException):
        raise JobError(FETCH_TIMEOUT) from None
    except httpx.HTTPError:
        raise JobError(FETCH_ERROR) from None


async def parse_feed(body: bytes) -> tuple[list[dict[str, Any]], str | None]:
    """Entries and language of a feed. Raises `JobError(parse_error)` when `body` is not a feed.

    The bytes go in a stream: feedparser treats a bare `bytes` value as a file name first.
    It runs in a thread because parsing a large feed would block the event loop.
    """
    parsed = await asyncio.to_thread(feedparser.parse, io.BytesIO(body))
    if not parsed.get("version"):
        raise JobError(PARSE_ERROR)
    return list(parsed.entries), parsed.feed.get("language")


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _plain_text(markup: str) -> str:
    extractor = _TextExtractor()
    extractor.feed(markup)
    extractor.close()
    return " ".join("".join(extractor.parts).split())


def _clean(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    return " ".join(value.split()) or None


def _utc(moment: struct_time | None) -> datetime | None:
    # feedparser already converts every date it understands to UTC. One it reads but that
    # `datetime` cannot hold (year 10000 after the offset is applied) counts as unreadable.
    if not moment:
        return None
    try:
        return datetime(*moment[:6], tzinfo=UTC)
    except ValueError:
        return None


def _duration_s(value: object) -> int | None:
    if not isinstance(value, str) or not _DURATION.match(value.strip()):
        return None
    seconds = 0
    for part in value.strip().split(":"):
        seconds = seconds * 60 + int(part)
    return seconds


def _format_of(entry: dict[str, Any]) -> str:
    is_audio = any(
        str(enclosure.get("type", "")).lower().startswith("audio/")
        for enclosure in entry.get("enclosures", [])
    )
    return "podcast" if is_audio else "article"


def _entry_url(source: Source, entry: dict[str, Any]) -> str:
    link = _clean(entry.get("link"))
    if source.url is None or link is None:
        raise InvalidEntryError("entry has no link")
    url = urljoin(source.url, link)
    if not is_http_url(url):
        raise InvalidEntryError("entry link is not an http URL")
    return url


def _trend_url(term: str, source: Source) -> str:
    # Every entry of the real feed carries the same `<link>` (the feed itself), so the URL
    # is built from the term. The country comes from the source `market`: it is always
    # present and validated, while the `geo` of the feed URL may be absent or differ.
    if source.market is None:
        raise InvalidEntryError("trends source has no market")
    return f"{TRENDS_EXPLORE_URL}?{urlencode({'q': term, 'geo': source.market.upper()})}"


def entry_to_item(
    source: Source, entry: dict[str, Any], language: str | None, captured_at: datetime
) -> CapturedItem:
    """Map one feed entry to an item. Raises `InvalidEntryError` when it cannot be mapped.

    Text is kept as text: nothing in the entry is interpreted. Images and news items of a
    Trends entry are not read.
    """
    if source.platform is None:
        raise InvalidEntryError("source has no platform")
    is_trend = source.kind is SourceKind.TRENDS
    title = _clean(entry.get("title"))
    if is_trend:
        if title is None:
            raise InvalidEntryError("trend has no term")
        url = _trend_url(title, source)
    else:
        url = _entry_url(source, entry)
    excerpt = _plain_text(entry.get("summary") or "")[:EXCERPT_MAX_CHARS]
    try:
        url_normalized = normalize_url(url)
    except ValueError:
        raise InvalidEntryError("entry link cannot be normalized") from None
    return CapturedItem(
        source_id=source.id,
        platform=source.platform,
        market=source.market,
        account=None if is_trend else source.account,
        url=url,
        url_normalized=url_normalized,
        title=title,
        excerpt=excerpt or None,
        format="trend" if is_trend else _format_of(entry),
        approx_traffic=_clean(entry.get("ht_approx_traffic")) if is_trend else None,
        duration_s=None if is_trend else _duration_s(entry.get("itunes_duration")),
        language=language,
        published_at=_utc(entry.get("published_parsed") or entry.get("updated_parsed")),
        captured_at=captured_at,
        origin="auto",
        expires_at=(
            None
            if source.retention_days is None
            else captured_at + timedelta(days=source.retention_days)
        ),
    )


async def capture_source(
    source: Source,
    engine: Engine,
    client: httpx.AsyncClient,
    settings: Settings,
    relevance: RelevanceLookup,
    clock: Callable[[], datetime] = utc_now,
) -> JobResult:
    """Capture one feed: download, map every entry, store what is new and recompute the
    priority score of every stored item as of this run's `captured_at`.

    An entry that cannot be mapped is skipped and the run ends with `parse_error`, keeping
    the items it did store (BR-RAD-004). A recompute that fails leaves its item stored without
    a new score and the run ends with `priority_failed`, unless entries were also skipped:
    then `parse_error` wins. The store runs in a thread: it may wait for the SQLite write lock,
    and that wait must not stop the event loop.
    """
    if source.url is None:
        raise JobError(PARSE_ERROR)
    body = await fetch_feed(client, source.url)
    entries, language = await parse_feed(body)
    captured_at = clock()
    items: list[CapturedItem] = []
    skipped = 0
    for entry in entries:
        try:
            items.append(entry_to_item(source, entry, language, captured_at))
        except InvalidEntryError:
            skipped += 1
    if skipped:
        logger.warning("radar_entries_skipped source_id=%s count=%d", source.id, skipped)
    result = await asyncio.to_thread(store_items, engine, items, captured_at, settings, relevance)
    if result.priority_failed:
        logger.warning(
            "radar_priority_failed source_id=%s count=%d", source.id, result.priority_failed
        )
    error_code = None
    if skipped:
        error_code = PARSE_ERROR
    elif result.priority_failed:
        error_code = PRIORITY_FAILED
    return JobResult(items_new=result.inserted, error_code=error_code)


def _capture_job(
    source: Source,
    engine: Engine,
    settings: Settings,
    relevance: RelevanceLookup,
    transport: httpx.AsyncBaseTransport | None,
) -> Job:
    async def run() -> JobResult:
        # One client, and one request, per run: no cookie jar outlives a request. The
        # environment is ignored, so proxies and `.netrc` credentials are never used.
        async with httpx.AsyncClient(
            transport=transport,
            headers={"User-Agent": USER_AGENT},
            timeout=FETCH_TIMEOUT_S,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            return await capture_source(source, engine, client, settings, relevance)

    return Job(JobKind.CAPTURE, source.id, source.period, run)


def rss_jobs(
    settings: Settings,
    engine: Engine,
    transport: httpx.AsyncBaseTransport | None = None,
    relevance: RelevanceLookup | None = None,
) -> list[Job]:
    """One capture job per `rss` or `trends` source of the sources file.

    A missing or invalid file gives no jobs and a log line: the app still starts.
    `transport` lets tests replace the network. `relevance` defaults to `NoJudgment`.
    """
    lookup = NoJudgment() if relevance is None else relevance
    try:
        sources = load_sources(settings.radar_sources_path)
    except SourcesError as error:
        # An unset variable is a valid setup (no radar), not an error.
        unconfigured = settings.radar_sources_path is None
        logger.log(
            logging.WARNING if unconfigured else logging.ERROR,
            "radar_sources_failed error_code=%s",
            error.error_code,
        )
        return []
    return [
        _capture_job(source, engine, settings, lookup, transport)
        for source in sources
        if source.kind in (SourceKind.RSS, SourceKind.TRENDS)
    ]
