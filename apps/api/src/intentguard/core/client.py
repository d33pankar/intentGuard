"""The client's address: one answer, for everything that needs one (ADR-0040).

Behind the reverse proxy every connection comes from the proxy, so the peer's address says
nothing, and `X-Forwarded-For` says whatever the client wrote into it. Caddy works the
address out (a forwarding header counts only when one of our own proxies sent it) and writes
it into one header, over whatever the request carried; `TRUSTED_CLIENT_IP_HEADER` names that
header, and allauth reads it for its limits (`ALLAUTH_TRUSTED_CLIENT_IP_HEADER`). This module
asks allauth's adapter, so a log line, and any limit of ours, names the address the login
limit counted. Unset (the host dev loop, the tests) the answer is the peer's address.
"""

from __future__ import annotations

from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.http import HttpRequest


def client_address(request: HttpRequest) -> str | None:
    """The address of the client behind `request`, or None when it cannot be told: the
    header is named and the request lacks it, or its value is no address. Callers that
    count by address refuse such a request; nothing here guesses another."""
    from allauth.account.adapter import get_adapter  # the app registry is ready by now

    try:
        address: str = get_adapter().get_client_ip(request)
    except PermissionDenied, ImproperlyConfigured:
        return None
    return address
