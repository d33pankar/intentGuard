#!/usr/bin/env python3
"""Checks the stack's edge from the machine that runs it (ADR-0040).

    python3 infra/edge_check.py http://localhost:8080      # a laptop, CI; the server behind Traefik
    python3 infra/edge_check.py http://localhost:8088 --edge cloudflare [--route direct]

It talks to Caddy's published port, which only this machine reaches (on the server: through
an SSH tunnel, docs/runbooks/test-server.md). From there a request arrives as one of our own
proxies would send it, so the script can play each visitor: it says who the client is in the
header the edge trusts (`X-Forwarded-For`, or Cloudflare's `CF-Connecting-IP`), as Traefik or
the tunnel would, and looks at what the stack does. `--edge` is what the stack's TRUSTED_EDGE
says; with `cloudflare`, `--route` is where the tunnel's route points: at Traefik (the
default), which rewrites `X-Forwarded-*`, or straight at this port (`direct`). It proves:

- the admin answers a request nobody passed on that asks for this machine by name (a browser
  here, the tunnel), and no other: not one a proxy passed on, for a public client, a private
  one or a forged one, and not one that asks for the public name;
- a path that reads differently to Caddy and to Django is refused;
- every answer carries the security headers and does not say what runs behind the proxy (no
  `Server`, no `X-Powered-By`): a page of the web app, an API answer, a refusal of Caddy's own;
- failed logins are counted twice. For the client: ten failures in a minute lock that address
  out and no other, whatever logins they named, and no header a browser can add moves a
  client into another count. For the account: five failures at one login lock it for every
  address and under every name the stack answers to, and no other login;
- Django sees https when the edge says the visitor used it, and the web app's pages then say
  `Strict-Transport-Security` as Django's own answers do, and not otherwise.

Standard library only. The addresses are documentation ranges, new on every run, and the
logins belong to no account: nothing real is locked out. Exit status 0 when every check
passed.
"""

from __future__ import annotations

import argparse
import http.client
import json
import secrets
import sys
from dataclasses import dataclass, field
from urllib.parse import urlsplit

LOGIN = "/api/auth/browser/v1/auth/login"
ADMIN = "/internal/admin/login/"
PAGE = "/login"  # a page of the web app, open to everyone
API = "/api/v1/health"
# ACCOUNT_RATE_LIMITS["login_failed"]: ten a minute for an address, five in five minutes for
# an account.
PER_ADDRESS = 10
PER_ACCOUNT = 5
BRIDGE = "172.18.0.1"  # a Docker bridge's gateway: what a proxy sees of a peer on its own host
# What every answer says (infra/docker/Caddyfile), in the values Django sends itself.
SECURITY_HEADERS = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "strict-origin-when-cross-origin",
    "x-frame-options": "DENY",
    "cross-origin-opener-policy": "same-origin",
    "permissions-policy": (
        "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), "
        "microphone=(), payment=(), usb=()"
    ),
}
SOFTWARE_HEADERS = ("server", "x-powered-by")
HSTS = "strict-transport-security"


@dataclass(frozen=True)
class Answer:
    status: int
    headers: dict[str, str]
    body: bytes

    def error_codes(self) -> list[str]:
        try:
            return [error["code"] for error in json.loads(self.body).get("errors", [])]
        except (ValueError, AttributeError, KeyError, TypeError):
            return []


