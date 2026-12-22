import logging
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import Engine

from atalaya_core.api import health, radar
from atalaya_core.config import Settings
from atalaya_core.db import MIGRATION_FAILED, MigrationError, create_db_engine, run_migrations
from atalaya_core.errors import install_error_handlers
from atalaya_core.jobs.registry import registered_jobs
from atalaya_core.jobs.scheduler import Job, Scheduler
from atalaya_core.security import RequestChecksMiddleware

logger = logging.getLogger(__name__)

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
LOG_HANDLER_NAME = "atalaya_stdout"

type JobFactory = Callable[[Settings, Engine], list[Job]]


def _configure_logging(level: str) -> None:
    """Send the `atalaya_core` logs to stdout, once however many apps are created.

    Without a handler the INFO records of the app are lost: uvicorn only configures its own
    loggers. Messages carry ids and codes only (BR-SEC-006), so the format adds nothing else.
    """
    app_logger = logging.getLogger("atalaya_core")
    app_logger.setLevel(level)
    if any(handler.get_name() == LOG_HANDLER_NAME for handler in app_logger.handlers):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.set_name(LOG_HANDLER_NAME)
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    app_logger.addHandler(handler)


def create_app(
    settings: Settings | None = None, job_factory: JobFactory = registered_jobs
) -> FastAPI:
    settings = settings or Settings()
    _configure_logging(settings.log_level)
    # BR-SEC-006: httpx logs the full URL of every request at INFO and httpcore logs the
    # host at DEBUG, and the list of radar sources is private.
    for noisy_logger in ("httpx", "httpcore"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_db_engine(settings.db_path)
        try:
            run_migrations(engine)
        except MigrationError:
            engine.dispose()
            # BR-SEC-006: log only the code, never the path or the driver message.
            logger.error("startup_failed error_code=%s", MIGRATION_FAILED)
            raise
        app.state.engine = engine
        try:
            scheduler = Scheduler(engine, job_factory(settings, engine))
            await scheduler.start()
            try:
                yield
            finally:
                await scheduler.stop()
        finally:
            engine.dispose()

    # Docs UIs are disabled: Swagger UI and ReDoc load their assets from an external CDN.
    app = FastAPI(
        title="Atalaya core",
        openapi_url="/api/openapi.json",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    install_error_handlers(app)
    app.state.radar_sources_path = settings.radar_sources_path
    app.state.timezone = settings.timezone
    app.include_router(health.router)
    app.include_router(radar.router)
    # Added last so it is the outermost middleware and covers every response.
    app.add_middleware(
        RequestChecksMiddleware,
        allowed_networks=settings.allowed_networks,
        allowed_hosts=settings.allowed_hosts,
        allowed_origins=settings.allowed_origins,
        trusted_proxies=settings.trusted_proxies,
    )
    return app
