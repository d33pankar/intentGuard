import uuid

from django.test import Client


def test_request_id_header_is_echoed(client: Client) -> None:
    res = client.get("/api/v1/health")
    assert res.status_code == 200
    assert uuid.UUID(res["X-Request-Id"])


def test_incoming_request_id_is_preserved(client: Client) -> None:
    res = client.get("/api/v1/health", headers={"X-Request-ID": "abc-123"})
    assert res["X-Request-Id"] == "abc-123"