@dataclass
class Edge:
    """One stack, and how its edge names a client."""

    host: str
    port: int
    kind: str
    route: str
    failures: list[str] = field(default_factory=list)
    checks: int = 0
    taken: set[str] = field(default_factory=lambda: {"198.51.100.7"})

    def address(self) -> str:
        """A client nobody else is, new on every call: a documentation range (RFC 5737),
        never routed."""
        while True:
            network = secrets.choice(("192.0.2", "198.51.100", "203.0.113"))
            candidate = f"{network}.{secrets.randbelow(254) + 1}"
            if candidate not in self.taken:
                self.taken.add(candidate)
                return candidate

    def send(
        self,
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
        body: bytes = b"",
        name: str | None = None,
    ) -> Answer:
        """One request. `name` is the Host it asks for, when not this machine's own."""
        conn = http.client.HTTPConnection(self.host, self.port, timeout=20)
        try:
            # The path goes out as written: no client-side cleaning of dot segments.
            conn.putrequest(method, path, skip_host=name is not None, skip_accept_encoding=True)
            if name is not None:
                conn.putheader("Host", name)
            for name_, value in (headers or {}).items():
                conn.putheader(name_, value)
            if body:
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders(body or None)
            response = conn.getresponse()
            return Answer(
                response.status,
                {name.lower(): value for name, value in response.getheaders()},
                response.read(),
            )
        finally:
            conn.close()

    def client(self, address: str) -> dict[str, str]:
        """The headers with which the proxy in front names `address` as the client."""
        if self.kind == "proxy":
            # Traefik: the peer it saw, in both headers, whatever the visitor sent in them.
            return {"X-Forwarded-For": address, "X-Real-Ip": address}
        if self.route == "direct":
            # cloudflared straight to this port: Cloudflare's headers as it sent them.
            return {"CF-Connecting-IP": address, "X-Forwarded-For": address}
        # Through Traefik, which trusts no peer: Cloudflare's own header survives, and
        # X-Forwarded-For is rewritten to Traefik's peer, a bridge address that says nothing.
        return {
            "CF-Connecting-IP": address,
            "X-Forwarded-For": BRIDGE,
            "X-Real-Ip": BRIDGE,
        }

    def https(self) -> dict[str, str]:
        """How the proxy in front says that the visitor used https."""
        if self.kind == "proxy":
            return {"X-Forwarded-Proto": "https"}
        visitor = {"CF-Visitor": '{"scheme":"https"}'}
        # The tunnel speaks plain http to Traefik, and Traefik says so in its own header.
        return {**visitor, "X-Forwarded-Proto": "https" if self.route == "direct" else "http"}

    def expect(self, what: str, got: object, wanted: object) -> None:
        self.checks += 1
        if got == wanted:
            print(f"  ok    {what}")
        else:
            print(f"  FAIL  {what}: got {got!r}, wanted {wanted!r}")
            self.failures.append(what)

    def attempt(self, email: str, headers: dict[str, str], name: str | None = None) -> list[str]:
        """One login with a wrong password, as a browser of its own: the error codes.
        `name` is the Host it asks for, when not this machine's own."""
        primed = self.send("GET", "/api/v1/csrf", headers, name=name)
        token = json.loads(primed.body)["data"]["csrf_token"]
        cookie = primed.headers.get("set-cookie", "").split(";")[0]
        answer = self.send(
            "POST",
            LOGIN,
            {**headers, "Content-Type": "application/json", "X-CSRFToken": token, "Cookie": cookie},
            json.dumps({"email": email, "password": "edge-check-wrong-password"}).encode(),
            name=name,
        )
        return answer.error_codes() or [f"status {answer.status}"]


def login() -> str:
    """A login no account has, new on every call."""
    return f"edge-check-{secrets.token_hex(6)}@example.invalid"


