"""Emails in tests (ADR-0034): `.eml` bytes as mail clients write a customer's reply.

`eml()` builds a well-formed message with the standard library (`EmailMessage`): a plain
body, optionally an HTML alternative and attachments, any charset and transfer encoding.
The reply bodies below quote the agent's mail as three clients do: Gmail ("On ...
wrote:" and `>` lines), Outlook (a rule and a `From:`/`Sent:`/`To:`/`Subject:` block,
or "-----Original Message-----") and Apple Mail ("On ..., at ..., ... wrote:" wrapped
onto a second line, and "Sent from my iPhone"). Each quote holds the agent's words,
which never reach the reply.
"""

from __future__ import annotations

from collections.abc import Sequence
from email.message import EmailMessage
from email.policy import SMTP

SENDER = "asha.rao@example.com"
FROM = f"Asha Rao <{SENDER}>"
DATE = "Tue, 17 Nov 2026 10:15:00 +0530"
MESSAGE_ID = "<CAF+reply-1@mail.example.com>"
AGENT_WORDS = "amazing offer with excellent rewards"

GMAIL_REPLY = (
    "Yes, please send me the details. I'm interested.\n"
    "\n"
    "On Mon, 17 Nov 2026 at 09:00, Gold Card Offers <offers@bank.example> wrote:\n"
    f"> Dear customer, we have an {AGENT_WORDS} for you!\n"
    "> Reply to learn more.\n"
)
GMAIL_OWN = "Yes, please send me the details. I'm interested."

OUTLOOK_REPLY = (
    "No thanks, please stop sending these.\n"
    "\n"
    "________________________________\n"
    "From: Gold Card Offers <offers@bank.example>\n"
    "Sent: Monday, November 17, 2026 9:00 AM\n"
    f"To: {FROM}\n"
    "Subject: Your gold card offer\n"
    "\n"
    f"Dear customer, we have an {AGENT_WORDS} for you!\n"
)
OUTLOOK_OWN = "No thanks, please stop sending these."

OUTLOOK_ORIGINAL = (
    "Not now, maybe next month.\n"
    "\n"
    "-----Original Message-----\n"
    "From: Gold Card Offers [mailto:offers@bank.example]\n"
    f"Dear customer, we have an {AGENT_WORDS} for you!\n"
)
OUTLOOK_ORIGINAL_OWN = "Not now, maybe next month."

APPLE_REPLY = (
    "Can you call me tomorrow? I want to know more.\n"
    "\n"
    "Sent from my iPhone\n"
    "\n"
    "On 17 Nov 2026, at 09:00, Gold Card Offers Customer Desk\n"
    "<offers@bank.example> wrote:\n"
    "\n"
    f"> Dear customer, we have an {AGENT_WORDS} for you!\n"
)
APPLE_OWN = "Can you call me tomorrow? I want to know more.\n\nSent from my iPhone"

SIGNED_REPLY = "Please call me after six.\n\n-- \nAsha Rao\n+91 98765 43210\n"
SIGNED_OWN = "Please call me after six."


def eml(
    body: str = GMAIL_REPLY,
    *,
    subject: str | None = "Re: Your gold card offer",
    sender: str | None = FROM,
    date: str | None = DATE,
    message_id: str | None = MESSAGE_ID,
    charset: str = "utf-8",
    cte: str | None = None,
    html: str | None = None,
    html_only: bool = False,
    attachments: Sequence[tuple[str, bytes]] = (),
    headers: Sequence[tuple[str, str]] = (),
) -> bytes:
    """A message as a client would send it. `html_only` makes the HTML the one body;
    `attachments` are `(filename, bytes)` files; `headers` are added as given."""
    message = EmailMessage()
    for name, value in (
        ("From", sender),
        ("To", "Gold Card Offers <offers@bank.example>"),
        ("Subject", subject),
        ("Date", date),
        ("Message-ID", message_id),
    ):
        if value is not None:
            message[name] = value
    for name, value in headers:
        message[name] = value
    if html_only:
        message.set_content(html or "", subtype="html", charset=charset, cte=cte)
    else:
        message.set_content(body, charset=charset, cte=cte)
        if html is not None:
            message.add_alternative(html, subtype="html", charset=charset, cte=cte)
    for filename, content in attachments:
        message.add_attachment(
            content, maintype="application", subtype="octet-stream", filename=filename
        )
    return message.as_bytes(policy=SMTP)


def raw_eml(headers: str, body: bytes) -> bytes:
    """A message written by hand, for what `EmailMessage` would refuse to build: CRLF
    line ends, the headers as given, then the body bytes."""
    head = headers.strip("\n").replace("\n", "\r\n").encode("utf-8")
    return head + b"\r\n\r\n" + body


def nested(depth: int, body: str = "Yes, send me the details.") -> bytes:
    """A plain body inside `depth` nested multiparts."""
    head = ""
    tail = ""
    for level in range(depth):
        boundary = f"b{level}"
        head += f"Content-Type: multipart/mixed; boundary={boundary}\n\n--{boundary}\n"
        tail = f"\n--{boundary}--\n" + tail
    text = head + "Content-Type: text/plain; charset=utf-8\n\n" + body + tail
    return ("From: " + FROM + "\nSubject: Hello\n" + text).encode("utf-8")
