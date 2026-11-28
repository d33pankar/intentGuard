"""Emails as communications (ADR-0034): a `.eml` file read into the customer's words.

`parse_eml(data)` reads a message with the standard library's `email` package (the
`compat32` policy, whose header values are plain strings): `From`, `Date`, `Subject`,
`Message-ID` and the body, which is the first inline `text/plain` part, else the first
inline `text/html` part reduced to text (`html_text`). Attachments are counted and never
read, and an attached message is never opened. `reply_text(body)` (`email_reply`) keeps
the customer's own words. The scored text is the reply, with `Subject: <subject>` first
unless the subject is a reply's or a forward's (`Re:`, `Fwd:`), which echo the agent's.

Every message is hostile. Before the parser runs, its size and lines are bounded. While
it runs, the parts it builds are counted as they are built (`_Counted`), and each part
refuses, as it is built, more headers than `MAX_HEADERS`, a `Content-*` header longer
than `MAX_HEADER_CHARS` (the parser reads the parent's for every child), nesting past
`MAX_PART_DEPTH`, and a boundary in an RFC 2231 charset no mail names
(`_BoundedMessage`): so the parser's work is linear in the bytes, with constants these
bounds fix. Every header read is bounded before it is decoded; every text is decoded
strictly, with the charset the message names, or UTF-8 when it names none, and a
charset Python does not know is refused, never guessed. Each way a message can fail is
an `EmailRefusedError` with a reason and a fixed message that never repeats a byte of
the message; no other exception escapes.
"""

from __future__ import annotations

import base64
import binascii
import codecs
import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import Message
from email.parser import BytesParser
from email.policy import Policy, compat32
from email.utils import parseaddr, parsedate_to_datetime
from enum import StrEnum

from intentguard.domain.email_reply import (
    MAX_FOLDED_CHARS,
    SUBJECT_PREFIX,
    reply_parts,
    reply_text,
    scored_text,
)
from intentguard.domain.html_text import HtmlTooComplexError, html_to_text
from intentguard.domain.identity import normalize_email
from intentguard.domain.speakers import without_turn_labels
from intentguard.domain.text import (
    MAX_TRANSCRIPT_CHARS,
    NUL,
    TextTooLongError,
    collapse_whitespace,
    contains_surrogate,
    normalize_text,
)

__all__ = [
    "MAX_EML_BYTES",
    "MAX_HEADERS",
    "MAX_HEADER_CHARS",
    "MAX_HTML_BYTES",
    "MAX_PARTS",
    "MAX_PART_DEPTH",
    "MESSAGES",
    "EmailRefusedError",
    "ParsedEmail",
    "Refusal",
    "is_message_ref",
    "message_ref",
    "parse_eml",
    "reply_text",
]

MAX_EML_BYTES = 1024 * 1024
MAX_EML_LINES = 100_000
MAX_PART_DEPTH = 10
MAX_PARTS = 100
MAX_HEADERS = 1_000  # in any one part
# A `Content-*` header, which the parser itself reads for every part it builds, and any
# header this module reads; others may be long, since nothing reads them.
MAX_HEADER_CHARS = 4_096
MAX_HEADER_NAME_CHARS = 128
MAX_HTML_BYTES = 256 * 1024  # an HTML part is reduced only up to this; refused beyond
EARLIEST_DATE = datetime(1990, 1, 1, tzinfo=UTC)  # a Date before it is no real email's
MESSAGE_REF_PREFIX = "msgid:"
MESSAGE_REF_HEX = 32

_ROOT_HEADERS = frozenset({"from", "date", "subject", "message-id"})
_PART_HEADERS = frozenset({"content-type", "content-disposition", "content-transfer-encoding"})
_READ_ENCODINGS = frozenset({"", "7bit", "8bit", "binary", "base64", "quoted-printable"})
# Codecs Python knows that no mail charset names: their decoders read escapes or labels,
# and punycode's is quadratic. A charset naming one is refused like an unknown one.
_NOT_CHARSETS = frozenset({"punycode", "idna", "unicode-escape", "raw-unicode-escape", "undefined"})
_CHARSET_PARAM = re.compile(r";\s*charset\s*=\s*\"?([^\";\s]*)", re.IGNORECASE)
_NAME_PARAM = re.compile(r";\s*(?:file)?name\s*(?:\*\s*\d*\s*\*?)?\s*=", re.IGNORECASE)
# An RFC 2047 encoded word: charset (an RFC 2231 language may follow `*`), Q or B, text.
_ENCODED_WORD = re.compile(r"=\?([^?\s]{1,64})\?([qQbB])\?([^?\s]*)\?=")