def check_admin(edge: Edge) -> None:
    print("The admin")
    public, other = edge.address(), "198.51.100.7"
    edge.expect(
        "answers a request nobody passed on (this machine, the SSH tunnel)",
        edge.send("GET", ADMIN).status,
        200,
    )
    passed_on = {
        "a public client": edge.client(public),
        "a client with a private address (the address was lost on the way)": edge.client(
            "10.0.0.5"
        ),
        "a public client that also claims a private address": {
            **edge.client(public),
            "X-Real-IP": "10.0.0.5",
            "Forwarded": "for=10.0.0.5",
        },
        "X-Forwarded-For alone, private": {"X-Forwarded-For": BRIDGE},
        "X-Forwarded-For alone, public": {"X-Forwarded-For": other},
        "CF-Connecting-IP alone, private": {"CF-Connecting-IP": "10.0.0.5"},
        "X-Real-IP alone": {"X-Real-IP": "127.0.0.1"},
        "an empty X-Forwarded-For": {"X-Forwarded-For": ""},
        # Anything a proxy adds says the request was passed on, also where the header that
        # names the client is missing: cloudflared reaches this port as an SSH tunnel does.
        "X-Forwarded-Proto alone": {"X-Forwarded-Proto": "https"},
        "Cloudflare's CF-Ray alone": {"CF-Ray": "8f2a1b3c4d5e6f70-FRA"},
        "Cloudflare's CDN-Loop and CF-Visitor alone": {
            "CDN-Loop": "cloudflare",
            "CF-Visitor": '{"scheme":"https"}',
        },
        "Via alone": {"Via": "1.1 some-proxy"},
        "Forwarded alone": {"Forwarded": "for=127.0.0.1"},
    }
    for who, headers in passed_on.items():
        edge.expect(f"is not there for {who}", edge.send("GET", ADMIN, headers).status, 404)
    # What comes from outside asks for the public name. With every proxy's header gone it
    # would look like the SSH tunnel (cloudflared connects from the same address), but for
    # the name.
    edge.expect(
        "answers this machine under its address too",
        edge.send("GET", ADMIN, name=f"127.0.0.1:{edge.port}").status,
        200,
    )
    for asked in ("intentguard.example.org", "caddy", "localhost.example.org", "notlocalhost"):
        edge.expect(
            f"is not there for a request nobody passed on that asks for {asked}",
            edge.send("GET", ADMIN, name=asked).status,
            404,
        )
    for path in ("/internal/admin", "/INTERNAL/Admin/", "/internal//admin/", "/%69nternal/admin/"):
        edge.expect(
            f"is not there as {path}", edge.send("GET", path, edge.client(public)).status, 404
        )
    edge.expect(
        "leaves the static files open to everyone (the API docs use them)",
        edge.send("GET", "/internal/static/admin/css/base.css", edge.client(public)).status,
        200,
    )
    edge.expect(
        "leaves the API open to everyone",
        edge.send("GET", API, edge.client(public)).status,
        200,
    )


def check_paths(edge: Edge) -> None:
    print("A path that Caddy and Django would read differently")
    for path in (
        "/api/../internal/admin/login/",
        "/internal/admin/accounts/user/../../../../api/v1/health/change/",
        "/api/%2e%2e/internal/admin/login/",
        "/api/%2E./internal/admin/login/",
        "/api/./v1/health",
        "/internal\\admin/login/",
        "/internal%5Cadmin/login/",
    ):
        edge.expect(f"is refused: {path}", edge.send("GET", path).status, 400)


def check_headers(edge: Edge) -> None:
    print("What every answer says of itself")
    public = edge.client(edge.address())
    answers = {
        "a page of the web app": edge.send("GET", PAGE, public),
        "an API answer": edge.send("GET", API, public),
        "a refusal of Caddy's own (the admin, to a visitor)": edge.send("GET", ADMIN, public),
    }
    for what, answer in answers.items():
        edge.expect(
            f"{what} carries the security headers",
            {name: answer.headers.get(name) for name in SECURITY_HEADERS},
            SECURITY_HEADERS,
        )
        edge.expect(
            f"{what} does not say what runs behind the proxy ({', '.join(SOFTWARE_HEADERS)})",
            [name for name in SOFTWARE_HEADERS if name in answer.headers],
            [],
        )


