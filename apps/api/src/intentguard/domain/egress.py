"""Where an LLM scorer may send text (ADR-0036): the operator's allowlist and the rules
an endpoint's URL must meet. Pure, like the rest of `domain`.

An organization names its provider's endpoint; a free choice of URL would let it aim the
worker at the stack's inner services (the database, the object store, the API itself).
So the operator lists the `host:port` pairs a credential may name (`LLM_ALLOWED_HOSTS`),
empty by default, and a URL is read once, when its credential is created:

- `https`, or plain `http` only for an entry the operator wrote as `http://host:port`
  (a local model on the laptop, the e2e stub), never for a bare `host:port` entry;
- no user info, no query and no fragment: a credential travels in a header, never in
  the URL, and nothing the provider reads hides in a query string;
- the host lower-cased and IDNA-encoded, so a look-alike Unicode spelling is the ASCII
  name it really resolves to, compared with the allowlist exactly;
- the port explicit or the scheme's default (443, 80);
- a path of plain characters only (letters, digits, `.`, `_`, `~`, `-` and `/`), with no
  `.` or `..` segment and no percent-encoding, so the path sent is the path written.

The stored `base_url` is rebuilt from the parsed parts (`Endpoint.base_url`), never kept
as it was typed. Every refusal is an `EgressRefusedError` with a fixed code and message:
neither repeats the URL.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final, Literal

type Scheme = Literal["https", "http"]

HTTPS: Final = "https"
HTTP: Final = "http"
DEFAULT_PORTS: Final[dict[str, int]] = {HTTPS: 443, HTTP: 80}
MAX_URL_CHARS: Final = 2048
MAX_HOST_CHARS: Final = 253
_PATH_CHARS = re.compile(r"[A-Za-z0-9._~/-]*")
# What may appear in a URL at all: printable ASCII and non-ASCII letters (an IDN host),
# never a space, a control character or a backslash, which parsers read differently.
_FORBIDDEN = re.compile(r"[\x00-\x20\x7f\\]")
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_IPV4 = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")


class EgressRefusedError(ValueError):
    """A URL or an allowlist entry that breaks a rule: `code` names the rule; the message
    is fixed and never repeats what was given."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class Allowed:
    """One allowlist entry: a host and port, and whether plain `http` may reach it."""

    host: str
    port: int
    plain_http: bool = False

    @property
    def host_port(self) -> str:
        return host_port(self.host, self.port)


@dataclass(frozen=True, slots=True)
class Endpoint:
    """A checked endpoint: its parts, as the allowlist matched them."""

    scheme: Scheme
    host: str
    port: int
    path: str  # "" or "/..." without a trailing slash

    @property
    def host_port(self) -> str:
        """The host and port as the allowlist and the consent rows name them."""
        return host_port(self.host, self.port)

    @property
    def base_url(self) -> str:
        """The URL rebuilt from its parts: what a credential stores and the adapter uses."""
        return f"{self.scheme}://{self.host_port}{self.path}"


def host_port(host: str, port: int) -> str:
    """`host:port`, an IPv6 address in brackets."""
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def parse_allowlist(entries: Iterable[str]) -> dict[str, Allowed]:
    """The operator's entries by `host:port`. An entry is `host:port` (https only) or
    `http://host:port` (plain http allowed, for a host on the operator's own network).
    A malformed entry is refused: the setting is read at start-up, so a typo stops the
    process instead of silently allowing nothing, or something else."""
    allowed: dict[str, Allowed] = {}
    for raw in entries:
        entry = raw.strip()
        if not entry:
            continue
        plain = entry.lower().startswith("http://")
        rest = entry[len("http://") :] if plain else entry
        if "/" in rest or "@" in rest or "?" in rest or "#" in rest:
            raise EgressRefusedError("allowlist_invalid", "An allowlist entry is host:port")
        host, port = _split_host_port(rest, default=None)
        item = Allowed(host=host, port=port, plain_http=plain)
        allowed[item.host_port] = item
    return allowed


