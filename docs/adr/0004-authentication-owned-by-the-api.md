# ADR-0004: Authentication owned by the API

Status: accepted · Date: 2026-10-29

## Context
Backend logic must be Python. The web app is Next.js; integrations use API keys.

## Decision
Django sessions in an httpOnly cookie for the browser, django-allauth headless (browser client) for login, verification, password reset, MFA and later SSO; invitations are an `orgs` feature (single-use emailed token, open signup closed); our own hashed API keys with a Django Ninja auth class; organization roles in a membership table. Next.js forwards the cookie and sends the CSRF header.

## Consequences
No hand-written authentication code; instant session revocation; one identity in Python.

## Note (2026-11-01)
Session auth checks CSRF only on requests that carry the session cookie.
Ninja's `SessionAuth` checks CSRF before it reads its cookie and raises a
403 when the check fails, and Ninja's auth loop stops at the first auth
class that raises, so an integrator's API-key write, sent without cookies
or a CSRF token, was refused before the API-key class ran.
`core/auth.py::SessionAuth` steps aside when the request carries no session
cookie (`SESSION_COOKIE_NAME`, read per request: `__Host-ig_session` in
production over HTTPS) and checks CSRF exactly as before when it does,
whatever else the request carries. API-key requests therefore need no CSRF
token, and a cookie-less write without a valid key gets 401. Putting the
API-key class first was rejected: an invalid key would then get the CSRF
403 instead of 401, and a session cookie sent beside any valid key would
skip the check while the request acted as the member.
`POST /invitations/accept` has no auth class and checks CSRF itself.
`tests/api/test_api_key_csrf.py` sends every write that accepts API keys
without cookies or token (`KEY_WRITES`) and fails when a new one is not
listed.
