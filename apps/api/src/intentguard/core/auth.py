"""Session auth (cookie + CSRF) for the web app. API-key auth lives in `orgs.auth`."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.http import HttpRequest
from ninja.security import SessionAuth as NinjaSessionAuth


class SessionAuth(NinjaSessionAuth):
    """Ninja's session auth, checking CSRF whenever a session could authenticate.

    A cross-site forgery always carries the victim's session cookie, so a request with
    that cookie is CSRF-checked exactly as Ninja checks it, whatever else it carries.
    Without the cookie the request cannot be session-authenticated (the session comes
    from that cookie alone; HEADLESS_CLIENTS is ("browser",), so no session token), and
    this class steps aside for the next auth class. Ninja's own class checks CSRF first,
    cookie or not, and raises a 403 when the check fails; Ninja's auth loop stops at the
    first class that raises, so it refused every cookie-less API-key write before
    `api_key_auth` ran.

    The cookie name is read per request: Ninja's `param_name` froze SESSION_COOKIE_NAME
    when `ninja.security.session` was imported. The class keeps Ninja's name, which
    names the OpenAPI security scheme (and so the generated client's).
    """

    def __call__(self, request: HttpRequest) -> Any | None:
        if settings.SESSION_COOKIE_NAME not in request.COOKIES:
            return None
        return super().__call__(request)


session_auth = SessionAuth()
