"""Masking of phone numbers, email addresses and other identifiers in free text
(ADR-0024, ADR-0036).

Pure, like the rest of `domain`: the caller passes the organization's region (to read
numbers written without a country code) and, for a submission, the raw identifier
values it carried, so a number written in a way the matcher does not read is masked
all the same. The masks hold no digit, no number word and no `@`, so a mask is never
read as what it replaced and masking text that reads naturally a second time changes
nothing (text that glues a number to a word, or follows one keyword with two codes, may
mask a little more the second time, never less). Every pattern is bounded and linear: a
transcript may be 200,000 characters, an unbounded local part backtracks quadratically
on a long run of digits or dots, and a word class that overlaps what joins two words
backtracks exponentially (`_spoken_email`): `test_masking_egress.py` holds both
profiles to a bound on adversarial runs of each kind.

Two profiles share one core (what a matcher reads as a phone or an address, the stored
identifiers, PAN-like tokens, and a 6-digit code next to `otp`, `code` or `pin`):

- **`STORED`** (the default): what stays stored under `mask_pii`, and what review notes
  and reasons become. Conservative, so ordinary text stays as it was: on top of the
  core, emails written loosely (spaces around `@`, a line break after it,
  `user@localhost`, `user@[203.0.113.5]`) and spoken or bracketed ones (`jane dot doe at
  example dot com`, `jane[at]example[dot]com`) ending in a common top-level domain or a
  listed country code, so "meet at the office" and "look at the dot on the map" stay.
- **`EGRESS`**: what leaves for an LLM provider (ADR-0036). Privacy over fidelity: it
  also masks an `@` said as "at the rate" or "at sign", `underscore`/`dash` and fillers
  inside a spoken address, spaces around a written `.`, any label after a spoken `dot`,
  Devanagari `एट`/`ऐट` (also `एट द रेट`) and `डॉट`/`डाट`/`डोट`; numbers read out as words
  (7 or more number tokens in English, romanized Hindi or Devanagari, digits mixed in,
  fillers like "um" between them); any run of 9 or more digits once separators (spaces,
  `-`, `.`, `,`, `_`, `/`, `:`, `+`, `'`, brackets, invisible characters, a filler or two)
  are set aside; a PAN-like token in lower case or with a space; 6 or more single
  digits or number words read one by one (an OTP); and a 4- to 8-digit code a few words
  after `otp`, `code` or `pin`. It over-masks
  rate lists, years in a row, timestamps, reference numbers and long amounts, and a
  sentence like "look at it. In the end" (an `at`, a word, a full stop and a short
  top-level label), by design: they leave as `[number]` or `[email]`, where the stored
  profile leaves them as they were. What neither detects: letters spelled one by one,
  `period` or `point` for a dot, an address with no spaces, a name followed by spoken
  digits, a letter O for a zero inside a number, two groups of digits joined by a word,
  amounts said in tens and hundreds, a CVV, an IFSC, a passport number, an account number
  of fewer than 9 digits.

**Numbers first, then addresses** (both profiles). A number written in groups is masked
before an address is read: the phone matcher, the submitted phones, and for `EGRESS` number
words, digit runs and PAN-like tokens, then the spoken and written addresses, then a code by
its keyword. An address pattern that ran first could take the last group of a number for the
local part of an address ("98765 43210 at work. In case ..." read `43210 at work. In` as one)
and leave the groups before it readable, to a provider or in the stored text. The address
patterns read a number's mask as part of an address (`[phone]@example.com`, `rahul[number]
at gmail dot com`), so an address whose local part is a number is still masked whole. A
submitted address the pattern does not read (no top-level label: `rahul_9876543210@localcorp`)
is masked by value before the numbers, which would otherwise take its digits. `STORED`
gives the phone matcher a second look at what is written next to an address mask (it
refuses a number a letter touches, and reads `98765 43210 9876543210` of an address's
digits as one chain), a window of it and not the text. A code by its keyword (`otp 482913`)
is one run of digits, which an address pattern reads whole or not at all, so it comes
last, where the few words a keyword may be apart from its code count an address as one
word; a PAN-like token is masked after it too (`EGRESS`: and before the addresses, for one
with a space in it), when a code glued to it is a mask.

**Over customer turns** (`EGRESS`). The scoped text is the customer's turns without the
agent's, so a number or an address the customer dictates with the agent answering between
the parts is on adjacent lines. A turn's break (`\nCustomer: `) is read as one private-use
character (`_TURN`) for the length of the call: number words, digits, spoken and written
addresses and a submitted phone run on through it, and through up to three turns that say
only fillers ("um", "uh", "hmm", "ok", the agent's questions answered with "yes", "right",
"sure", "haan", "जी": a turn of nothing else, which the profile keeps as it was said). Each
turn then gets a mask of its own, so the turns stay; a turn that says anything breaks the
chain. The `STORED` profile reads no run across a turn.

Names, addresses and other free-form identifiers are not detected by either profile:
masking is best-effort, as the consent statement says.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final, Literal

import phonenumbers

type Profile = Literal["stored", "egress"]
STORED: Final = "stored"
EGRESS: Final = "egress"

PHONE_MASK = "[phone]"
EMAIL_MASK = "[email]"
NUMBER_MASK = "[number]"
PAN_MASK = "[pan]"
CODE_MASK = "[code]"
# A word character of every script, Devanagari's combining vowel signs included (they are
# marks, not letters, so `\w` and `\b` miss them).
_LETTER = "\\w\u0900-\u097f"
_NOT_IN_WORD_BEFORE = rf"(?<![{_LETTER}])"
_NOT_IN_WORD_AFTER = rf"(?![{_LETTER}])"
# Invisible format characters a number may hide between its digits.
_INVISIBLE = "\u00ad\u200b\u200c\u200d\u2060\ufeff"

# A customer turn's break while the egress profile reads a text. The scoped text is the
# customer's turns, each after the first opening a line `Customer: ...`; every such
# `_TURN_BREAK` is read as `_TURN`, one character that no normalized text holds
# (private-use characters are dropped by `normalize_text`), so a number or an address
# continued in the next turn is one run and the patterns below need no notion of lines. The
# breaks are put back when masking is done. What a mask spans of them is masked turn by turn
# (`_mask_parts`), so the turns stay.
_TURN = "\ue000"
_TURN_BREAK = "\nCustomer: "
# What a customer says to fill a silence, or to answer the agent who read a part of the number
# back ("is that 98765?" - "yes", then the rest): a turn of nothing else between the parts of
# a number or an address does not break it. Whole words only: each is used between separators.
_FILLER = (
    r"(?:um+|uh+|er+|ah+|hm+|mm+|mhm|ok|okay|like|"
    r"yes|yeah|yep|yup|ya+|right|sure|correct|alright|"
    r"haa?n|ha+|ji|theek|thik|acha|accha|achha|hai|"
    r"उम्म|उम|हम्म|हम|ओके|अं|ऊं|ऊँ|हाँ|हां|हा|जी|ठीक|अच्छा|है)"
)
_FILLER_GAP = r"[ \t,.…]"
# A turn of up to three fillers and nothing else, spaces and punctuation between them (a
# separator is required between two, so a run of letters is read one way only).
_FILLER_TURN = rf"{_FILLER}(?:{_FILLER_GAP}{{1,20}}{_FILLER}){{0,2}}{_FILLER_GAP}{{0,20}}"
# A turn break, then up to three turns of fillers alone, each closed by a break of its own:
# the gap between two parts of an address that the next turn continues.
_TURN_GAP = rf"{_TURN}(?:{_FILLER_TURN}{_TURN}){{0,3}}"

# ---- emails ---------------------------------------------------------------------------
_COMMON_TLDS = "com|org|net|edu|gov|info|biz|io|co|in|uk|ae|sg|au|ca|de|fr|nz|za|ie|jp|hk|ch|nl|es"
# What a number leaves in the text. Numbers are masked before addresses are read (see the
# module docstring), so an address that holds a number (`9876543210@example.com`, `rahul 9876543210
# at gmail dot com`) holds its mask by then, and the patterns below read the mask as part of the
# address: they take it for the word characters it replaced. `[email]` is not among them.
_NUMERIC_MASKS = "|".join(re.escape(m) for m in (PHONE_MASK, NUMBER_MASK, CODE_MASK, PAN_MASK))


def _email(dot_spacing: str, *, space: str = "[ \\t]", wide: str = "\\s") -> re.Pattern[str]:
    """A plausible written address: a local part of up to 64 characters (a number's mask
    counts as one), `@` (spaces around it, or a line break after it), and up to eight labels
    and a top-level label of letters, an IP literal in brackets (a mask stands for the digits
    of a long one), or `localhost`."""
    local = rf"(?:[\w.%+\-]|{_NUMERIC_MASKS})"
    label = rf"(?:[\w\-]|{_NUMERIC_MASKS})"
    literal = rf"(?:[0-9A-Fa-f:.]|{_NUMERIC_MASKS})"
    return re.compile(
        rf"{local}{{1,64}}{space}{{0,3}}@{wide}{{0,3}}"
        rf"(?:(?:{label}{{1,63}}{dot_spacing}\.{dot_spacing}){{1,8}}[^\W\d_]{{2,24}}"
        rf"|\[(?:{literal}{{2,45}}|{_NUMERIC_MASKS})\]|localhost\b)"
    )


_EMAIL = _email("")
_EMAIL_EGRESS = _email("[ \\t]{0,2}", space=rf"[ \t{_TURN}]", wide=rf"[\s{_TURN}]")


def _spoken_email(*, egress: bool) -> re.Pattern[str]:
    """A spoken or obfuscated address: words joined by a dot, `at` between the local
    part and the domain, ending in a dot and a top-level label. A written `.` sits
    between its labels (`STORED`: "settled it at home. My daughter" is no address); a
    spoken or bracketed `dot` may have spaces round it. `EGRESS` also reads an address
    the next customer turn continues (`_TURN_GAP`: a gap is a space, or a turn break and
    the turns of fillers alone after it).

    Linear by construction: no character can belong to a word and to what joins two
    words, so the pattern has one way to read any text and nothing to backtrack over; a
    gap's fillers are three at most. A word holds `-` and `_` (a written `jane_doe`), so a
    bare `-` or `_` or a spoken `underscore`, `dash` or `hyphen` joins words only with a
    space on each side (a word holds no space); and a Devanagari `डॉट` is a dot only on
    its own: its letters are word characters, which `\\b` does not see. A number's mask
    (`_NUMERIC_MASKS`) is part of a word, as the digits it replaced were: numbers are masked
    before addresses are read."""
    inside = rf"[{_LETTER}+\-]" if egress else r"[\w+\-]"
    word = rf"(?:[^\W_]|{_NUMERIC_MASKS})(?:{inside}|{_NUMERIC_MASKS}){{0,63}}"
    space = rf"(?:[ \t]|{_TURN_GAP})" if egress else r"[ \t]"
    comma = rf"(?:[ \t,]|{_TURN_GAP})" if egress else r"[ \t,]"
    spoken_dot = r"\bdot\b|\[dot\]|\(dot\)|\{dot\}"
    if egress:
        spoken_dot += rf"|(?<![{_LETTER}])(?:डॉट|डाट|डोट)(?![{_LETTER}])"
    dot = rf"(?:\.|{space}{{0,3}}(?:{spoken_dot}){space}{{0,3}})"
    at_words = r"\bat\b|\[at\]|\(at\)|\{at\}|@"
    if egress:
        at_the_rate = rf"(?:एट|ऐट){space}{{1,3}}(?:द|दी|दा){space}{{1,3}}रेट"
        at_words = rf"\bat the rate(?: of)?\b|\bat sign\b|{at_the_rate}|" + at_words + "|एट|ऐट"
    filler = rf"(?:{_FILLER}{comma}{{1,3}})?" if egress else ""
    at = rf"{space}{{0,3}}(?:{at_words}){comma}{{0,3}}{filler}"
    joins = dot
    if egress:
        joins = rf"(?:{dot}|{space}{{1,3}}(?:\bunderscore\b|\bdash\b|\bhyphen\b|_|-){space}{{1,3}})"
    labels = 6 if egress else 3
    # The last label: `STORED` a listed top-level domain; `EGRESS` any 2 to 24 letters
    # after a spoken `dot`, and a listed one after a written `.`, spaced or not.
    if egress:
        ending = (
            rf"(?:{space}{{0,3}}(?:{spoken_dot}){space}{{0,3}}(?:[{_LETTER}]{{2,24}}|{_NUMERIC_MASKS})"
            rf"|{space}{{0,3}}\.{space}{{0,3}}(?:{_COMMON_TLDS}))"
        )
    else:
        ending = rf"{dot}(?:{_COMMON_TLDS})"
    return re.compile(
        rf"{_NOT_IN_WORD_BEFORE}{word}(?:{joins}{word}){{0,{labels}}}{at}{word}"
        rf"(?:{dot}{word}){{0,{labels}}}{ending}{_NOT_IN_WORD_AFTER}",
        re.IGNORECASE,
    )


_SPOKEN_EMAIL = _spoken_email(egress=False)
_SPOKEN_EMAIL_EGRESS = _spoken_email(egress=True)

# ---- phones the matcher reads, and the submitted ones ---------------------------------
# What may sit between the digits of a number as people write it; for the egress profile
# also a customer turn's break (the stored profile reads no break, and a text it is given
# may hold the private-use character that stands for one).
_BETWEEN_DIGITS = rf"[\s\-().,_{_INVISIBLE}]{{0,4}}"
_BETWEEN_DIGITS_EGRESS = rf"[\s\-().,_{_INVISIBLE}{_TURN}]{{0,4}}"
_NOT_A_DIGIT_BEFORE = r"(?<![0-9])"
_NOT_A_DIGIT_AFTER = r"(?![0-9])"
MIN_DIGITS = 5  # shorter digit runs are extensions, PINs, amounts: never masked by value

# ---- codes, PAN -------------------------------------------------------------------------
_PAN = re.compile(r"(?<![A-Za-z0-9])[A-Z]{5}[0-9]{4}[A-Z](?![A-Za-z0-9])")
# EGRESS: also lower-case, or with a space before its digits.
_PAN_EGRESS = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{5}[ \t]?[0-9]{4}[A-Za-z](?![A-Za-z0-9])")
# The keyword is never a mask's own word (`[code]`), so masking twice changes nothing.
_KEYWORD = r"(?<!\[)\b(?:otp|code|pin)\b"
_CODE_BEFORE = re.compile(rf"(?i){_KEYWORD}(?:\W{{1,5}}\w{{1,20}}){{0,3}}?\W{{1,5}}(\d{{6}})(?!\d)")
_CODE_AFTER = re.compile(r"(?i)(?<!\d)(\d{6})(?:\W{1,5}\w{1,20}){0,3}?\W{1,5}(?:otp|code|pin)\b")
_CODE_EGRESS = re.compile(
    rf"(?i){_KEYWORD}(?:\W{{1,5}}\w{{1,20}}){{0,4}}?\W{{1,5}}(\d{{4,8}})(?!\d)"
)

# ---- numbers (EGRESS) -------------------------------------------------------------------
_SEPARATORS = rf"\s\-().,_/:+'{_INVISIBLE}{_TURN}"
# What may sit between two digits of one run: up to three separators (a turn break among
# them), or, when a customer fills a silence there, up to three fillers between separators.
_RUN_SEPARATOR = (
    rf"(?:[{_SEPARATORS}]{{0,3}}"
    rf"|[{_SEPARATORS}]{{1,3}}(?:{_FILLER}[{_SEPARATORS}]{{1,3}}){{1,3}})"
)
_DIGIT_RUN_TEXT = rf"\d(?:{_RUN_SEPARATOR}\d)*"
_DIGIT_RUN = re.compile(_DIGIT_RUN_TEXT, re.IGNORECASE)
MIN_RUN_DIGITS = 9  # a run this long is a phone, a card, an Aadhaar or an account number
MIN_CODE_TOKENS = 6  # single digits or number words read one by one: an OTP
_NUMBER_WORDS = (
    # English
    "zero|one|two|three|four|five|six|seven|eight|nine|oh|double|triple|dabal|tripal|"
    # romanized Hindi, as people spell it
    "shunya|sunya|sifar|ek|do|teen|char|chaar|paanch|panch|chhe|chhah|chah|cheh|saat|sat|"
    "saath|aath|aat|nau|nav|"
    # Devanagari
    "शून्य|एक|दो|तीन|चार|पाँच|पांच|छह|छः|सात|आठ|नौ"
)
_WORD = rf"{_NOT_IN_WORD_BEFORE}(?:{_NUMBER_WORDS}){_NOT_IN_WORD_AFTER}"
_TOKEN = rf"(?:{_WORD}|\d+)"
_TOKEN_GAP = rf"[\s,.\-_…{_INVISIBLE}{_TURN}]{{1,5}}"
_TOKEN_SEPARATOR = rf"{_TOKEN_GAP}(?:{_FILLER}{_TOKEN_GAP}){{0,3}}"
_NUMBER_RUN = re.compile(rf"{_TOKEN}(?:{_TOKEN_SEPARATOR}{_TOKEN})*", re.IGNORECASE)
_WORD_TOKEN = re.compile(_WORD, re.IGNORECASE)
_TOKEN_SPLIT = re.compile(rf"{_TOKEN_SEPARATOR}", re.IGNORECASE)
MIN_RUN_TOKENS = 7  # number words and digits, counted one by one
_FILLER_WORD = re.compile(_FILLER, re.IGNORECASE)
_BETWEEN_WORDS = re.compile(r"[\s,.…\-]+")


def mask_text(
    text: str,
    *,
    region: str,
    phones: Iterable[str] = (),
    emails: Iterable[str] = (),
    profile: Profile = STORED,
) -> str:
    """`text` with what the profile detects replaced by its mask (see the module
    docstring): the core (the addresses the patterns find, the numbers `phonenumbers`
    reads as valid in `region`, the submitted `emails` and `phones` as written and as
    their digits, PAN-like tokens, a 6-digit code by its keyword), and the profile's own
    rules."""
    if not text:
        return text
    egress = profile == EGRESS
    if egress:
        text = _read_turns(text)
    submitted = [value.strip() for value in emails if value.strip()]
    masked = _mask_unread_emails(text, submitted, egress=egress)
    masked = _mask_numbers(masked, region=region, phones=phones, egress=egress)
    masked = _mask_addresses(masked, submitted, egress=egress)
    if not egress:
        masked = _mask_near_addresses(masked, region=region)
    masked = _mask_codes(masked, egress=egress)
    return _restore_turns(masked) if egress else masked


def mask_for_egress(
    text: str, *, region: str, phones: Iterable[str] = (), emails: Iterable[str] = ()
) -> str:
    """`text` as it may leave for an LLM provider: the `EGRESS` profile."""
    return mask_text(text, region=region, phones=phones, emails=emails, profile=EGRESS)


def _mask_unread_emails(text: str, submitted: list[str], *, egress: bool) -> str:
    """The submitted emails the written-address pattern does not read whole (no top-level
    label: `rahul_9876543210@localcorp`), masked by value before any number is: the numbers
    pass would mask the digits in one, and the value would no longer be there to find. The
    pattern reads the others, numbers in them and what is glued to their ends included, and
    they are masked by value after it (`_mask_addresses`), as they always were."""
    written = _EMAIL_EGRESS if egress else _EMAIL
    masked = text
    for value in submitted:
        if not written.fullmatch(value):
            masked = _mask_value(masked, value)
    return masked


def _mask_numbers(text: str, *, region: str, phones: Iterable[str], egress: bool) -> str:
    """The numbers the profile reads that are written in groups, masked before any address
    is: a pass that read an address first could take the last group of one (`98765 43210 at
    work. In`) and leave the groups before it readable. These are the numbers the phone
    matcher reads, the submitted phones, and for `EGRESS` number words, runs of digits and
    PAN-like tokens (which may have a space in them). Their order is the order of the masks
    they leave: a number the phone matcher reads is a phone before a run of digits is a
    number."""
    masked = _mask_matches(text, region)
    for pattern in _phone_patterns(phones, region, egress=egress):
        masked = pattern.sub(_masked_phone, masked)
    if egress:
        masked = _NUMBER_RUN.sub(_spoken_number, masked)
        masked = _DIGIT_RUN.sub(_long_number, masked)
        masked = _PAN_EGRESS.sub(PAN_MASK, masked)
    return masked


def _mask_addresses(text: str, submitted: list[str], *, egress: bool) -> str:
    """The addresses the profile reads, written and spoken, and the submitted emails as
    written, masked. The numbers written in groups are masked already: an address that holds
    one holds its mask."""
    if egress:
        masked = _EMAIL_EGRESS.sub(_masked_email, text)
        masked = _SPOKEN_EMAIL_EGRESS.sub(_masked_email, masked)
    else:
        masked = _EMAIL.sub(EMAIL_MASK, text)
        masked = _SPOKEN_EMAIL.sub(EMAIL_MASK, masked)
    for value in submitted:
        masked = _mask_value(masked, value)
    return masked


def _mask_value(text: str, value: str) -> str:
    return re.sub(re.escape(value), EMAIL_MASK, text, flags=re.IGNORECASE)


# The phone matcher reads a chain of digit groups as one candidate and refuses a number that
# follows a letter, and numbers are masked before addresses are, so a number written next to
# an address (`98765 43210 9876543210@gmail.com`, `jane.doe@example.com9876543210`) was not
# read as one while the address was still text. Once the address is a mask, the matcher
# looks again at what is written next to one: digits and separators up to this many characters
# each side, and the character beyond them (it refuses a number a letter touches), no more.
_NEAR_ADDRESS = 80
_SEPARATOR_CHARS = frozenset("-().,_+" + _INVISIBLE)


def _in_number(char: str) -> bool:
    return char.isdigit() or char.isspace() or char in _SEPARATOR_CHARS


def _reach(text: str, edge: int, step: int) -> int:
    """How far from `edge` (`step` -1 before it, 1 after) the digits and separators go, at
    most `_NEAR_ADDRESS` of them, and one character beyond."""
    at = edge
    while 0 <= at + min(step, 0) < len(text) and abs(at - edge) < _NEAR_ADDRESS:
        if not _in_number(text[at + min(step, 0)]):
            break
        at += step
    beyond = at + step
    return beyond if 0 <= beyond <= len(text) else at


def _mask_near_addresses(text: str, *, region: str) -> str:
    """`STORED`: the numbers the matcher reads next to an address mask, in windows of what
    is written there (overlapping windows are one, so the matcher reads each character at
    most once). The `EGRESS` profile reads them in its runs of digits, which no letter next
    to them stops."""
    if EMAIL_MASK not in text:
        return text
    windows: list[list[int]] = []
    for found in re.finditer(re.escape(EMAIL_MASK), text):
        start, end = _reach(text, found.start(), -1), _reach(text, found.end(), 1)
        if windows and start <= windows[-1][1]:
            windows[-1][1] = max(windows[-1][1], end)
        else:
            windows.append([start, end])
    pieces: list[str] = []
    kept = 0
    for start, end in windows:
        window = text[start:end]
        pieces.append(text[kept:start])
        pieces.append(_mask_matches(window, region) if _digits(window) >= MIN_DIGITS else window)
        kept = end
    pieces.append(text[kept:])
    return "".join(pieces)


def _mask_codes(text: str, *, egress: bool) -> str:
    """A code by its keyword (`otp`, `code`, `pin`), after the addresses: a code is one run
    of digits, which an address pattern reads whole or leaves, never in part, and the few
    words a keyword may be apart from its code are counted with an address as one. A PAN-like
    token is masked after the codes (`EGRESS`: also before the addresses, for one with a
    space in it): a code glued to one is a mask by then, and the token no longer has a
    digit or a letter next to it."""
    masked = _CODE_BEFORE.sub(_code, text)
    masked = _CODE_AFTER.sub(_code, masked)
    if egress:
        masked = _CODE_EGRESS.sub(_code, masked)
    return (_PAN_EGRESS if egress else _PAN).sub(PAN_MASK, masked)


def _code(match: re.Match[str]) -> str:
    """The code in the match masked, the words around it kept."""
    start, end = match.span(1)
    whole_start = match.start()
    text = match.group(0)
    return text[: start - whole_start] + CODE_MASK + text[end - whole_start :]


def _digits(run: str) -> int:
    return sum(char.isdigit() for char in run)


def _read_turns(text: str) -> str:
    """`text` with each customer turn's break (`_TURN_BREAK`) read as `_TURN`. A private-use
    character already in it (normalized text has none) is a space."""
    if _TURN in text:
        text = text.replace(_TURN, " ")
    return text.replace(_TURN_BREAK, _TURN)


def _restore_turns(text: str) -> str:
    return text.replace(_TURN, _TURN_BREAK)


def _filler_only(part: str) -> bool:
    """Whether a customer turn says nothing but fillers ("um", "uh, hmm", "ok"), or nothing."""
    return all(_FILLER_WORD.fullmatch(word) for word in _BETWEEN_WORDS.split(part) if word)


def _mask_parts(run: str, mask: str) -> str:
    """A run replaced by `mask`: when it spans customer turns (`_TURN`), by one `mask` for
    what each turn says of it, so the turns stay as they were; a turn of fillers alone
    inside it is kept as it was said."""
    if _TURN not in run:
        return mask
    return _TURN.join(part if _filler_only(part) else mask for part in run.split(_TURN))


def _masked_email(match: re.Match[str]) -> str:
    return _mask_parts(match.group(0), EMAIL_MASK)


def _masked_phone(match: re.Match[str]) -> str:
    """A submitted phone found as written or by its digits, one mask for each customer turn it
    is dictated over (none but in the egress profile, whose breaks are `_TURN`)."""
    return _mask_parts(match.group(0), PHONE_MASK)


def _single(token: str) -> bool:
    """A token read as one digit: a lone digit or a number word (not `double`)."""
    lowered = token.lower()
    return (len(token) == 1 and token.isdigit()) or (
        bool(_WORD_TOKEN.fullmatch(token))
        and lowered not in {"double", "triple", "dabal", "tripal"}
    )


def _spoken_number(match: re.Match[str]) -> str:
    """A run of number tokens: an OTP read one by one (6 or more single tokens, a number
    word among them or not), or a number read out (7 or more tokens counted one digit
    each, a number word among them); a run of plain digits is the next rule's."""
    run = match.group(0)
    tokens = [token for token in _TOKEN_SPLIT.split(run) if token]
    if len(tokens) >= MIN_CODE_TOKENS and all(_single(token) for token in tokens):
        return _mask_parts(run, CODE_MASK)
    words = len(_WORD_TOKEN.findall(run))
    if not words:
        return run
    return _mask_parts(run, PHONE_MASK) if words + _digits(run) >= MIN_RUN_TOKENS else run


