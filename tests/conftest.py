from collections.abc import Callable, Iterator
from contextlib import ExitStack
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from atalaya_core.config import Settings
from atalaya_core.main import create_app


@pytest.fixture(autouse=True)
def _temporary_db_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # No test can reach the real database by building `Settings()` or an app without
    # an explicit path.
    monkeypatch.setenv("ATALAYA_DB_PATH", str(tmp_path / "default.db"))


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(db_path=tmp_path / "atalaya.db")


@pytest.fixture
def make_client() -> Iterator[Callable[[FastAPI], TestClient]]:
    """Build every TestClient here. Entering it runs the app lifespan (migrations)."""
    with ExitStack() as stack:

        def _make_client(app: FastAPI) -> TestClient:
            return stack.enter_context(TestClient(app))

        yield _make_client


@pytest.fixture
def client(settings: Settings, make_client: Callable[[FastAPI], TestClient]) -> TestClient:
    return make_client(create_app(settings))
