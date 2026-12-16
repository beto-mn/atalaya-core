from importlib.metadata import version

from fastapi.testclient import TestClient


def test_health_returns_ok_and_package_version(client: TestClient) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": version("atalaya-core")}