class Refusal(StrEnum):
    TOO_LARGE = "too_large"
    TOO_MANY_LINES = "too_many_lines"
    TOO_MANY_PARTS = "too_many_parts"
    TOO_DEEP = "too_deep"
    TOO_MANY_HEADERS = "too_many_headers"
    HEADER_TOO_LONG = "header_too_long"
    UNDECODABLE = "undecodable"
    UNKNOWN_CHARSET = "unknown_charset"
    NO_TEXT_PART = "no_text_part"
    HTML_TOO_LARGE = "html_too_large"
    HTML_TOO_COMPLEX = "html_too_complex"
    DATE_OUT_OF_RANGE = "date_out_of_range"
    TOO_LONG = "too_long"
    EMPTY = "empty"


MESSAGES: dict[Refusal, str] = {
    Refusal.TOO_LARGE: f"The email is larger than {MAX_EML_BYTES // (1024 * 1024)} MiB",
    Refusal.TOO_MANY_LINES: f"The email has more than {MAX_EML_LINES:,} lines",
    Refusal.TOO_MANY_PARTS: f"The email has more than {MAX_PARTS} parts",
    Refusal.TOO_DEEP: f"The email nests its parts more than {MAX_PART_DEPTH} deep",
    Refusal.TOO_MANY_HEADERS: f"A part of the email has more than {MAX_HEADERS:,} headers",
    Refusal.HEADER_TOO_LONG: f"A header of the email is longer than {MAX_HEADER_CHARS:,} "
    "characters",
    Refusal.UNDECODABLE: "The email holds bytes that cannot be decoded as text",
    Refusal.UNKNOWN_CHARSET: "The email names a character set that is not known",
    Refusal.NO_TEXT_PART: "The email has no text part",
    Refusal.HTML_TOO_LARGE: f"The email's HTML part is larger than {MAX_HTML_BYTES // 1024} KiB",
    Refusal.HTML_TOO_COMPLEX: "The email's HTML is too complex to read",
    Refusal.DATE_OUT_OF_RANGE: "The email's Date is before 1990 or past what a date can hold",
    Refusal.TOO_LONG: f"The email's text is longer than {MAX_TRANSCRIPT_CHARS:,} characters",
    Refusal.EMPTY: "The email holds no words of the sender's own (only quoted text)",
}


class EmailRefusedError(ValueError):
    """The bytes are not an email this service reads. `reason` is stable; the message is
    fixed per reason and never repeats anything from the message."""

    def __init__(self, reason: Refusal) -> None:
        super().__init__(MESSAGES[reason])
        self.reason = reason
        self.message = MESSAGES[reason]


@dataclass(frozen=True, slots=True)
class ParsedEmail:
    sender: str | None  # the `From` address, normalized; None when it holds no valid one
    sent_at: datetime | None  # the `Date`, aware; None when absent or not a date
    subject: str
    message_ref: str | None  # `msgid:` and 32 hex of the hash of the sender and Message-ID
    reply: str  # the body without quotes, attributions, forwards and signature
    attachments: int  # parts that are not the message's own text, never read
    quoted_lines: int  # the body's lines (not blank) the reply leaves out
    text: str  # what is scored: the reply, the subject first when it is the sender's

    @property
    def subject_scored(self) -> bool:
        return self.text.startswith(SUBJECT_PREFIX) and bool(self.subject)

    def metadata(self) -> dict[str, object]:
        """What a communication keeps of the message beside its text: counts."""
        return {"email": {"attachments": self.attachments, "quoted_lines": self.quoted_lines}}


# ---- the message --------------------------------------------------------------------


