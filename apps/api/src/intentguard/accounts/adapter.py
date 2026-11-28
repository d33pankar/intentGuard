"""allauth adapter: accounts come from invitations or the bootstrap command, never open signup.

allauth sends its emails (password reset, the mail to an address no account has,
email verification) through `send_mail`. Whatever a mail backend raises while sending
may name the recipient (ADR-0015): smtplib's refusals quote the address; Django's SMTP
backend refuses an address it cannot put in an envelope (an ASCII control character in
a quoted local part, which allauth's EmailField accepts) with a ValueError that repeats
it; an API backend's errors carry the provider's reply. Left to escape the view, such
an error would answer 500, and of these the log formatter withholds only smtplib's
messages. So a mail that fails to send is logged by template, error type and reply
code, and the request carries on; a mail that fails to render still fails the request.

allauth counts an account's failed logins under a key of its own making, and that key is
made here, from the login alone (`_get_login_attempts_cache_key`).
"""

from __future__ import annotations

from typing import Any

import structlog
from allauth.account.adapter import DefaultAccountAdapter
from allauth.core import context as allauth_context
from django.contrib.sites.shortcuts import get_current_site
from django.http import HttpRequest

from intentguard.core.mail import smtp_code

log = structlog.get_logger(__name__)


class AccountAdapter(DefaultAccountAdapter):  # type: ignore[misc]
    def is_open_for_signup(self, request: HttpRequest) -> bool:
        return False

    def _get_login_attempts_cache_key(self, request: HttpRequest, **credentials: Any) -> str:
        """What an account's count of failed logins is kept under
        (`ACCOUNT_RATE_LIMITS["login_failed"]`, the part per `key`): the login, lower case,
        as allauth looks an account up, and nothing a client can vary beside it.

        allauth 65.21's own key is the site's domain and the login. Without the sites
        framework the domain is the request's Host header as the client wrote it, and
        Django accepts an allowed name with any port, in any case and with a dot at its
        end. `name`, `name:8443`, `NAME` and `name.` were then four counts for one account,
        and five more guesses each. One deployment is one site, so the domain says nothing.

        The method is allauth's private one, called where a login is tried and where a
        password reset wipes the count; `tests/api/test_login_rate_limit.py` fails if an
        upgrade stops calling it.
        """
        login = credentials.get("email", credentials.get("username", ""))
        return f"login:{str(login).lower()}"

    def send_mail(self, template_prefix: str, email: str, context: dict[str, object]) -> None:
        """Renders the mail exactly as allauth 65.21's `DefaultAccountAdapter.send_mail`
        does (the request, the address and the current site, then the caller's context;
        tests/api/test_account_emails.py compares the two) and sends it. Rendering is not
        guarded: a missing or broken template fails the request. A failed send is logged
        as `account_email_failed`, without the exception, and allauth answers as if the
        mail had gone out, as it would had a relay accepted the mail and bounced it
        later."""
        request = allauth_context.request
        ctx: dict[str, object] = {
            "request": request,
            "email": email,
            "current_site": get_current_site(request),
            **context,  # the caller's keys win, as allauth's ctx.update(context) has them
        }
        message = self.render_mail(template_prefix, email, ctx)
        try:
            message.send()
        except Exception as exc:
            # Everything is caught here, not only OSError (smtplib's errors and socket
            # errors), because any error a mail backend raises while sending may name
            # the recipient: smtplib's refusals quote it, Django's address and header
            # checks raise ValueError with it, and an API backend's errors carry the
            # provider's reply. Only the type and the reply code are logged.
            log.error(
                "account_email_failed",
                template=template_prefix,
                error_type=type(exc).__name__,
                smtp_code=smtp_code(exc),
            )
