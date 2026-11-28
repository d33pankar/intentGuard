"""Emails (ADR-0034): `parse_eml` reads hostile bytes into the sender's own words, and
`reply_text` keeps those words alone. Pure, no database.

Each refusal is tested at its limit from both sides (the limit passes, one past it is
refused with its reason), so a bound that stopped refusing fails a test; the shapes that
made the standard parser super-linear (many headers or a long `Content-Type`, times many
parts; a boundary in punycode) are timed. With hypothesis: no input raises anything but
`EmailRefusedError`, what comes out is bounded, and `reply_text` and `email_words` are
idempotent, also on the scored text the ingest path reads again.
"""

from __future__ import annotations

import base64
import contextlib
import time
import tracemalloc
from datetime import UTC, datetime, timedelta, timezone

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from intentguard.domain import email_text
from intentguard.domain.email_reply import email_words, reply_parts, reply_text, scored_text
from intentguard.domain.email_text import (
    MAX_EML_BYTES,
    MAX_HEADER_CHARS,
    MAX_HEADERS,
    MAX_HTML_BYTES,
    MAX_PART_DEPTH,
    MAX_PARTS,
    MESSAGES,
    EmailRefusedError,
    Refusal,
    message_ref,
    parse_eml,
)
from intentguard.domain.html_text import MAX_HTML_EVENTS, HtmlTooComplexError, html_to_text
from intentguard.domain.signals import opt_out_detected
from intentguard.domain.speakers import TURN_RE, without_turn_labels
from intentguard.domain.text import MAX_TRANSCRIPT_CHARS, normalize_text
from intentguard.scoring.pipeline import prepare
from support.emails import (
    AGENT_WORDS,
    APPLE_OWN,
    APPLE_REPLY,
    GMAIL_OWN,
    GMAIL_REPLY,
    MESSAGE_ID,
    OUTLOOK_ORIGINAL,
    OUTLOOK_ORIGINAL_OWN,
    OUTLOOK_OWN,
    OUTLOOK_REPLY,
    SENDER,
    SIGNED_OWN,
    SIGNED_REPLY,
    eml,
    nested,
    raw_eml,
)


def _refused(data: bytes) -> Refusal:
    with pytest.raises(EmailRefusedError) as refused:
        parse_eml(data)
    assert str(refused.value) == MESSAGES[refused.value.reason]
    return refused.value.reason


# ---- plain, HTML-only and multipart messages ------------------------------------------------


def test_a_plain_reply_is_its_sender_date_reference_and_own_words() -> None:
    parsed = parse_eml(eml(GMAIL_REPLY))

    assert parsed.sender == SENDER
    assert parsed.sent_at == datetime(2026, 11, 17, 10, 15, tzinfo=timezone(timedelta(hours=5.5)))
    assert parsed.subject == "Re: Your gold card offer"
    assert parsed.reply == GMAIL_OWN and parsed.attachments == 0
    # A reply's subject echoes the agent's: the text is the reply alone.
    assert parsed.text == GMAIL_OWN and not parsed.subject_scored
    assert parsed.message_ref == message_ref(MESSAGE_ID, SENDER)
    # The attribution and the two quoted lines: counted, never kept.
    assert parsed.quoted_lines == 3
    assert parsed.metadata() == {"email": {"attachments": 0, "quoted_lines": 3}}


def test_the_reference_is_a_hash_of_sender_and_id_that_holds_no_address() -> None:
    ref = message_ref(MESSAGE_ID, SENDER)
    assert ref is not None and ref.startswith("msgid:") and len(ref) == len("msgid:") + 32
    assert "@" not in ref and "mail.example.com" not in ref and "asha" not in ref
    # Folding whitespace is not part of the id, so a re-folded resend keeps its reference.
    assert message_ref(" <CAF+reply-1@mail.example.com>\r\n ", SENDER) == ref
    # Two senders' messages that share an id are two references.
    assert message_ref(MESSAGE_ID, "bob@example.org") != ref
    assert message_ref(MESSAGE_ID, None) not in (ref, None)
    assert message_ref("", SENDER) is None and message_ref("  ", SENDER) is None
    assert parse_eml(eml("Hi there", message_id=None)).message_ref is None


def test_a_fresh_subject_is_scored_before_the_reply() -> None:
    parsed = parse_eml(eml("Please call me tomorrow.", subject="Question about the card"))
    assert parsed.subject_scored
    assert parsed.text == "Subject: Question about the card\n\nPlease call me tomorrow."
    for echoed in ("RE: offer", "Fwd: offer", "fw: offer", "Re[2]: offer", "re : offer"):
        assert parse_eml(eml("Fine.", subject=echoed)).text == "Fine.", echoed


