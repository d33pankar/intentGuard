import pytest

from intentguard.core import health


@pytest.mark.django_db
def test_readiness_is_ok_on_a_migrated_database() -> None:
    ok, checks = health.readiness()
    assert ok is True
    assert checks == {"database": "ok", "role": "ok", "migrations": "ok", "queue": "ok"}


def test_readiness_reports_failures_without_raising(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> str:
        raise RuntimeError("down")

    monkeypatch.setattr(health, "CHECKS", (("database", boom), ("queue", lambda: "missing")))
    ok, checks = health.readiness()
    assert ok is False
    assert checks == {"database": "error: RuntimeError", "queue": "missing"}
