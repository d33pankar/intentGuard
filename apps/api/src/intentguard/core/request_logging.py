"""Request log lines carry the method and the path: never the query string, nor a
secret the path holds.

django-structlog's RequestMiddleware logs `request_started`, `request_finished` and
`request_failed` with `request="<method> <full path>"`. Two parts of that must not be
logged:

- The query string carries what the user typed (a customer search sends a phone,
  email or name in `q`), so it is dropped.
- A path parameter may be a secret (a `{token}`, say), so its text is shown as its
  name. The route the path resolves to says which text that is. No API route takes
  one, since secrets travel in bodies or headers (ADR-0015): this is the backstop.

Just before logging each line, the middleware sends a signal with the line's keyword
arguments, `log_kwargs`, which its receivers may change; that dict is django-structlog's
extension point, so it is updated in place. `CoreConfig.ready()` connects the receiver.
Django's own lines about a request ("Not Found: <path>") and the URL attributes of spans
show paths the same way (config/logging.py, config/telemetry.py).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

import structlog
from django.http import HttpRequest
from django.urls import Resolver404, ResolverMatch, resolve
from django.utils.encoding import escape_uri_path
from django_structlog import signals

from intentguard.core.client import client_address

# One signal per line, each sent with the keyword arguments of the line about to be logged.
REQUEST_LINE_SIGNALS = (
    signals.bind_extra_request_metadata,  # request_started
    signals.bind_extra_request_finished_metadata,  # request_finished
    signals.bind_extra_request_failed_metadata,  # request_failed
)

# A path parameter holds a secret when it has one of these names, or a name that ends in
# one after an underscore (`reset_token`, but not `api_key_id`).
SECRET_PARAMETERS = frozenset({"token", "key", "secret", "password"})
# What a path shows when it cannot be vouched for.
PATH_WITHHELD = "(path withheld)"


def is_secret_parameter(name: str) -> bool:
    return name.lower().rpartition("_")[2] in SECRET_PARAMETERS


def secret_parameters(
    path_info: str, match: ResolverMatch | None = None, urlconf: str | None = None
) -> dict[str, str] | None:
    """The text of each secret parameter of the route `path_info` resolves to, by name:
    `match` when the request has already been resolved, else what `resolve` finds.
    The parameters are the match's `kwargs`, the only attribute that holds those
    captured by an `include()` prefix as well (`captured_kwargs` keeps the last level's).

    A path that no route matches has no parameters. None means that the path cannot be
    vouched for. Either resolving it failed some other way, or a secret's value is not
    its text in the path (a converter changed it). A failed resolution also fails the
    request in Django's own resolution, and what describes the request must not fail
    as well.
    """
    if match is None:
        try:
            match = resolve(path_info, urlconf)
        except Resolver404:
            return {}
        except Exception:
            return None
    found: dict[str, str] = {}
    for name, value in match.kwargs.items():
        if not is_secret_parameter(name):
            continue
        if not isinstance(value, str) or value not in path_info:
            return None
        found[name] = value
    return found


def shown_path(path: str, secrets: Mapping[str, str] | None) -> str:
    """`path` (decoded) escaped as `get_full_path()` escapes it, with the text of each
    secret in `secrets` shown as `{name}`; withheld when `secrets` is None."""
    if secrets is None:
        return PATH_WITHHELD
    names = {text: name for name, text in secrets.items() if text}
    if not names:
        return escape_uri_path(path)
    # Longest first, so that a secret containing another is hidden whole.
    texts = sorted(names, key=len, reverse=True)
    pieces = re.split(f"({'|'.join(map(re.escape, texts))})", path)
    return "".join(
        f"{{{names[piece]}}}" if index % 2 else escape_uri_path(piece)
        for index, piece in enumerate(pieces)
    )


def request_secrets(request: HttpRequest) -> dict[str, str] | None:
    """The secret path parameters of the route `request` resolved to. A request that
    has not been resolved yet (`request_started` is logged before) is resolved here."""
    return secret_parameters(
        request.path_info, request.resolver_match, getattr(request, "urlconf", None)
    )


def logged_path(request: HttpRequest) -> str:
    """The request's path as its log lines show it: escaped, without the query, and
    each secret path parameter shown as its name."""
    return shown_path(request.path, request_secrets(request))


def hide_secret_parameters(message: str, request: HttpRequest) -> str:
    """`message`, which Django logged about `request`, with the text of each secret path
    parameter shown as `{name}`, or the path withheld when it cannot be vouched for.
    Django escapes the strings it formats into the message (`log_message`), so both the
    plain and the escaped forms are replaced."""
    secrets = request_secrets(request)
    if secrets is None:
        replacements = {request.path: PATH_WITHHELD}
    else:
        replacements = {text: f"{{{name}}}" for name, text in secrets.items() if text}
    for text in sorted(replacements, key=len, reverse=True):
        for form in {text, text.encode("unicode_escape").decode("ascii")}:
            message = message.replace(form, replacements[text])
    return message


def request_line(request: HttpRequest) -> str:
    return f"{request.method} {logged_path(request)}"


def bind_request_line(
    sender: object, *, request: HttpRequest, log_kwargs: dict[str, Any], **kwargs: object
) -> None:
    log_kwargs["request"] = request_line(request)


def bind_client_address(sender: object, *, request: HttpRequest, **kwargs: object) -> None:
    """Every line of the request carries `ip`: the address `core/client.py` names, which is
    the one the login limits count, or null when it cannot be told. django-structlog's own
    is switched off (`DJANGO_STRUCTLOG_IP_LOGGING_ENABLED`): it believes a forged header."""
    structlog.contextvars.bind_contextvars(ip=client_address(request))


def connect_receivers() -> None:
    for signal in REQUEST_LINE_SIGNALS:
        signal.connect(bind_request_line, dispatch_uid="intentguard.request_line")
    # Sent before `request_started` is logged, so that line has the address too.
    signals.bind_extra_request_metadata.connect(
        bind_client_address, dispatch_uid="intentguard.client_address"
    )