def test_a_subject_alone_is_scored_and_no_words_at_all_is_refused() -> None:
    assert parse_eml(eml("", subject="Unsubscribe me")).text == "Subject: Unsubscribe me"
    assert _refused(eml("> only the quote", subject="Re: offer")) == Refusal.EMPTY
    assert _refused(eml("   \n\n", subject=None)) == Refusal.EMPTY


def test_an_html_only_message_is_reduced_to_its_text() -> None:
    markup = (
        "<html><head><title>Offer</title><style>p {color: red}</style>"
        "<script>alert('x')</script></head><body>"
        "<p>Please stop calling me.</p><p>Caf&eacute; &amp; more<br>second line</p>"
        '<div class="gmail_quote"><div>On Mon, 17 Nov 2026 Offers wrote:</div>'
        f"<blockquote>Dear customer, an {AGENT_WORDS}!</blockquote></div>"
        "</body></html>"
    )
    parsed = parse_eml(eml(html=markup, html_only=True, subject="Stop"))

    assert parsed.reply == "Please stop calling me.\n\nCafé & more\nsecond line"
    assert parsed.text.startswith("Subject: Stop\n\n")
    for gone in ("alert", "color", "Offer", AGENT_WORDS, "wrote"):
        assert gone not in parsed.text, gone


def test_a_blockquote_is_quoted_even_without_an_attribution() -> None:
    text = html_to_text("<p>Sure.</p><blockquote><p>Agent's pitch</p></blockquote><p>Bye</p>")
    assert text.splitlines() == ["Sure.", "", "> Agent's pitch", "", "Bye"]
    assert reply_text(text) == "Sure.\n\n\nBye"


def test_a_multipart_message_reads_its_plain_part_and_counts_attachments_unread() -> None:
    secret = b"ATTACHED-" + b"q7" * 40
    data = eml(
        "Yes, I'd like the card.",
        html="<p>HTML twin that is never read</p>",
        attachments=[("offer.pdf", secret), ("photo.jpg", b"\xff\xd8\xff")],
    )
    parsed = parse_eml(data)

    assert parsed.text == "Yes, I'd like the card." and parsed.attachments == 2
    assert "ATTACHED" not in repr(parsed) and "twin" not in repr(parsed)


def test_a_blank_plain_part_falls_back_to_html() -> None:
    parsed = parse_eml(eml("   ", html="<p>The words are here</p>"))
    assert parsed.reply == "The words are here"


def test_an_attached_message_is_counted_and_never_opened() -> None:
    inner = "From: agent@bank.example\nSubject: pitch\n\nBuy now, " + AGENT_WORDS
    data = raw_eml(
        "From: asha.rao@example.com\nSubject: Re: offer\n"
        'Content-Type: multipart/mixed; boundary="m"',
        (
            "--m\r\nContent-Type: text/plain\r\n\r\nSee below, not for me.\r\n"
            f"--m\r\nContent-Type: message/rfc822\r\n\r\n{inner}\r\n--m--\r\n"
        ).encode(),
    )
    parsed = parse_eml(data)
    assert parsed.text == "See below, not for me." and parsed.attachments == 1
    assert AGENT_WORDS not in repr(parsed)


def test_inline_text_with_a_file_name_is_an_attachment() -> None:
    data = raw_eml(
        "From: a@example.com\nContent-Type: multipart/mixed; boundary=m",
        b"--m\r\nContent-Type: text/plain\r\n\r\nMy words\r\n"
        b'--m\r\nContent-Type: text/plain; name="notes.txt"\r\n\r\nfile words\r\n'
        b'--m\r\nContent-Type: text/csv\r\nContent-Disposition: inline; filename="a.csv"'
        b"\r\n\r\na,b\r\n--m--\r\n",
    )
    parsed = parse_eml(data)
    assert parsed.text == "My words" and parsed.attachments == 2


def test_a_message_with_no_text_part_is_refused() -> None:
    data = raw_eml(
        "From: a@example.com\nContent-Type: multipart/mixed; boundary=m",
        b"--m\r\nContent-Type: image/png\r\n\r\n\x89PNG\r\n--m--\r\n",
    )
    assert _refused(data) == Refusal.NO_TEXT_PART