def parse_eml(data: bytes) -> ParsedEmail:
    """The email in `data`, or `EmailRefusedError` with the reason it cannot be read."""
    _check_bytes(data)
    message = _parse(data)
    root = _headers(message, _ROOT_HEADERS)
    body, attachments = _body(message)
    try:
        subject = normalize_text(_subject(root.get("subject")), max_chars=MAX_FOLDED_CHARS)
        folded = normalize_text(body, max_chars=MAX_FOLDED_CHARS)
    except TextTooLongError as exc:  # NFKC expands some characters 18 times
        raise EmailRefusedError(Refusal.TOO_LONG) from exc
    reply, quoted_lines = reply_parts(folded)
    # Every word of an email is its sender's: no turn label may hide the rest of it.
    text = without_turn_labels(scored_text(subject, reply))
    if len(text) > MAX_TRANSCRIPT_CHARS:
        raise EmailRefusedError(Refusal.TOO_LONG)
    if not text.strip():
        raise EmailRefusedError(Refusal.EMPTY)
    sender = _sender(root.get("from"))
    return ParsedEmail(
        sender=sender,
        sent_at=_sent_at(root.get("date")),
        subject=subject,
        message_ref=message_ref(root.get("message-id") or "", sender),
        reply=reply,
        attachments=attachments,
        quoted_lines=quoted_lines,
        text=text,
    )


def message_ref(message_id: str, sender: str | None) -> str | None:
    """The `interaction_ref` of a message: a hash of its sender's address and its
    Message-ID, so a resent email is a replay, two senders' messages that share an id are
    not, and the reference, which retention keeps, holds no address."""
    compact = "".join(message_id.split())
    if not compact:
        return None
    digest = hashlib.sha256(f"{sender or ''}\n{compact}".encode()).hexdigest()
    return MESSAGE_REF_PREFIX + digest[:MESSAGE_REF_HEX]


def is_message_ref(interaction_ref: str) -> bool:
    return interaction_ref.startswith(MESSAGE_REF_PREFIX)


def _check_bytes(data: bytes) -> None:
    if len(data) > MAX_EML_BYTES:
        raise EmailRefusedError(Refusal.TOO_LARGE)
    breaks = data.count(b"\n") + data.count(b"\r") - data.count(b"\r\n")
    if breaks > MAX_EML_LINES:
        raise EmailRefusedError(Refusal.TOO_MANY_LINES)


class _Counted:
    """The parser's message factory: each part it builds is counted as it is built, so a
    message of thousands of parts stops at the limit instead of being parsed whole (the
    parser reads the parent's headers again for every child it builds)."""

    def __init__(self) -> None:
        self.parts = 0

    def __call__(self, policy: Policy) -> Message:
        self.parts += 1
        if self.parts > MAX_PARTS:
            raise EmailRefusedError(Refusal.TOO_MANY_PARTS)
        return _BoundedMessage(policy=policy)


class _BoundedMessage(Message):
    """A part that refuses, while the parser builds it, what would make the parse
    super-linear: more than `MAX_HEADERS` headers, a `Content-*` header (which the parser
    reads for every child) longer than `MAX_HEADER_CHARS`, nesting past `MAX_PART_DEPTH`,
    and a boundary in an RFC 2231 charset no mail names (the parser decodes it with that
    charset's decoder, punycode's included)."""

    depth = 0

    def set_raw(self, name: str, value: str) -> None:
        if len(self) >= MAX_HEADERS:
            raise EmailRefusedError(Refusal.TOO_MANY_HEADERS)
        if name[:8].lower() == "content-" and len(value) > MAX_HEADER_CHARS:
            raise EmailRefusedError(Refusal.HEADER_TOO_LONG)
        super().set_raw(name, value)

    def attach(self, payload: Message) -> None:  # type: ignore[override]
        depth = self.depth + 1
        if depth > MAX_PART_DEPTH:
            raise EmailRefusedError(Refusal.TOO_DEEP)
        if isinstance(payload, _BoundedMessage):
            payload.depth = depth
        super().attach(payload)

    def get_boundary(self, failobj: object = None) -> object:  # type: ignore[override]
        boundary = self.get_param("boundary")
        if isinstance(boundary, tuple) and boundary[0]:
            _codec(str(boundary[0]))  # refuses a charset that is unknown or no mail's
        return super().get_boundary(failobj)


def _parse(data: bytes) -> Message:
    policy = compat32.clone(message_factory=_Counted())
    try:
        return BytesParser(policy=policy).parsebytes(data)
    except EmailRefusedError:
        raise
    except Exception as exc:  # the parser records defects; anything it raises is a refusal
        raise EmailRefusedError(Refusal.UNDECODABLE) from exc


