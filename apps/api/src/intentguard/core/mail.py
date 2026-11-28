"""What an SMTP server said about a send it refused, without the addresses it quoted.

SMTP errors name the recipient: `SMTPRecipientsRefused`'s args are a dict keyed
by the refused addresses, and a server's reply text often repeats the address
too ("550 5.1.1 <someone@example.com>: Recipient address rejected"). So a log
line, a trace span or a stored error names the error's type and its reply code
(`smtp_code`, `smtp_error_summary`) and never renders the exception (ADR-0015).
"""

from __future__ import annotations

import smtplib


def is_smtp_error(exc: BaseException) -> bool:
    """Whether `exc` is one of smtplib's errors: its message may name a recipient."""
    return isinstance(exc, smtplib.SMTPException)


def smtp_error_summary(exc: BaseException) -> str:
    """What the SMTP server said about `exc` in words: "SMTP reply 550", or "" if it
    gave no reply code (a dropped connection)."""
    code = smtp_code(exc)
    return f"SMTP reply {code}" if code is not None else ""


def smtp_code(exc: BaseException) -> int | None:
    """The reply code of a send the SMTP server refused, if it refused one.

    A refusal of the whole send (`SMTPResponseException` and its subclasses: sender
    refused, data error, connect, HELO and authentication errors) carries one code;
    `SMTPRecipientsRefused` carries one per refused recipient, and the first is
    returned. Anything else, a dropped connection included, has no reply code: None.
    """
    if isinstance(exc, smtplib.SMTPResponseException):
        return exc.smtp_code
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return next((code for code, _reply in exc.recipients.values()), None)
    return None