def test_an_unreadable_sender_or_date_is_absent_not_refused() -> None:
    parsed = parse_eml(eml("Hello", sender="Undisclosed recipients:;", date="someday"))
    assert parsed.sender is None and parsed.sent_at is None and parsed.text == "Hello"
    naive = parse_eml(eml("Hello", date="Tue, 17 Nov 2026 10:15:00 -0000"))
    assert naive.sent_at == datetime(2026, 11, 17, 10, 15, tzinfo=UTC)
    assert parse_eml(eml("Hello", sender="ASHA.Rao@Example.COM")).sender == SENDER


def test_a_date_before_1990_or_past_utc_is_refused() -> None:
    for date in ("Mon, 01 Jan 0100 00:00:00 +0000", "Sun, 31 Dec 1989 23:59:59 +0000"):
        assert _refused(eml("Hello", date=None, headers=[("Date", date)])) == (
            Refusal.DATE_OUT_OF_RANGE
        ), date
    assert _refused(
        raw_eml("From: a@example.com\nDate: Fri, 31 Dec 9999 23:59:59 -1400", b"Hi")
    ) == (Refusal.DATE_OUT_OF_RANGE)
    first = parse_eml(eml("Hello", date="Mon, 01 Jan 1990 00:00:00 +0000"))
    assert first.sent_at == datetime(1990, 1, 1, tzinfo=UTC)


def test_turn_labels_in_an_email_are_the_sender_words() -> None:
    """An email is all its sender's: an "Agent:" in the prose cannot hide the rest of it
    from the speaker scope, so the opt-out it holds is read."""
    for prose in (
        "As I told your agent: stop calling me. Customer: please remove my number.",
        "Agent: Sarah handled it. Please stop emailing me. Customer: Asha Rao",
        "Rep: Bob called twice.\nPlease stop emailing me.\nClient: ACME",
    ):
        text = parse_eml(eml(prose)).text
        prepared = prepare(text)
        assert not TURN_RE.search(text) and prepared.scope.value == "whole", prose
        assert opt_out_detected(prepared.scoped), prose
    assert parse_eml(eml("Agent: Sarah")).text == "Agent\u2236 Sarah"  # looks the same


def test_header_text_is_kept_as_written() -> None:
    """Plain text around an encoded word is not re-escaped; a display name the From
    header holds in an unlabelled charset is no reason to refuse (only its address is
    read), while an unlabelled subject, which is stored, is."""
    for plain in ("C:\\users\\bob\\file.txt", "\\u0041 literal", "\\U00110000 x"):
        data = raw_eml(f"From: a@example.com\nSubject: =?utf-8?q?Hello?= {plain}", b"Hi")
        assert parse_eml(data).subject == "Hello " + plain, plain
    latin = b"From: Jos\xe9 <jose@example.com>\r\nSubject: hi\r\n\r\nPlease call me.\r\n"
    assert parse_eml(latin).sender == "jose@example.com"
    encoded = raw_eml("From: =?iso-8859-1?q?Jos=E9?= <jose@example.com>\nSubject: hi", b"Hi")
    assert parse_eml(encoded).sender == "jose@example.com"
    unlabelled = b"From: a@example.com\r\nSubject: caf\xe9\r\n\r\nPlease call me.\r\n"
    assert _refused(unlabelled) == Refusal.UNDECODABLE


# ---- quoted replies in three clients' styles ------------------------------------------------


@pytest.mark.parametrize(
    ("body", "own"),
    [
        (GMAIL_REPLY, GMAIL_OWN),
        (OUTLOOK_REPLY, OUTLOOK_OWN),
        (OUTLOOK_ORIGINAL, OUTLOOK_ORIGINAL_OWN),
        (APPLE_REPLY, APPLE_OWN),
    ],
    ids=["gmail", "outlook", "outlook-original", "apple-mail"],
)
def test_a_client_quoted_reply_keeps_the_sender_words_only(body: str, own: str) -> None:
    assert reply_text(body) == own
    assert AGENT_WORDS not in reply_text(body)
    parsed = parse_eml(eml(body))
    assert parsed.reply == own and parsed.text == own


def test_interleaved_replies_keep_every_own_line() -> None:
    body = "> Do you want the card?\nYes.\n> Shall we call?\nNo, email me.\n"
    assert reply_text(body) == "Yes.\nNo, email me."


ATTRIBUTION = "On Mon, 17 Nov 2026 at 09:00, Offers <o@bank.example> wrote:\n"


