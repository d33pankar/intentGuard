import pytest
from ninja.testing import TestClient


def test_health_returns_envelope(api_client: TestClient) -> None:
    res = api_client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    assert body["data"]["status"] == "ok"
    assert set(body) == {"success", "data", "error", "meta"}


@pytest.mark.django_db
def test_ready_reports_checks(api_client: TestClient) -> None:
    res = api_client.get("/ready")
    assert res.status_code == 200, res.json()
    checks = res.json()["data"]["checks"]
    assert checks == {"database": "ok", "role": "ok", "migrations": "ok", "queue": "ok"}


def test_openapi_document_is_served(api_client: TestClient) -> None:
    res = api_client.get("/openapi.json")
    assert res.status_code == 200
    doc = res.json()
    assert doc["info"]["title"] == "IntentGuard API"
    assert "/api/v1/health" in doc["paths"]
