"""`core.throttling.ActorRateThrottle`: one count per caller of an organization.

One throttle instance serves every request of its route, on many threads, so a check
keeps everything it computes in locals: two callers checked at once are each counted
under their own key. Counts live in a cache of their own, which other cache traffic
(allauth's rate limits) cannot cull.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from django.core.cache import cache, caches
from django.http import HttpRequest
from django.test import RequestFactory, override_settings

from intentguard.core.throttling import ActorRateThrottle

ORG = SimpleNamespace(pk=uuid.uuid7())
LIMITED = {"read": "2/min", "write": "2/min", "export": "2/min"}


def _request(membership_id: uuid.UUID) -> HttpRequest:
    request = RequestFactory().get("/api/v1/orgs/current/audit-events")
    request.org = ORG  # type: ignore[attr-defined]
    request.membership = SimpleNamespace(pk=membership_id)  # type: ignore[attr-defined]
    return request


@pytest.fixture(autouse=True)
def _empty_caches() -> None:
    caches["throttle"].clear()
    cache.clear()


def _count(throttle: ActorRateThrottle, request: HttpRequest) -> int:
    key = throttle.get_cache_key(request)
    assert key is not None
    return len(throttle.cache.get(key, []))


@override_settings(THROTTLE_RATES=LIMITED)
def test_two_callers_checked_at_once_are_counted_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bob's check runs while Alice's is between reading her count and writing it, as a
    thread switch would interleave them on the shared instance."""
    throttle = ActorRateThrottle("read")
    alice, bob = _request(uuid.uuid7()), _request(uuid.uuid7())
    alice_key = throttle.get_cache_key(alice)
    read = throttle.cache.get
    interleaved: list[bool] = []

    def read_then_let_bob_in(key: str, default: object = None) -> object:
        value = read(key, default)
        if key == alice_key and not interleaved:
            interleaved.append(True)
            assert throttle.allow_request(bob)
        return value

    monkeypatch.setattr(throttle.cache, "get", read_then_let_bob_in)

    assert throttle.allow_request(alice)

    monkeypatch.undo()
    assert interleaved
    assert (_count(throttle, alice), _count(throttle, bob)) == (1, 1)


@override_settings(THROTTLE_RATES=LIMITED)
def test_a_refused_caller_is_told_when_to_retry() -> None:
    throttle = ActorRateThrottle("read")
    alice = _request(uuid.uuid7())

    assert throttle.allow_request(alice) and throttle.allow_request(alice)
    assert not throttle.allow_request(alice)

    wait = throttle.wait()
    assert wait is not None and 0 < wait <= 60


@override_settings(THROTTLE_RATES=LIMITED)
def test_other_cache_traffic_does_not_reset_a_count() -> None:
    """Django's default LocMem cache keeps 300 entries and culls a third when full; the
    throttle's own cache is not that one."""
    throttle = ActorRateThrottle("read")
    alice = _request(uuid.uuid7())
    assert throttle.allow_request(alice) and throttle.allow_request(alice)

    for n in range(400):
        cache.set(f"unrelated-{n}", n)

    assert not throttle.allow_request(alice)


def test_a_request_with_no_organization_is_not_counted() -> None:
    """Before session or key auth has named a caller, nothing is counted: an endpoint
    open to anonymous callers needs a throttle of its own."""
    request = RequestFactory().get("/api/v1/health")

    assert ActorRateThrottle("read").get_cache_key(request) is None