@pytest.mark.parametrize(
    ("body", "own", "left_out"),
    [
        (  # bottom-posted: the attribution and its quote go, the reply below stays
            ATTRIBUTION + "> Would you like our card?\n\nNo, stop emailing me.\n",
            "No, stop emailing me.",
            2,
        ),
        (  # inline after a greeting: every own line around the quotes stays
            "Hi,\n\n" + ATTRIBUTION + "> Do you want the card?\nYes.\n> Shall we call?\n"
            "No, email me only.\n",
            "Hi,\n\nYes.\nNo, email me only.",
            3,
        ),
        (  # a wrapped Apple Mail attribution, then the reply below its quote
            "On 17 Nov 2026, at 09:00, Gold Card Offers Customer Desk\n"
            "<offers@bank.example> wrote:\n\n> interested?\n\nStop sending me these.\n",
            "Stop sending me these.",
            3,
        ),
    ],
    ids=["bottom-post", "inline", "apple-wrapped-bottom-post"],
)
def test_an_attribution_that_introduces_a_quote_goes_alone(
    body: str, own: str, left_out: int
) -> None:
    assert reply_parts(body) == (own, left_out)
    assert reply_parts(own) == (own, 0)


def test_forwarded_messages_are_not_the_sender_words() -> None:
    gmail = "FYI\n\n---------- Forwarded message ---------\nFrom: Offers <o@bank.example>\n"
    assert reply_text(gmail) == "FYI"
    apple = "Begin forwarded message:\n\nFrom: Offers\nSubject: pitch\n\nBuy now"
    assert reply_text(apple) == ""
    assert _refused(eml(apple, subject="Fwd: pitch")) == Refusal.EMPTY


def test_a_header_block_that_opens_the_text_is_kept() -> None:
    """A pasted message with its own header has no quote to drop: its first lines are
    its header, and the words after it are the sender's."""
    pasted = "From: asha@example.com\nTo: offers@bank.example\n\nPlease stop calling me."
    assert reply_text(pasted) == pasted
    subject_first = "Subject: Stop\n\n" + pasted
    assert reply_text(subject_first) == subject_first


def test_an_attribution_needs_a_date_and_a_wrote() -> None:
    assert reply_text("On Monday I am free.\nCall me then.") == (
        "On Monday I am free.\nCall me then."
    )
    assert reply_text("Yes\nOn 3 Jan, Bob wrote:\nold") == "Yes"


# ---- signatures ------------------------------------------------------------------------------


def test_a_signature_after_the_delimiter_is_dropped() -> None:
    assert reply_text(SIGNED_REPLY) == SIGNED_OWN
    assert "98765" not in parse_eml(eml(SIGNED_REPLY)).text
    assert reply_text("Thanks\n--\nAsha") == "Thanks"  # the delimiter's space often goes


def test_rules_and_blank_lines_at_the_ends_go() -> None:
    assert reply_text("\n\n  Yes please  \n\n____\n=====\n") == "  Yes please"


# ---- charsets --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("words", "charset", "cte"),
    [
        ("Café olé, merci", "iso-8859-1", "quoted-printable"),
        ("Gracias, señor", "windows-1252", "8bit"),
        ("नमस्ते, कृपया कॉल करें", "utf-8", "base64"),
        ("日本語のメールです", "shift_jis", "base64"),
        ("请给我打电话", "gb2312", "base64"),
    ],
)
def test_charsets_are_decoded_strictly(words: str, charset: str, cte: str) -> None:
    parsed = parse_eml(eml(words, charset=charset, cte=cte, subject="Re: hi"))
    assert parsed.text == words


def test_encoded_word_subjects_are_decoded() -> None:
    encoded = "=?utf-8?b?" + base64.b64encode("कार्ड के बारे में".encode()).decode() + "?="
    data = raw_eml(f"From: a@example.com\nSubject: {encoded} =?iso-8859-1?q?caf=E9?=", b"Hi")
    assert parse_eml(data).subject == "कार्ड के बारे मेंcafé"


def test_a_charset_python_does_not_know_is_refused_not_guessed() -> None:
    header = "From: a@example.com\nContent-Type: text/plain; charset="
    assert _refused(raw_eml(header + "x-klingon", b"Hello")) == Refusal.UNKNOWN_CHARSET
    assert parse_eml(raw_eml(header + "utf-8", b"Hello")).text == "Hello"
    # Python knows these, but no mail charset names them: refused all the same.
    for codec in ("punycode", "idna", "unicode_escape", "zlib", "rot13"):
        assert _refused(raw_eml(header + codec, b"Hello")) == Refusal.UNKNOWN_CHARSET, codec
    subject = "From: a@example.com\nSubject: =?x-klingon?q?hi?="
    assert _refused(raw_eml(subject, b"Hello")) == Refusal.UNKNOWN_CHARSET


