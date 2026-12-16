from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Protocol

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from atalaya_core.config import Settings
from atalaya_core.db import create_db_engine, run_migrations
from atalaya_core.main import create_app

DASHBOARD_URL = "http://localhost:9000"
LOOPBACK_SOURCE = "127.0.0.1"


class ClientFactory(Protocol):
    def __call__(
        self,
        app: FastAPI,
        *,
        source: str = LOOPBACK_SOURCE,
        base_url: str = DASHBOARD_URL,
        headers: dict[str, str] | None = None,
    ) -> TestClient: ...


@pytest.fixture(autouse=True)
def _temporary_db_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # No test can reach the real database by building `Settings()` or an app without
    # an explicit path.
    monkeypatch.setenv("ATALAYA_DB_PATH", str(tmp_path / "default.db"))


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(db_path=tmp_path / "atalaya.db")


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    """A migrated SQLite database of its own, for tests that use the engine directly."""
    engine = create_db_engine(tmp_path / "engine.db")
    run_migrations(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def make_client() -> Iterator[ClientFactory]:
    """Build every TestClient here. Entering it runs the app lifespan (migrations).

    By default the client looks like the dashboard: loopback source and an allowed `Host`.
    Pass `source`, `base_url` or `headers` to test the request checks.
    """
    with ExitStack() as stack:

        def _make_client(
            app: FastAPI,
            *,
            source: str = LOOPBACK_SOURCE,
            base_url: str = DASHBOARD_URL,
            headers: dict[str, str] | None = None,
        ) -> TestClient:
            return stack.enter_context(
                TestClient(app, base_url=base_url, client=(source, 50000), headers=headers)
            )

        yield _make_client


@pytest.fixture
def client(settings: Settings, make_client: ClientFactory) -> TestClient:
    return make_client(create_app(settings))
