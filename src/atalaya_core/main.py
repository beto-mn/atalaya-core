import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from atalaya_core.api import health
from atalaya_core.config import Settings
from atalaya_core.db import MIGRATION_FAILED, MigrationError, create_db_engine, run_migrations
from atalaya_core.errors import install_error_handlers

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    logging.getLogger("atalaya_core").setLevel(settings.log_level)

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
            yield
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
    app.include_router(health.router)
    return app
