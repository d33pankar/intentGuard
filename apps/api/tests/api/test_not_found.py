from django.test import Client


def test_unknown_api_path_is_a_404_not_a_500(client: Client) -> None:
    """A 4xx response goes through django-structlog's status logging; it must not crash."""
    res = client.get("/api/v1/does-not-exist")
    assert res.status_code == 404


def test_unknown_internal_path_is_a_404(client: Client) -> None:
    assert client.get("/internal/nope").status_code == 404
