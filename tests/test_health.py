import logging
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from atalaya_core.config import Settings
from atalaya_core.db import create_db_engine
from atalaya_core.main import create_app


def test_health_returns_ok_package_version_and_database_ok(client: TestClient) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": version("atalaya-core"), "database": "ok"}


def test_health_reports_database_unavailable_without_leaking_the_path(
    settings: Settings,
    make_client: Callable[[FastAPI], TestClient],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app(settings)
    client = make_client(app)
    # A real engine whose file cannot be opened: its parent directory does not exist.
    app.state.engine = create_db_engine(tmp_path / "missing" / "atalaya.db")

    with caplog.at_level(logging.DEBUG):
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "version": version("atalaya-core"),
        "database": "unavailable",
    }
    assert str(tmp_path) not in response.text
    assert str(tmp_path) not in caplog.text
    assert "health_check_failed error_code=database_unavailable" in caplog.text