def check_login_counts(edge: Edge) -> None:
    wrong, locked = ["email_password_mismatch"], ["too_many_login_attempts"]

    print(f"Failed logins from one address (the limit is {PER_ADDRESS} a minute, at any logins)")
    alice, bob = edge.address(), edge.address()
    forgeries = [
        {},
        {"X-Real-IP": bob},
        {"Forwarded": f"for={bob}"},
        {"True-Client-IP": bob, "X-Client-IP": bob},
        # What a browser adds to the header the edge reads ends up to the left of the
        # proxy's own entry (or is dropped), never in its place.
        {"X-Forwarded-For": f"{bob}, {alice}"}
        if edge.kind == "proxy"
        else {"X-Forwarded-For": bob},
    ]
    assert PER_ADDRESS % len(forgeries) == 0
    for number in range(1, PER_ADDRESS + 1):
        forged = forgeries[(number - 1) % len(forgeries)]
        edge.expect(
            f"failure {number}, at a login of its own, is a wrong password"
            + (f" (also sending {', '.join(forged)})" if forged else ""),
            edge.attempt(login(), {**edge.client(alice), **forged}),
            wrong,
        )
    edge.expect(
        "that address is then locked out, at a login nobody has tried",
        edge.attempt(login(), edge.client(alice)),
        locked,
    )
    edge.expect(
        "and stays locked out whatever else it sends",
        edge.attempt(login(), {**edge.client(alice), "X-Real-IP": bob, "Forwarded": f"for={bob}"}),
        locked,
    )
    edge.expect(
        "another address behind the same proxy is not",
        edge.attempt(login(), edge.client(bob)),
        wrong,
    )
    untrusted = (
        {"X-Forwarded-For": edge.address()}
        if edge.kind == "cloudflare"
        else {"CF-Connecting-IP": edge.address()}
    )
    edge.expect(
        "the header this edge does not trust names nobody: "
        + ", ".join(untrusted)
        + " leaves the locked address locked",
        edge.attempt(login(), {**edge.client(alice), **untrusted}),
        locked,
    )

    print(f"Failed logins at one login (the limit is {PER_ACCOUNT} in five minutes, from anywhere)")
    account = login()
    for number in range(1, PER_ACCOUNT + 1):
        edge.expect(
            f"failure {number}, from an address of its own, is a wrong password",
            edge.attempt(account, edge.client(edge.address())),
            wrong,
        )
    carol = edge.address()
    edge.expect(
        "that login is then locked, to an address that never tried it",
        edge.attempt(account, edge.client(carol)),
        locked,
    )
    # The count is the login's, not the login's under one spelling of the stack's name: the
    # API accepts each of its names with any port and in any case.
    for asked in (f"LOCALHOST:{edge.port}", "localhost:1", "127.0.0.1", "caddy"):
        edge.expect(
            f"and stays locked when the stack is asked for as {asked}",
            edge.attempt(account, edge.client(edge.address()), name=asked),
            locked,
        )
    edge.expect(
        "another login from that same address is not",
        edge.attempt(login(), edge.client(carol)),
        wrong,
    )


def check_scheme(edge: Edge) -> None:
    print("The visitor's scheme")
    public = edge.client(edge.address())
    plain = edge.send("GET", API, public)
    edge.expect(
        "plain http is not taken for https (no Strict-Transport-Security)",
        HSTS in plain.headers,
        False,
    )
    secure = edge.send("GET", API, {**public, **edge.https()})
    edge.expect(
        "https at the edge reaches Django as https (Strict-Transport-Security is sent)",
        HSTS in secure.headers,
        True,
    )
    # Django's own answers carry Django's header. The web app's pages get theirs from
    # Caddy, which has to say the same, to the same visitors.
    edge.expect(
        "a page of the web app says nothing of it over plain http",
        HSTS in edge.send("GET", PAGE, public).headers,
        False,
    )
    edge.expect(
        "and over https says what Django says",
        edge.send("GET", PAGE, {**public, **edge.https()}).headers.get(HSTS, "nothing"),
        secure.headers.get(HSTS),
    )
    if edge.kind == "proxy":
        # Until the tunnel is the one way in, Cloudflare's header is any visitor's to send.
        forged = {"X-Forwarded-Proto": "http", "CF-Visitor": '{"scheme":"https"}'}
        for what, path in (("Django", API), ("a page", PAGE)):
            edge.expect(
                f"CF-Visitor, which this edge does not trust, changes nothing for {what}",
                HSTS in edge.send("GET", path, {**public, **forged}).headers,
                False,
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "url", help="Caddy's published port, e.g. http://localhost:8080 (plain http, this machine)"
    )
    parser.add_argument(
        "--edge",
        choices=("proxy", "cloudflare"),
        default="proxy",
        help="what the stack's TRUSTED_EDGE says (default: proxy)",
    )
    parser.add_argument(
        "--route",
        choices=("traefik", "direct"),
        default="traefik",
        help="with --edge cloudflare: where the tunnel's route points (default: traefik)",
    )
    arguments = parser.parse_args()
    target = urlsplit(arguments.url)
    if target.scheme != "http" or not target.hostname:
        parser.error("the URL is Caddy's own port over plain http, not the public address")
    edge = Edge(target.hostname, target.port or 80, arguments.edge, arguments.route)
    via = f", the tunnel's route: {edge.route}" if edge.kind == "cloudflare" else ""
    print(f"{arguments.url}, TRUSTED_EDGE={edge.kind}{via}\n")
    for check in (check_admin, check_paths, check_headers, check_login_counts, check_scheme):
        check(edge)
        print()
    if edge.failures:
        print(f"{len(edge.failures)} of {edge.checks} checks FAILED")
        return 1
    print(f"all {edge.checks} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