def test_bytes_that_do_not_decode_are_refused() -> None:
    utf8 = "From: a@example.com\nContent-Type: text/plain; charset=utf-8"
    assert _refused(raw_eml(utf8, b"caf\xe9")) == Refusal.UNDECODABLE
    assert parse_eml(raw_eml(utf8, "café".encode())).text == "café"
    no_charset = "From: a@example.com"  # read as UTF-8, a superset of the default ASCII
    assert _refused(raw_eml(no_charset, b"\xff\xfe")) == Refusal.UNDECODABLE
    raw_header = "From: a@example.com\nSubject: caf\udce9"  # a Latin-1 byte, unlabelled
    data = raw_header.encode("utf-8", "surrogateescape") + b"\r\n\r\nHello"
    assert _refused(data) == Refusal.UNDECODABLE
    assert _refused(raw_eml(utf8, b"Hello\x00there")) == Refusal.UNDECODABLE
    b64 = utf8 + "\nContent-Transfer-Encoding: base64"
    assert parse_eml(raw_eml(b64, b"SGVsbG8")).text == "Hello"  # padding mended, as clients do
    assert _refused(raw_eml(b64, base64.b64encode(b"caf\xe9"))) == Refusal.UNDECODABLE
    uue = utf8 + "\nContent-Transfer-Encoding: x-uuencode"
    assert _refused(raw_eml(uue, b"begin 644 a\n#86)C\n`\nend")) == Refusal.UNDECODABLE


# ---- limits, each from both sides -----------------------------------------------------------


def test_the_size_limit() -> None:
    head = b"From: a@example.com\r\n\r\n"
    line = b"y" + b" " * 61 + b"\r\n"  # 64 bytes, one character once trailing space goes
    lines, rest = divmod(MAX_EML_BYTES - len(head), len(line))
    exact = head + line * lines + b"y" * rest
    assert len(exact) == MAX_EML_BYTES
    assert parse_eml(exact).text
    assert _refused(exact + b"y") == Refusal.TOO_LARGE


def test_the_line_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(email_text, "MAX_EML_LINES", 50)
    data = b"From: a@example.com\n\n" + b"yes\n" * 48  # 50 line breaks
    assert parse_eml(data).text
    assert _refused(data + b"\r") == Refusal.TOO_MANY_LINES


def test_the_nesting_limit() -> None:
    assert parse_eml(nested(MAX_PART_DEPTH)).reply == "Yes, send me the details."
    assert _refused(nested(MAX_PART_DEPTH + 1)) == Refusal.TOO_DEEP


def test_the_parser_itself_stops_at_the_bounds() -> None:
    """The bounds hold inside the parse, not after it: parts, nesting and headers are
    refused while the standard parser builds the message."""
    many = raw_eml(
        "From: a@example.com\nContent-Type: multipart/mixed; boundary=b",
        b"--b\r\n\r\nx\r\n" * MAX_PARTS + b"--b--\r\n",
    )
    shapes = {
        Refusal.TOO_MANY_PARTS: many,
        Refusal.TOO_DEEP: nested(MAX_PART_DEPTH + 1),
        Refusal.TOO_MANY_HEADERS: b"X-A: 1\n" * (MAX_HEADERS + 1) + b"\nHi",
    }
    for reason, data in shapes.items():
        with pytest.raises(EmailRefusedError) as refused:
            email_text._parse(data)
        assert refused.value.reason == reason
    email_text._parse(nested(MAX_PART_DEPTH))  # the limits themselves parse


def test_containers_are_counted_as_the_parser_builds_them_not_as_words() -> None:
    """Only real parts count: a plain email that mentions `message/` or `boundary=` forty
    times is read, while forty real parts past the limit stop the parse as it builds."""
    urls = "\n".join(f"https://support.example.com/message/{n}" for n in range(40))
    assert parse_eml(eml("Not happy with these:\n" + urls)).text.startswith("Not happy")
    assert parse_eml(eml("\n".join("the boundary=value setting" for _ in range(40)))).text
    attached = b"".join(
        b"--m\r\nContent-Type: message/rfc822\r\n\r\nFrom: x@y.z\r\n\r\nInner\r\n"
        for _ in range(MAX_PARTS)
    )
    data = raw_eml(
        "From: a@example.com\nContent-Type: multipart/mixed; boundary=m",
        b"--m\r\nContent-Type: text/plain\r\n\r\nHi\r\n" + attached + b"--m--\r\n",
    )
    assert _refused(data) == Refusal.TOO_MANY_PARTS