def _long_number(match: re.Match[str]) -> str:
    run = match.group(0)
    return _mask_parts(run, NUMBER_MASK) if _digits(run) >= MIN_RUN_DIGITS else run


def _mask_matches(text: str, region: str) -> str:
    """The numbers the matcher reads as valid, replaced from the end so offsets hold."""
    spans = [(m.start, m.end) for m in phonenumbers.PhoneNumberMatcher(text, region)]
    masked = text
    for start, end in reversed(spans):
        masked = masked[:start] + PHONE_MASK + masked[end:]
    return masked


def _phone_patterns(
    phones: Iterable[str], region: str, *, egress: bool = False
) -> list[re.Pattern[str]]:
    """For each submitted phone: the value as written, and its digits (all of them, and
    the national significant number alone, so a foreign number written nationally is
    found) with any separators between them (`EGRESS`: and a customer turn's break)."""
    between = _BETWEEN_DIGITS_EGRESS if egress else _BETWEEN_DIGITS
    patterns: list[re.Pattern[str]] = []
    for value in phones:
        written = value.strip()
        if not written:
            continue
        patterns.append(re.compile(re.escape(written)))
        for digits in _digit_forms(written, region):
            tolerant = between.join(re.escape(d) for d in digits)
            patterns.append(re.compile(_NOT_A_DIGIT_BEFORE + tolerant + _NOT_A_DIGIT_AFTER))
    return patterns


def _digit_forms(written: str, region: str) -> list[str]:
    forms = []
    digits = re.sub(r"\D", "", written)
    if len(digits) >= MIN_DIGITS:
        forms.append(digits)
    try:
        national = str(phonenumbers.parse(written, region).national_number)
    except phonenumbers.NumberParseException:
        return forms
    if len(national) >= MIN_DIGITS and national not in forms:
        forms.append(national)
    return forms