def _headers(part: Message, names: frozenset[str]) -> dict[str, str]:
    """The first value of each header in `names`, decoded and unfolded; a header that is
    read is bounded before it is decoded (a part holds at most `MAX_HEADERS`, refused as
    it was built). `From` is read leniently: only its address is used, and a display name
    in an unlabelled charset is no reason to refuse."""
    found: dict[str, str] = {}
    for name, value in part.raw_items():
        if len(name) > MAX_HEADER_NAME_CHARS:
            continue
        key = name.strip().lower()
        if key not in names or key in found:
            continue
        if not isinstance(value, str) or len(value) > MAX_HEADER_CHARS:
            raise EmailRefusedError(Refusal.HEADER_TOO_LONG)
        found[key] = collapse_whitespace(_header_text(value, lenient=key == "from"))
    return found


def _header_text(value: str, *, lenient: bool = False) -> str:
    """A header as the bytes it came from, read as UTF-8 (RFC 6532), or refused; a
    lenient read replaces what is not UTF-8."""
    try:
        text = value.encode("ascii", "surrogateescape").decode(
            "utf-8", "replace" if lenient else "strict"
        )
    except UnicodeError as exc:
        raise EmailRefusedError(Refusal.UNDECODABLE) from exc
    return text.replace(NUL, "") if lenient else _safe(text)


def _safe(text: str) -> str:
    """Text Postgres can keep: no NUL and no lone surrogate, which some decoders emit."""
    if NUL in text or contains_surrogate(text):
        raise EmailRefusedError(Refusal.UNDECODABLE)
    return text


# ---- headers ----------------------------------------------------------------------------


def _subject(raw: str | None) -> str:
    """The subject with its RFC 2047 encoded words decoded (whitespace between two of
    them dropped) and the text around them kept as it is, on one line."""
    if not raw:
        return ""
    words: list[str] = []
    position = 0
    last_was_word = False
    for match in _ENCODED_WORD.finditer(raw):
        between = raw[position : match.start()]
        if not (last_was_word and not between.strip()):
            words.append(between)
        words.append(_encoded_word(match))
        position = match.end()
        last_was_word = True
    words.append(raw[position:])
    return collapse_whitespace("".join(words))


def _encoded_word(match: re.Match[str]) -> str:
    charset, kind, text = match.group(1).split("*", 1)[0], match.group(2), match.group(3)
    try:
        if kind in "qQ":
            data = binascii.a2b_qp(text.encode("ascii"), header=True)
        else:
            data = base64.b64decode(text + "=" * (-len(text) % 4), validate=False)
    except (binascii.Error, ValueError, UnicodeError) as exc:
        raise EmailRefusedError(Refusal.UNDECODABLE) from exc
    return _decode(data, charset)  # the charset checked as a body's is