def test_a_boundary_in_a_charset_no_mail_names_is_refused_before_it_is_decoded() -> None:
    """RFC 2231 lets a parameter name its charset; the parser decodes a boundary with it,
    so punycode (quadratic) or an escape codec is refused first; a mail charset is read."""
    for charset in ("punycode", "idna", "unicode-escape", "x-klingon"):
        data = raw_eml(
            f"From: a@example.com\nContent-Type: multipart/mixed; boundary*={charset}''b",
            b"--b\r\nContent-Type: text/plain\r\n\r\nHi\r\n--b--\r\n",
        )
        assert _refused(data) == Refusal.UNKNOWN_CHARSET, charset
    continued = raw_eml(
        "From: a@example.com\nContent-Type: multipart/mixed; boundary*0*=punycode''a; "
        "boundary*1*=b",
        b"--ab\r\n\r\nHi\r\n--ab--\r\n",
    )
    assert _refused(continued) == Refusal.UNKNOWN_CHARSET
    plain = raw_eml(
        "From: a@example.com\nContent-Type: multipart/mixed; boundary*=us-ascii'en'bb",
        b"--bb\r\nContent-Type: text/plain\r\n\r\nHi there\r\n--bb--\r\n",
    )
    assert parse_eml(plain).text == "Hi there"


def test_the_parts_limit() -> None:
    def parts(n: int) -> bytes:
        body = b"--m\r\nContent-Type: text/plain\r\n\r\nHello\r\n"
        body += b"--m\r\nContent-Type: image/png\r\n\r\nx\r\n" * (n - 2)
        return raw_eml(
            "From: a@example.com\nContent-Type: multipart/mixed; boundary=m", body + b"--m--"
        )

    assert parse_eml(parts(MAX_PARTS)).attachments == MAX_PARTS - 2
    assert _refused(parts(MAX_PARTS + 1)) == Refusal.TOO_MANY_PARTS


def test_the_header_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    def subject(n: int) -> bytes:
        return raw_eml("From: a@example.com\nSubject: " + "s" * (n - 1), b"Hello")

    assert parse_eml(subject(MAX_HEADER_CHARS)).subject == "s" * (MAX_HEADER_CHARS - 1)
    assert _refused(subject(MAX_HEADER_CHARS + 2)) == Refusal.HEADER_TOO_LONG
    # A header that is never read may be long: only what is decoded is bounded.
    long_unread = raw_eml("From: a@example.com\nX-Trace: " + "t" * 50_000, b"Hello")
    assert parse_eml(long_unread).text == "Hello"
    # A `Content-*` header, which the parser reads for every part, is bounded as it is read.
    content = raw_eml("From: a@example.com\nContent-Type: text/plain; x=" + "y" * 5_000, b"Hi")
    assert _refused(content) == Refusal.HEADER_TOO_LONG
    monkeypatch.setattr(email_text, "MAX_HEADERS", 3)
    three = "From: a@example.com\nX-A: 1\nX-B: 2"
    assert parse_eml(raw_eml(three, b"Hello")).text
    assert _refused(raw_eml(three + "\nX-C: 3", b"Hello")) == Refusal.TOO_MANY_HEADERS


