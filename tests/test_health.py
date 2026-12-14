"""Tests for ClaimTwin AI Milestone 1 foundation endpoints."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from backend.app.config import get_settings
from backend.app.main import app


@pytest.fixture()
def client() -> TestClient:
    """Provide a FastAPI TestClient with a clean settings cache."""
    get_settings.cache_clear()
    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def test_root_endpoint(client: TestClient) -> None:
    """GET / returns welcome metadata and API documentation paths."""
    response = client.get("/")

    assert response.status_code == 200
    payload = response.json()
    assert "message" in payload
    assert "ClaimTwin AI" in payload["message"]
    assert payload["service"] == "ClaimTwin AI"
    assert payload["version"] == "0.1.0"
    assert payload["docs_url"] == "/docs"
    assert payload["redoc_url"] == "/redoc"


def test_health_endpoint(client: TestClient) -> None:
    """GET /health returns JSON health status and UTC timestamp."""
    response = client.get("/health")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    payload = response.json()
    assert payload["status"] == "healthy"
    assert payload["service"] == "ClaimTwin AI"
    assert payload["environment"] == "development"
    parsed_ts = datetime.fromisoformat(payload["timestamp"])
    assert parsed_ts.tzinfo is not None


def test_version_endpoint_defaults(client: TestClient) -> None:
    """GET /version returns expected application and default build/model fields."""
    response = client.get("/version")

    assert response.status_code == 200
    payload = response.json()
    assert payload == {
        "app_name": "ClaimTwin AI",
        "app_version": "0.1.0",
        "git_commit_sha": "unknown",
        "model_version": "unconfigured",
    }


def test_version_endpoint_reads_environment_variables(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /version reflects GIT_COMMIT_SHA and MODEL_VERSION from environment."""
    monkeypatch.setenv("GIT_COMMIT_SHA", "abc1234")
    monkeypatch.setenv("MODEL_VERSION", "extractor-v1")
    get_settings.cache_clear()

    response = client.get("/version")

    assert response.status_code == 200
    payload = response.json()
    assert payload["git_commit_sha"] == "abc1234"
    assert payload["model_version"] == "extractor-v1"


def test_docs_endpoint(client: TestClient) -> None:
    """GET /docs serves the Swagger UI documentation page."""
    response = client.get("/docs")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]