def _sender(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        _, address = parseaddr(raw)
    except Exception:  # no address to read is not a reason to refuse the email
        return None
    return normalize_email(address)


def _sent_at(raw: str | None) -> datetime | None:
    """The `Date`, aware; None when absent or not a date. A Date before 1990, or one a
    datetime cannot hold in UTC, is refused: no real email carries it."""
    if not raw:
        return None
    try:
        when = parsedate_to_datetime(raw)
    except TypeError, ValueError, OverflowError, IndexError:
        return None
    when = when if when.tzinfo is not None else when.replace(tzinfo=UTC)
    try:
        in_utc = when.astimezone(UTC)
    except (OverflowError, ValueError) as exc:
        raise EmailRefusedError(Refusal.DATE_OUT_OF_RANGE) from exc
    if in_utc < EARLIEST_DATE:
        raise EmailRefusedError(Refusal.DATE_OUT_OF_RANGE)
    return when


# ---- the body -----------------------------------------------------------------------------


def _body(message: Message) -> tuple[str, int]:
    """The message's own text, and how many other parts it has. Parts are walked in
    document order with an explicit stack; how many there are and how deep they nest
    was bounded as the parser built them."""
    plain: tuple[Message, dict[str, str]] | None = None
    html: tuple[Message, dict[str, str]] | None = None
    attachments = 0
    pending: list[Message] = [message]
    while pending:
        part = pending.pop()
        headers = _headers(part, _PART_HEADERS)
        kind = _content_type(headers.get("content-type", ""), part.get_default_type())
        if kind.startswith("multipart/") and part.is_multipart():
            children = part.get_payload()
            if isinstance(children, list):
                pending.extend(child for child in reversed(children) if isinstance(child, Message))
            continue
        if part.is_multipart() or kind.startswith("message/") or _is_attachment(headers):
            attachments += 1  # an attached message is never opened, a file never read
        elif kind == "text/plain" and plain is None:
            plain = (part, headers)
        elif kind == "text/html" and html is None:
            html = (part, headers)
        elif kind not in ("text/plain", "text/html"):
            attachments += 1
    return _own_text(plain, html), attachments


def _own_text(
    plain: tuple[Message, dict[str, str]] | None, html: tuple[Message, dict[str, str]] | None
) -> str:
    """The plain part's text, else (or when the plain part is blank) the HTML part's."""
    if plain is not None:
        text = _text_of(*plain)
        if text.strip() or html is None:
            return text
    if html is None:
        raise EmailRefusedError(Refusal.NO_TEXT_PART)
    markup = _text_of(*html, limit=MAX_HTML_BYTES, too_large=Refusal.HTML_TOO_LARGE)
    try:
        return html_to_text(markup)
    except HtmlTooComplexError as exc:
        raise EmailRefusedError(Refusal.HTML_TOO_COMPLEX) from exc


def _content_type(value: str, default: str) -> str:
    """The type a header names, as the parser reads it: the default when malformed."""
    kind = value.split(";", 1)[0].strip().lower()
    return kind if kind.count("/") == 1 else default


def _is_attachment(headers: dict[str, str]) -> bool:
    disposition = headers.get("content-disposition", "")
    if disposition.split(";", 1)[0].strip().lower() == "attachment":
        return True
    return bool(
        _NAME_PARAM.search(disposition) or _NAME_PARAM.search(headers.get("content-type", ""))
    )


def _text_of(
    part: Message,
    headers: dict[str, str],
    *,
    limit: int | None = None,
    too_large: Refusal = Refusal.TOO_LONG,
) -> str:
    """A text part's payload: its transfer encoding undone (base64 leniently, as mail
    clients read it), then decoded strictly with its charset, which is checked first.
    The payload is only ever read as bytes: the parser's text view decodes it with the
    named charset, whatever that charset's decoder costs."""
    encoding = headers.get("content-transfer-encoding", "").lower()
    if encoding not in _READ_ENCODINGS:  # uuencode and the like: not read
        raise EmailRefusedError(Refusal.UNDECODABLE)
    named = _CHARSET_PARAM.search(headers.get("content-type", ""))
    codec = _codec((named.group(1) if named else "") or "utf-8")
    try:
        raw = part.get_payload(decode=True)
    except Exception as exc:  # the standard decoders on a payload they cannot read
        raise EmailRefusedError(Refusal.UNDECODABLE) from exc
    if not isinstance(raw, bytes):
        raise EmailRefusedError(Refusal.UNDECODABLE)
    if limit is not None and len(raw) > limit:
        raise EmailRefusedError(too_large)
    return _decode(raw, codec, named=False)


def _decode(data: bytes, charset: str, *, named: bool = True) -> str:
    """`data` in `charset`, strictly. A charset Python does not know, or one no mail names,
    is refused when the message named it."""
    codec = _codec(charset) if named else charset
    try:
        text = data.decode(codec)
    except LookupError as exc:
        raise EmailRefusedError(Refusal.UNKNOWN_CHARSET) from exc
    except (UnicodeError, ValueError) as exc:
        raise EmailRefusedError(Refusal.UNDECODABLE) from exc
    return _safe(text)


def _codec(charset: str) -> str:
    label = charset.strip().strip("\"'").lower()
    if not label or len(label) > 64:
        raise EmailRefusedError(Refusal.UNKNOWN_CHARSET)
    try:
        info = codecs.lookup(label)
    except (LookupError, ValueError, TypeError) as exc:
        raise EmailRefusedError(Refusal.UNKNOWN_CHARSET) from exc
    if info.name in _NOT_CHARSETS or not getattr(info, "_is_text_encoding", True):
        raise EmailRefusedError(Refusal.UNKNOWN_CHARSET)
    return info.name
