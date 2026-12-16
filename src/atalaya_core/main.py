import logging

from fastapi import FastAPI

from atalaya_core.api import health
from atalaya_core.config import Settings
from atalaya_core.errors import install_error_handlers


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    logging.getLogger("atalaya_core").setLevel(settings.log_level)

    # Docs UIs are disabled: Swagger UI and ReDoc load their assets from an external CDN.
    app = FastAPI(
        title="Atalaya core",
        openapi_url="/api/openapi.json",
        docs_url=None,
        redoc_url=None,
    )
    install_error_handlers(app)
    app.include_router(health.router)
    return app
