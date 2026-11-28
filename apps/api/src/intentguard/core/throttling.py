"""Per-caller request rates for the endpoints added from Phase 2 on (09's rules).

`ActorRateThrottle` counts each caller of an organization, a member or an API key,
on its own, at the rate `settings.THROTTLE_RATES` gives its scope ("read", "write"
or "export"). It counts only callers that session or key auth has named, so an
endpoint open to anonymous callers needs a throttle of its own. Counts live in the
"throttle" cache, which is per process (a cache shared between processes is Phase 5).
A refused request reaches the `Throttled` handler (429, `rate_limited`); Ninja adds
`Retry-After` to that response from `wait()`.
"""

from __future__ import annotations

import time
from contextvars import ContextVar
from typing import Literal, cast

from django.conf import settings
from django.core.cache import caches
from django.core.cache.backends.base import BaseCache
from django.http import HttpRequest
from django.utils.connection import ConnectionProxy
from ninja.throttling import SimpleRateThrottle

type ThrottleScope = Literal["read", "write", "export"]

# Seconds until the refused request's caller may retry, for this request only: one
# throttle instance serves every request of its route, on many threads.
_retry_after: ContextVar[float | None] = ContextVar("throttle_retry_after", default=None)


class ActorRateThrottle(SimpleRateThrottle):
    cache = cast(
        BaseCache, ConnectionProxy(caches, "throttle")
    )  # resolved per thread, as `cache` is

    def __init__(self, scope: ThrottleScope) -> None:
        self.scope = self.rate_scope = scope
        super().__init__(rate=self._configured_rate())

    def _configured_rate(self) -> str:
        rate: str = settings.THROTTLE_RATES[self.rate_scope]
        return rate

    def allow_request(self, request: HttpRequest) -> bool:
        """Count the request in its caller's window. The rate is read each time, so a
        settings change applies at once, and everything else stays in locals: Ninja's
        base class kept the key and the history on the shared instance, where a thread
        switch could count one caller's request under another's key."""
        key = self.get_cache_key(request)
        if key is None:
            return True
        num_requests, duration = self.parse_rate(self._configured_rate())
        if num_requests is None or duration is None:
            return True
        now = time.time()
        window = [moment for moment in self.cache.get(key, []) if moment > now - duration]
        if len(window) >= num_requests:
            _retry_after.set(duration - (now - window[-1]))  # when the oldest leaves
            return False
        self.cache.set(key, [now, *window], duration)
        return True

    def wait(self) -> float | None:
        return _retry_after.get()

    def get_cache_key(self, request: HttpRequest) -> str | None:
        caller = _caller(request)
        return (
            None if caller is None else self.cache_format % {"scope": self.scope, "ident": caller}
        )


def _caller(request: HttpRequest) -> str | None:
    """The organization and the member or key behind the request, as the session
    middleware and key auth left them on it; None before either has run."""
    org = getattr(request, "org", None)
    if org is None:
        return None
    membership = getattr(request, "membership", None)
    if membership is not None:
        return f"{org.pk}:member:{membership.pk}"
    api_key = getattr(request, "api_key", None)
    return None if api_key is None else f"{org.pk}:key:{api_key.pk}"