def test_the_html_limits() -> None:
    def markup(events: int) -> str:
        return "<b>" * (events - 1) + "x"

    assert html_to_text(markup(MAX_HTML_EVENTS)) == "x"
    with pytest.raises(HtmlTooComplexError):
        html_to_text(markup(MAX_HTML_EVENTS + 1))
    busy = "<a>x" * (MAX_HTML_EVENTS // 2 + 1)  # under the size limit, past the events
    assert len(busy) < MAX_HTML_BYTES
    assert _refused(eml(html=busy, html_only=True)) == Refusal.HTML_TOO_COMPLEX
    # An HTML part is reduced only up to its size limit (its parser's memory grows with it).
    # The builder ends the part with a newline: the part is exactly at the limit.
    words = "<p>" + "y" * 100_000 + "</p>"
    pairs, spaces = divmod(MAX_HTML_BYTES - 1 - len(words), len("<i></i>"))
    exact = words + "<i></i>" * pairs + " " * spaces
    assert len(exact.encode()) + 1 == MAX_HTML_BYTES
    assert parse_eml(eml(html=exact, html_only=True, cte="base64")).reply == "y" * 100_000
    too_big = eml(html=exact + "z", html_only=True, cte="base64")
    assert _refused(too_big) == Refusal.HTML_TOO_LARGE


def test_the_text_limit() -> None:
    words = ("word " * (MAX_TRANSCRIPT_CHARS // 5))[: MAX_TRANSCRIPT_CHARS - 1] + "x"
    assert len(parse_eml(eml(words, subject=None, cte="base64")).text) == MAX_TRANSCRIPT_CHARS
    assert _refused(eml(words + "y", subject=None, cte="base64")) == Refusal.TOO_LONG


def test_the_parser_multipliers_stop_as_the_parts_are_built() -> None:
    """The standard parser reads a part's headers again for every child it builds, so
    many headers, or a long `Content-Type`, times many parts was super-linear (tens of
    seconds for a few hundred KiB). The parts, the headers and a `Content-*` header's
    length are refused as they are built, so each shape stops within a second."""
    many_headers = b"".join(b"X-%d: v\n" % n for n in range(40_000))
    long_type = b"Content-Type: multipart/mixed; boundary=b; x=" + b"\xe9" * 700_000 + b"\n"
    shapes = {
        "headers x parts": (
            many_headers + b"Content-Type: multipart/mixed; boundary=b\n\n" + b"--b\n\n" * 20_000,
            Refusal.TOO_MANY_HEADERS,
        ),
        "the limit of headers x the limit of parts": (
            b"".join(b"X-%d: v\n" % n for n in range(MAX_HEADERS - 2))
            + b"Content-Type: multipart/mixed; boundary=b\n\n"
            + b"--b\n\nx\n" * (MAX_PARTS - 1)
            + b"--b--\n",
            None,
        ),
        "long type x parts": (long_type + b"\n" + b"--b\n\n" * 40_000, Refusal.HEADER_TOO_LONG),
        "empty parts": (
            b"Content-Type: multipart/mixed; boundary=b\n\n" + b"--b\n\n" * 49_000,
            Refusal.TOO_MANY_PARTS,
        ),
        "punycode boundary": (
            b"Content-Type: multipart/mixed; boundary*=punycode''" + b"a" * 4_000 + b"\n\n",
            Refusal.UNKNOWN_CHARSET,
        ),
    }
    for name, (data, reason) in shapes.items():
        started = time.perf_counter()
        if reason is None:
            assert parse_eml(data).text == "x", name
        else:
            assert _refused(data) == reason, name
        assert time.perf_counter() - started < 1, name


def test_an_expansion_by_nfkc_is_refused_in_bounded_time_and_memory() -> None:
    """U+FDFA is one character NFKC writes as eighteen: a 1 MiB UTF-16 body of it would
    have been 9.4 million characters and 600 MiB before the length cap. The folded length
    is capped as soon as NFKC returns, and controls go in one pass, not a character at a
    time."""
    body = chr(0xFDFA).encode("utf-16-le") * ((MAX_EML_BYTES - 400) // 2)
    data = raw_eml("From: a@example.com\nContent-Type: text/plain; charset=utf-16-le", body)
    tracemalloc.start()
    started = time.perf_counter()
    try:
        assert _refused(data) == Refusal.TOO_LONG
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert time.perf_counter() - started < 2
    assert peak < 80 * 1024 * 1024
    assert len(email_words(chr(0xFDFA) * 1_000)) == 18_000  # a short text still folds


def test_hostile_shapes_finish_quickly() -> None:
    """The shapes that make the standard parsers slow, each bounded or refused: a deep
    nest over many lines, a header of thousands of encoded words, a parameter storm, and
    HTML that never closes its tags."""
    many_lines = nested(MAX_PART_DEPTH, "a\n" * 99_000)
    words = "=?utf-8?q?a?= " * 300
    storm = raw_eml(
        "From: a@example.com\nContent-Type: multipart/mixed; boundary=m" + "; a" * 300_000,
        b"--m\r\n\r\nHi\r\n--m--",
    )
    unclosed = eml(html="<a " * 80_000, html_only=True)
    # Punycode's decoder is quadratic: the parser's own text view would run it on the
    # payload, so the charset is refused before any payload is read.
    punycode = raw_eml(
        "From: a@example.com\nContent-Type: text/plain; charset=punycode",
        b"\xe9" * 60 + (b"a" * 60 + b"\r\n") * 15_000,
    )
    assert _refused(punycode) == Refusal.UNKNOWN_CHARSET
    for data in (many_lines, raw_eml(f"From: a@example.com\nSubject: {words}", b"Hi"), storm):
        started = time.perf_counter()
        with contextlib.suppress(EmailRefusedError):
            parse_eml(data)
        assert time.perf_counter() - started < 5
    started = time.perf_counter()
    with pytest.raises(EmailRefusedError):
        parse_eml(unclosed)
    assert time.perf_counter() - started < 5


# ---- properties -----------------------------------------------------------------------------

_LINES = st.sampled_from(
    [
        "",
        " ",
        "Yes please",
        "> quoted",
        "  >> deeper",
        "--",
        "-- ",
        "-----Original Message-----",
        "---------- Forwarded message ---------",
        "Begin forwarded message:",
        "On 3 Jan 2026, Bob wrote:",
        "On 3 Jan 2026, Bob",
        "wrote:",
        "On Monday",
        "From: a@b.c",
        "*From:* Offers",
        "Sent: today",
        "To: me",
        "Subject: hi",
        "Subject:",
        "________",
        "Agent: hello",
        "\r",
        "x\u2028y",
    ]
)
_BODIES = st.lists(_LINES | st.text(max_size=12), max_size=14).map("\n".join)
_HEADERS = st.sampled_from(
    [
        "From: a@example.com",
        "From: =?utf-8?q?A?= <a@example.com>",
        "Subject: =?utf-8?b?w6k=?=",
        "Subject: =?bogus?q?x?=",
        "Subject: Re: hi",
        "Date: Tue, 17 Nov 2026 10:15:00 +0530",
        "Date: 99 Foo 99999 99:99",
        "Message-ID: <a@b>",
        "Content-Type: multipart/mixed; boundary=m",
        "Content-Type: multipart/alternative; boundary=n",
        "Content-Type: text/html; charset=latin1",
        "Content-Type: text/plain; charset=punycode",
        "Content-Type: message/rfc822",
        "Content-Transfer-Encoding: base64",
        "Content-Transfer-Encoding: quoted-printable",
        "Content-Disposition: attachment",
        "--m",
        "--m--",
        "--n",
        "",
        "<p>hi</p><blockquote>q</blockquote>",
        "=E9=",
        "SGk=",
    ]
)
_MESSAGES = st.lists(_HEADERS | st.text(max_size=10), max_size=24).map(
    lambda lines: "\r\n".join(lines).encode("utf-8", "surrogateescape")
)


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.binary(max_size=600) | _MESSAGES)
def test_no_input_raises_anything_but_a_refusal(data: bytes) -> None:
    try:
        parsed = parse_eml(data)
    except EmailRefusedError as refused:
        assert refused.reason in Refusal
        assert str(refused) == MESSAGES[refused.reason]
        return
    assert parsed.text.strip() and len(parsed.text) <= MAX_TRANSCRIPT_CHARS
    assert "\x00" not in parsed.text and parsed.attachments >= 0
    assert email_words(parsed.text) == parsed.text  # ingest reads it again, unchanged
    assert not TURN_RE.search(parsed.text)  # every word is the sender's
    assert parsed.message_ref is None or len(parsed.message_ref) == len("msgid:") + 32


@settings(max_examples=400, deadline=None)
@given(_BODIES)
def test_reply_text_is_idempotent_and_never_grows(body: str) -> None:
    once, left_out = reply_parts(body)
    assert reply_parts(once) == (once, 0)
    assert len(once) <= len(body) and left_out >= 0
    assert not any(line.lstrip().startswith(">") for line in once.split("\n"))
    words = email_words(body)
    assert email_words(words) == words and not TURN_RE.search(words)


@settings(max_examples=300, deadline=None)
@given(st.text(max_size=40) | _LINES, _BODIES)
def test_the_scored_text_reads_the_same_a_second_time(subject: str, body: str) -> None:
    text = scored_text(subject, reply_text(body))
    assert reply_text(text) == text
    # As `parse_eml` builds it, and as ingest reads it back.
    reply = reply_text(normalize_text(body))
    parsed_like = without_turn_labels(scored_text(normalize_text(subject), reply))
    assert email_words(parsed_like) == parsed_like


@settings(max_examples=100, deadline=None)
@given(st.text(max_size=200))
def test_html_reduction_never_raises_anything_but_its_refusal(markup: str) -> None:
    try:
        text = html_to_text(markup, max_events=50)
    except ValueError:
        return
    assert len(text) <= len(markup) * 3 + 10
