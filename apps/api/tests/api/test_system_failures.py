import pytest
from ninja.testing import TestClient

from intentguard.core import api as system_api


def test_ready_returns_503_envelope_when_a_check_fails(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(system_api, "readiness", lambda: (False, {"database": "error: Boom"}))
    res = api_client.get("/ready")
    assert res.status_code == 503
    body = res.json()
    assert body["success"] is False
    assert body["error"]["code"] == "not_ready"
    assert "database=error: Boom" in body["error"]["detail"]
