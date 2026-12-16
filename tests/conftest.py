import pytest
from fastapi.testclient import TestClient

from atalaya_core.config import Settings
from atalaya_core.main import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(Settings()))
