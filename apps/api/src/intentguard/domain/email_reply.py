"""An email's own words (ADR-0034): the reply without the thread it quotes.

`reply_parts(body)` keeps the sender's lines and counts the others. A quoted line (`>`)
goes, and so does the "On <date>, <someone> wrote:" attribution that introduces a quote
(on one line or wrapped onto two); the sender's lines around them stay, so an inline or
a bottom-posted reply keeps its words. The text is cut at the first signature delimiter
(`-- `), "-----Original Message-----" or forwarded-message line, attribution that
introduces no `>` quote (a client that quotes without marks), or quoted header block (a
`From:` line with a `Sent:`, `Date:`, `To:`, `Cc:` or `Subject:` line among the next
four) that does not open the text (a pasted message's own header).

`email_words(text)` is what ingest stores of any email text: normalized as the pipeline
reads it, the reply alone, and no turn label left in it, since every word of an email is
its sender's (an "Agent:" in the prose must not hide the rest from the speaker scope).
Every rule here is linear in the input and idempotent, also on the scored text, which
ingest reads again.
"""

from __future__ import annotations

import re

from intentguard.domain.speakers import without_turn_labels
from intentguard.domain.text import collapse_whitespace, normalize_text

SUBJECT_PREFIX = "Subject: "
# What NFKC may expand an email's text to before it is refused: a 1 MiB body of plain
# text never comes near; U+FDFA expands 18 times (`domain.text.TextTooLongError`).
MAX_FOLDED_CHARS = 2 * 1024 * 1024
_REPLY_SUBJECT = re.compile(r"(?:re|fwd?)\s*(?:\[\d{1,4}\])?\s*:", re.IGNORECASE)
# A line of a quoted message's header block, possibly bold in a converted message.
_HEADER_LINE = re.compile(r"\*{0,2}(from|sent|date|to|cc|subject)\s*:", re.IGNORECASE)
_SEPARATORS = frozenset({"original message", "forwarded message"})
_SEPARATOR_CHARS = frozenset("-_=*~ ")
_HEADER_FOLLOWERS = frozenset({"sent", "date", "to", "cc", "subject"})
_FROM_LOOKAHEAD = 4  # lines after a `From:` line where its block's next header may be


def email_words(text: str) -> str:
    """An email text as it is stored and scored: normalized, its reply alone
    (`reply_text`), with no turn label left in it. Idempotent. Raises
    `TextTooLongError` when NFKC expands it past `MAX_FOLDED_CHARS`."""
    return without_turn_labels(reply_text(normalize_text(text, max_chars=MAX_FOLDED_CHARS)))


def scored_text(subject: str, reply: str) -> str:
    """What is scored of an email: the reply, with `Subject: <subject>` first unless the
    subject is empty or a reply's or a forward's, which repeat the agent's."""
    subject = collapse_whitespace(subject)
    line = SUBJECT_PREFIX + subject if subject and not is_reply_subject(subject) else ""
    return "\n\n".join(part for part in (line, reply) if part)


def is_reply_subject(subject: str) -> bool:
    return _REPLY_SUBJECT.match(subject.strip()) is not None


def reply_text(body: str) -> str:
    """The sender's own words in `body` (`reply_parts`)."""
    return reply_parts(body)[0]


def reply_parts(body: str) -> tuple[str, int]:
    """The sender's own words in `body`, and how many of its other lines (not blank) were
    left out: quotes, attributions, the thread below a cut, a signature."""
    lines = [line.rstrip() for line in body.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    own = [line for line, gone in zip(lines, _introduced_quotes(lines), strict=True) if not gone]
    follows = [_header_follower(line) for line in own]
    head = _head(own)
    end = len(own)
    for index, line in enumerate(own):
        if _cuts(own, follows, index, line, opens=index == head):
            end = index
            break
    kept = own[:end]
    while kept and (not kept[-1].strip() or _is_rule(kept[-1])):
        kept.pop()
    start = 0
    while start < len(kept) and not kept[start].strip():
        start += 1
    reply = kept[start:]
    left_out = sum(1 for line in lines if line.strip()) - sum(1 for line in reply if line.strip())
    return "\n".join(reply), left_out


def _introduced_quotes(lines: list[str]) -> list[bool]:
    """Which lines go before the cut: every quoted line, and each attribution whose next
    line that is not blank is quoted (the wrapped first line of a two-line attribution
    with it). The next non-blank line is found in one pass from the end."""
    quoted = [line.lstrip().startswith(">") for line in lines]
    following: list[int] = [len(lines)] * (len(lines) + 1)
    for index in range(len(lines) - 1, -1, -1):
        following[index] = index if lines[index].strip() else following[index + 1]
    gone = list(quoted)
    for index, line in enumerate(lines):
        stripped = line.strip()
        if quoted[index] or not _is_attribution(lines, index, stripped):
            continue
        wrapped = not stripped.endswith("wrote:")
        after = index + (2 if wrapped else 1)
        quote = following[after] if after <= len(lines) else len(lines)
        if quote < len(lines) and quoted[quote]:
            gone[index] = True
            if wrapped:
                gone[index + 1] = True
    return gone


def _head(lines: list[str]) -> int:
    """The first line of the text past any leading `Subject:` lines."""
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped and not stripped.lower().startswith("subject:"):
            return index
    return len(lines)


def _cuts(own: list[str], follows: list[bool], index: int, line: str, *, opens: bool) -> bool:
    stripped = line.strip()
    if stripped == "--":
        return True
    if stripped.startswith("-") and stripped.strip("- ").lower() in _SEPARATORS:
        return True
    if stripped.lower() == "begin forwarded message:":
        return True
    if _is_attribution(own, index, stripped):
        return True
    header = _HEADER_LINE.match(stripped)
    if header is None or header.group(1).lower() != "from" or opens:
        return False
    return any(follows[index + 1 : index + 1 + _FROM_LOOKAHEAD])


def _is_attribution(lines: list[str], index: int, stripped: str) -> bool:
    """ "On <date>, <someone> wrote:", which a long name may wrap onto a second line."""
    if not stripped.startswith("On ") or not any(ch.isdigit() for ch in stripped):
        return False
    if stripped.endswith("wrote:"):
        return True
    return index + 1 < len(lines) and lines[index + 1].strip().endswith("wrote:")


def _header_follower(line: str) -> bool:
    header = _HEADER_LINE.match(line.strip())
    return header is not None and header.group(1).lower() in _HEADER_FOLLOWERS


def _is_rule(line: str) -> bool:
    stripped = line.strip()
    return len(stripped) >= 2 and set(stripped) <= _SEPARATOR_CHARS