def parse_endpoint(url: str, allowed: dict[str, Allowed]) -> Endpoint:
    """`url` checked against every rule and the allowlist (see the module docstring)."""
    if len(url) > MAX_URL_CHARS or _FORBIDDEN.search(url):
        raise _invalid()
    scheme, sep, rest = url.partition("://")
    scheme = scheme.lower()
    if not sep or scheme not in DEFAULT_PORTS:
        raise EgressRefusedError("scheme_not_allowed", "The endpoint's scheme is https")
    if "?" in rest or "#" in rest:
        raise EgressRefusedError(
            "url_has_query", "The endpoint takes no query string and no fragment"
        )
    authority, slash, path = rest.partition("/")
    if "@" in authority:
        raise EgressRefusedError("url_has_user_info", "The endpoint's URL holds no user info")
    host, port = _split_host_port(authority, default=DEFAULT_PORTS[scheme])
    checked_path = _checked_path(f"{slash}{path}")
    entry = allowed.get(host_port(host, port))
    if entry is None:
        raise EgressRefusedError(
            "host_not_allowed", "The operator's allowlist does not list this host and port"
        )
    if scheme == HTTP and not entry.plain_http:
        raise EgressRefusedError("scheme_not_allowed", "The endpoint's scheme is https")
    return Endpoint(
        scheme=HTTPS if scheme == HTTPS else HTTP, host=host, port=port, path=checked_path
    )


def is_allowed(endpoint: Endpoint, allowed: dict[str, Allowed]) -> bool:
    """Whether the allowlist still lists the endpoint, with its scheme: checked before
    every call, so an operator who removes a host stops its credentials at once."""
    entry = allowed.get(endpoint.host_port)
    return entry is not None and (endpoint.scheme == HTTPS or entry.plain_http)


def normalized_host_port(value: str) -> str:
    """A consent's `host:port`, read as the allowlist reads its entries."""
    rest = value.strip()
    if "/" in rest or "@" in rest or "?" in rest or "#" in rest:
        raise EgressRefusedError("host_invalid", "A host is host:port")
    host, port = _split_host_port(rest, default=None)
    return host_port(host, port)


def _invalid() -> EgressRefusedError:
    return EgressRefusedError("url_invalid", "The endpoint is not a valid URL")


def _split_host_port(authority: str, *, default: int | None) -> tuple[str, int]:
    """The normalized host and the port of `host[:port]` or `[v6][:port]`."""
    if _FORBIDDEN.search(authority) or "%" in authority:
        raise _invalid()
    if authority.startswith("["):
        end = authority.find("]")
        if end == -1:
            raise _invalid()
        host = _ipv6(authority[1:end])
        tail = authority[end + 1 :]
        if tail and not tail.startswith(":"):
            raise _invalid()
        port_text = tail[1:] if tail else None
    else:
        host_text, colon, port_text_raw = authority.rpartition(":")
        if not colon:
            host_text, port_text_raw = authority, ""
        port_text = port_text_raw if colon else None
        host = _hostname(host_text)
    return host, _port(port_text, default)


def _port(text: str | None, default: int | None) -> int:
    if text is None:
        if default is None:
            raise EgressRefusedError("port_missing", "An allowlist entry names its port")
        return default
    if not text.isascii() or not text.isdigit() or len(text) > 5:
        raise _invalid()
    port = int(text)
    if not 1 <= port <= 65535:
        raise _invalid()
    return port


def _hostname(text: str) -> str:
    """Lower-cased and IDNA-encoded; letters, digits and hyphens in dot-separated labels,
    or a dotted IPv4 address."""
    if not text:
        raise _invalid()
    try:
        host = text.lower().encode("idna").decode("ascii")
    except UnicodeError:
        raise _invalid() from None
    if len(host) > MAX_HOST_CHARS:
        raise _invalid()
    if _IPV4.fullmatch(host):
        if any(int(part) > 255 for part in host.split(".")):
            raise _invalid()
        return host
    labels = host.split(".")
    if not all(_HOST_LABEL.fullmatch(label) for label in labels):
        raise _invalid()
    return host


def _ipv6(text: str) -> str:
    try:
        address = ipaddress.IPv6Address(text)
    except ValueError:
        raise _invalid() from None
    return address.compressed


def _checked_path(path: str) -> str:
    if not _PATH_CHARS.fullmatch(path):
        raise EgressRefusedError(
            "path_invalid", "The endpoint's path holds letters, digits, . _ ~ - and / only"
        )
    segments = [segment for segment in path.split("/") if segment]
    if any(segment in {".", ".."} for segment in segments):
        raise EgressRefusedError("path_invalid", "The endpoint's path has no . or .. segment")
    return "".join(f"/{segment}" for segment in segments)
