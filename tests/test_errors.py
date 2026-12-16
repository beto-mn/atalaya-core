import logging

import pytest
from conftest import ClientFactory
from fastapi import FastAPI
from fastapi.testclient import TestClient

from atalaya_core.config import Settings
from atalaya_core.main import create_app

SENSITIVE_PATH = "/vault/Private/note.md"


def test_unknown_route_returns_not_found_code(client: TestClient) -> None:
    response = client.get("/api/does-not-exist")

    assert response.status_code == 404
    assert response.json() == {"error_code": "not_found"}


def test_wrong_method_returns_method_not_allowed_code(client: TestClient) -> None:
    response = client.post("/api/health", headers={"Origin": "http://localhost:9000"})

    assert response.status_code == 405
    assert response.json() == {"error_code": "method_not_allowed"}


def _app_with_failing_routes(settings: Settings) -> FastAPI:
    app = create_app(settings)

    @app.get("/api/test/boom")
    def boom() -> None:
        raise RuntimeError(SENSITIVE_PATH)

    @app.get("/api/test/items/{item_id}")
    def item(item_id: int) -> dict[str, int]:
        return {"item_id": item_id}

    return app


def test_invalid_input_returns_validation_error_code(
    settings: Settings, make_client: ClientFactory
) -> None:
    client = make_client(_app_with_failing_routes(settings))

    response = client.get("/api/test/items/not-a-number")

    assert response.status_code == 422
    assert response.json() == {"error_code": "validation_error"}


def test_unhandled_exception_returns_internal_error_without_leaking(
    caplog: pytest.LogCaptureFixture,
    settings: Settings,
    make_client: ClientFactory,
) -> None:
    client = make_client(_app_with_failing_routes(settings))

    with caplog.at_level(logging.DEBUG):
        response = client.get("/api/test/boom")

    assert response.status_code == 500
    assert response.json() == {"error_code": "internal_error"}
    assert SENSITIVE_PATH not in response.text
    app_logs = "\n".join(
        record.getMessage() for record in caplog.records if record.name.startswith("atalaya_core")
    )
    assert SENSITIVE_PATH not in caplog.text
    assert "/api/test/boom" not in app_logs
    assert "error_code=internal_error method=GET request_id=" in app_logs
