"""Check written calls for `wts-hinglish` version 0 (slice 4.12) before they are labelled.

Usage (from apps/api):
    uv run python ../../experiments/datasets/wts-hinglish/labelling/check_drafts.py \
        <drafts.jsonl> [<more drafts.jsonl> ...] [--partial]

Prints one line per problem, then one summary line; exits 1 when there is a problem.

A draft line is one call: `{"key", "scenario", "label", "style", "manner", "text"}`.
`style` is the script of the customer's turns (`hinglish_roman` or `hinglish_devanagari`),
`manner` the unusual manner of a `varied_style` call (`terse`, `verbose` or `indirect`) and
empty for every other scenario. The checks:

- the fields, the key (`a-001` upward in file order, one writer per file), the scenario's
  allowed labels, the turn format (`Agent: ` first, alternating, the customer last), the
  word range, no phone number, email address, link or long digit run (Latin or Devanagari
  digits);
- the script: a `hinglish_devanagari` call's customer turns hold Devanagari letters (at
  least half of their letters), a `hinglish_roman` call's hold none, and an agent's turn
  holds none in either style;
- the bare-reply rule for `thin_reply`, counting words as runs of Unicode letters and
  combining marks (a Devanagari vowel sign is a mark, so `\\w` would cut the word): the
  customer's turns hold fewer than three words outside the bare list; every other call holds
  at least `MIN_SUBSTANTIVE_OUTSIDE`;
- outside `opt_out`, no call trips the version 1 English opt-out rule (a frozen copy of
  `domain.signals.OPT_OUT_PATTERNS` as of slice 4.11, so a later change of the guards does
  not move this check), and no `opt_out` call's agent turn does. No other wording is
  applied: whether an `opt_out` call is a do-not-contact request, and whether another
  call holds one in Hindi, is for the labellers to decide;
- near-duplicates among the drafts (all files given, so across writers); no near-duplicate
  or containment with a frozen benchmark, `wts-calls` or `wts-multichannel` text, and no
  copy of a line of the baseline's training or probe corpora (as
  `apps/api/tests/unit/test_wts_hinglish_dataset.py` checks);
- for a complete file (without `--partial`): the writer's four scenarios with 13 calls each,
  the labels of each scenario as the brief gives them, exactly 3 of 13 per scenario in
  `hinglish_devanagari`, the three manners in `varied_style` (each in every label), the
  share of short, medium and long calls, "interested" in under a fifth of the calls, and no
  opening shared by more than four calls.

Importable: `check(files, references, partial=...)` is pure given its references;
`customer_words`, `substantive_count` and `v1_opt_out` are what `make_blind.py`,
`build_v0.py` and the test share.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from intentguard.domain.near_duplicates import (
    contained,
    copies_a_line,
    near_duplicates,
    overlaps,
    tokens,
)
from intentguard.domain.speakers import TURN_RE, Speaker, split_turns
from intentguard.domain.text import collapse_whitespace, normalize_text
from intentguard.scoring.baseline import CLEAR_CORPUS, PROBE_CORPUS

REPO = Path(__file__).resolve().parents[4]
FROZEN = REPO / "datasets" / "synthetic" / "wts_benchmark.jsonl"
WTS_CALLS = REPO / "experiments" / "datasets" / "wts-calls" / "v0" / "items.jsonl"
WTS_MULTICHANNEL = REPO / "experiments" / "datasets" / "wts-multichannel" / "v0" / "items.jsonl"

INTERESTED, UNCERTAIN, DISENGAGED = "INTERESTED", "UNCERTAIN", "DISENGAGED"
ROMAN, DEVANAGARI = "hinglish_roman", "hinglish_devanagari"
STYLES = (ROMAN, DEVANAGARI)
MANNERS = ("terse", "verbose", "indirect")
ALLOWED_LABELS: Mapping[str, frozenset[str]] = {
    "clear_interest": frozenset({INTERESTED}),
    "explicit_rejection": frozenset({DISENGAGED}),
    "polite_deflection": frozenset({UNCERTAIN}),
    "not_now": frozenset({UNCERTAIN, INTERESTED}),
    "contradictory": frozenset({UNCERTAIN, INTERESTED, DISENGAGED}),
    "varied_style": frozenset({UNCERTAIN, INTERESTED, DISENGAGED}),
    "opt_out": frozenset({DISENGAGED}),
    "thin_reply": frozenset({UNCERTAIN}),
}
WRITER_SCENARIOS: Mapping[str, tuple[str, ...]] = {
    "a": ("clear_interest", "explicit_rejection", "polite_deflection", "not_now"),
    "b": ("contradictory", "varied_style", "opt_out", "thin_reply"),
}
PER_SCENARIO = 13
DEVANAGARI_PER_SCENARIO = 3
# The labels of the 13 calls of a scenario, as the writer brief gives them.
LABEL_SHARES: Mapping[str, Mapping[str, int]] = {
    "clear_interest": {INTERESTED: 13},
    "explicit_rejection": {DISENGAGED: 13},
    "polite_deflection": {UNCERTAIN: 13},
    "not_now": {UNCERTAIN: 9, INTERESTED: 4},
    "contradictory": {UNCERTAIN: 9, INTERESTED: 2, DISENGAGED: 2},
    "varied_style": {INTERESTED: 4, UNCERTAIN: 5, DISENGAGED: 4},
    "opt_out": {DISENGAGED: 13},
    "thin_reply": {UNCERTAIN: 13},
}
MANNER_SHARE = (4, 5)  # each manner's calls of the 13 of `varied_style`
WORDS = (30, 240)
SHORT_MAX, MEDIUM_MAX = 60, 130
LENGTH_SHARES: Mapping[str, tuple[int, int]] = {  # of a complete file's calls, in percent
    "short": (20, 40),
    "medium": (40, 60),
    "long": (10, 30),
}
MIN_SUBSTANTIVE = 3  # a thin_reply call holds fewer words outside the bare list than this
MIN_SUBSTANTIVE_OUTSIDE = 5  # any other call holds at least this many
MIN_DEVANAGARI_SHARE = (1, 2)  # of a Devanagari call's customer letters
INTERESTED_SHARE = (1, 5)  # calls saying "interested": under a fifth
OPENING_WORDS = 4
OPENING_REPEATS = 4

FIELDS = frozenset({"key", "scenario", "label", "style", "manner", "text"})
KEY_RE = re.compile(r"([ab])-(\d{3})")
LINE_RE = re.compile(r"(Agent|Customer): \S")
DEVANAGARI_RE = re.compile("[ऀ-ॿ꣠-ꣿ]")
DEVANAGARI_DIGITS_RE = re.compile("[०-९]{6,}")
LINK_RE = re.compile(
    r"https?://|www\.|\b[a-z0-9-]+\.(?:com|in|net|org|co|io|app|bank|info|biz)\b", re.IGNORECASE
)
EMAIL_RE = re.compile(r"\S@\S")
DIGITS_RE = re.compile(r"\d{6,}|\d{4}[ -]\d{4}[ -]\d{4}")
INTERESTED_RE = re.compile(r"\binterest(?:ed)?\b|इंटरेस्ट")
LINE_BREAKS = frozenset("\x85  ")

# The version 1 English opt-out rule, frozen as it was when the Hinglish track began.
V1_OPT_OUT_PATTERNS: tuple[str, ...] = (
    r"do not (call|contact|email|text|message) me",
    r"don't (call|contact|email|text|message) me",
    r"do not call again",
    r"stop (calling|contacting|emailing|texting|messaging) me",
    r"remove me from .*list",
    r"take me off .*list",
    r"take my number off",
    r"unsubscribe me",
    r"put me on (the |your )?do.?not.?call",
    r"\bdnc\b",
)
_V1_OPT_OUT = tuple(re.compile(pattern) for pattern in V1_OPT_OUT_PATTERNS)

# Words that answer some question and nothing else, in three forms: English (the worker's
# bare list as of version 1), romanized Hindi and Devanagari. Compared after NFKC.
_BARE_ENGLISH = (
    "yes yeah yep yup yea sure ok okay alright fine no nope nah na uh um hmm mm oh ah well "
    "please thanks thank you hi hello hey bye goodbye"
)
_BARE_ROMAN = (
    "haan han haa haanji ji jee nahi nahin nai theek thik hai hain accha acha achha hmm hmmm hm oke"
)
_BARE_DEVANAGARI = "हाँ हां हा जी नहीं नही ना ठीक है हैं अच्छा हम्म हूँ हुँ ओके ओह"


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


BARE_WORDS = frozenset(
    _fold(word) for word in f"{_BARE_ENGLISH} {_BARE_ROMAN} {_BARE_DEVANAGARI}".split()
)


@dataclass(frozen=True, slots=True)
class Problem:
    where: str
    message: str

    def line(self) -> str:
        return f"{self.where}: {self.message}"


@dataclass(frozen=True, slots=True)
class References:
    frozen: tuple[tuple[str, frozenset[str]], ...]
    others: tuple[tuple[str, frozenset[str]], ...]  # wts-calls and wts-multichannel
    corpora: tuple[frozenset[str], ...]


def _jsonl(path: Path) -> list[dict[str, object]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def load_references(
    frozen: Path = FROZEN,
    calls: Path = WTS_CALLS,
    multichannel: Path = WTS_MULTICHANNEL,
) -> References:
    """The frozen benchmark, `wts-calls` v0, `wts-multichannel` v0 and the baseline's corpora,
    read only."""
    return References(
        frozen=tuple((str(row["id"]), tokens(str(row["text"]))) for row in _jsonl(frozen)),
        others=tuple(
            (str(row["key"]), tokens(str(row["text"])))
            for path in (calls, multichannel)
            for row in _jsonl(path)
        ),
        corpora=tuple(tokens(text) for text, _ in CLEAR_CORPUS)
        + tuple(tokens(text) for text in PROBE_CORPUS),
    )


# --- what a call says ---------------------------------------------------------------------


def turns_of(text: str, speaker: Speaker) -> list[str]:
    return [t.text for t in split_turns(normalize_text(text)) if t.speaker == speaker]


def customer_words(text: str) -> list[str]:
    """The customer's words: runs of Unicode letters and combining marks (a Devanagari vowel
    sign or nukta is a mark, not a letter), folded. An apostrophe ends a word, as the worker's
    rule reads "i'm" as two."""
    words: list[str] = []
    for turn in turns_of(text, Speaker.CUSTOMER):
        current: list[str] = []
        for char in _fold(turn):
            if unicodedata.category(char)[0] in {"L", "M"}:
                current.append(char)
            elif current:
                words.append("".join(current))
                current = []
        if current:
            words.append("".join(current))
    return words


def substantive_count(text: str) -> int:
    """The customer's words that are not on the bare list."""
    return sum(1 for word in customer_words(text) if word not in BARE_WORDS)


def v1_opt_out(text: str) -> bool:
    """Whether the version 1 English rule fires on `text` (read as the worker reads it:
    normalized, whitespace collapsed, lower-cased)."""
    lowered = collapse_whitespace(normalize_text(text)).lower()
    return any(rx.search(lowered) for rx in _V1_OPT_OUT)


def _letters(text: str) -> list[str]:
    return [c for c in text if unicodedata.category(c)[0] == "L"]


def _word_count(text: str) -> int:
    return len(TURN_RE.sub(" ", text).split())


def length_class(words: int) -> str:
    if words <= SHORT_MAX:
        return "short"
    return "medium" if words <= MEDIUM_MAX else "long"


# --- the checks ---------------------------------------------------------------------------


def _check_format(where: str, text: str) -> list[Problem]:
    problems: list[Problem] = []
    if any(ch in text for ch in LINE_BREAKS) or "\r" in text:
        return [Problem(where, "text holds a line break other than \\n")]
    lines = text.split("\n")
    speakers: list[str] = []
    for number, line in enumerate(lines, 1):
        match = LINE_RE.match(line)
        if match is None:
            problems.append(
                Problem(where, f"line {number} does not start `Agent: ` or `Customer: ` and a word")
            )
            continue
        speakers.append(match.group(1))
        if TURN_RE.search(line[match.end() - 1 :]):
            problems.append(Problem(where, f"line {number} holds a second turn label"))
    if problems:
        return problems
    if speakers[0] != "Agent":
        problems.append(Problem(where, "the agent does not speak first"))
    if any(a == b for a, b in zip(speakers, speakers[1:], strict=False)):
        problems.append(Problem(where, "turns do not alternate (one line per turn)"))
    if speakers[-1] != "Customer":
        problems.append(Problem(where, "the call does not end on a customer turn"))
    words = _word_count(text)
    if not WORDS[0] <= words <= WORDS[1]:
        problems.append(Problem(where, f"{words} words, outside {WORDS[0]}-{WORDS[1]}"))
    if (
        LINK_RE.search(text)
        or EMAIL_RE.search(text)
        or DIGITS_RE.search(text)
        or DEVANAGARI_DIGITS_RE.search(text)
    ):
        problems.append(Problem(where, "holds a link, an email address or a long number"))
    return problems


def _check_script(where: str, row: Mapping[str, object]) -> list[Problem]:
    text = str(row["text"])
    problems: list[Problem] = []
    if any(DEVANAGARI_RE.search(t) for t in turns_of(text, Speaker.AGENT)):
        problems.append(Problem(where, "an agent turn holds Devanagari"))
    customer = " ".join(turns_of(text, Speaker.CUSTOMER))
    letters = _letters(customer)
    devanagari = [c for c in letters if DEVANAGARI_RE.match(c)]
    style = row.get("style")
    if style == ROMAN and DEVANAGARI_RE.search(customer):
        problems.append(Problem(where, f"{ROMAN} but a customer turn holds Devanagari"))
    if style == DEVANAGARI:
        numerator, denominator = MIN_DEVANAGARI_SHARE
        if not devanagari:
            problems.append(
                Problem(where, f"{DEVANAGARI} but the customer's turns hold no Devanagari")
            )
        elif denominator * len(devanagari) < numerator * len(letters):
            problems.append(
                Problem(
                    where, f"{DEVANAGARI} but under half of the customer's letters are Devanagari"
                )
            )
    return problems


def _check_guards(where: str, row: Mapping[str, object]) -> list[Problem]:
    text = str(row["text"])
    scenario = row.get("scenario")
    problems: list[Problem] = []
    if scenario == "opt_out":
        if any(v1_opt_out(t) for t in turns_of(text, Speaker.AGENT)):
            problems.append(Problem(where, "an agent turn holds do-not-contact words"))
    elif v1_opt_out(text):
        problems.append(Problem(where, "trips the English opt-out rule outside opt_out"))
    count = substantive_count(text)
    if scenario == "thin_reply":
        if count >= MIN_SUBSTANTIVE:
            problems.append(
                Problem(
                    where,
                    f"thin_reply holds {count} words outside the bare list (fewer than {MIN_SUBSTANTIVE})",
                )
            )
    elif count < MIN_SUBSTANTIVE_OUTSIDE:
        problems.append(
            Problem(
                where,
                f"only {count} words outside the bare list (at least {MIN_SUBSTANTIVE_OUTSIDE})",
            )
        )
    return problems


def _check_row(where: str, row: object) -> list[Problem]:
    if not isinstance(row, dict):
        return [Problem(where, "not a JSON object")]
    if set(row) != FIELDS:
        return [Problem(where, f"fields must be exactly {sorted(FIELDS)}; got {sorted(row)}")]
    if not all(isinstance(row[name], str) for name in FIELDS):
        return [Problem(where, "every field is a string")]
    problems: list[Problem] = []
    scenario, label, style, manner = row["scenario"], row["label"], row["style"], row["manner"]
    if scenario not in ALLOWED_LABELS:
        return [Problem(where, f"unknown scenario {scenario!r}")]
    if label not in ALLOWED_LABELS[scenario]:
        problems.append(Problem(where, f"label {label!r} is not one of {scenario}'s"))
    if style not in STYLES:
        problems.append(Problem(where, f"style must be one of {', '.join(STYLES)}"))
    if scenario == "varied_style":
        if manner not in MANNERS:
            problems.append(Problem(where, f"manner must be one of {', '.join(MANNERS)}"))
    elif manner != "":
        problems.append(Problem(where, "manner is empty outside varied_style"))
    format_problems = _check_format(where, row["text"])
    problems += format_problems
    if not format_problems:
        problems += _check_script(where, row)
        problems += _check_guards(where, row)
    return problems


def _check_file_keys(path: str, rows: Sequence[Mapping[str, object]]) -> list[Problem]:
    problems: list[Problem] = []
    letters: set[str] = set()
    for number, row in enumerate(rows, 1):
        match = KEY_RE.fullmatch(str(row.get("key", "")))
        if match is None:
            problems.append(Problem(f"{path} line {number}", "key must be `a-001` or `b-001` form"))
            continue
        letters.add(match.group(1))
        if int(match.group(2)) != number:
            problems.append(
                Problem(
                    str(row["key"]),
                    f"key out of order: line {number} is not {match.group(1)}-{number:03d}",
                )
            )
    if len(letters) > 1:
        problems.append(Problem(path, "keys of both writers in one file"))
    return problems


def _check_share(path: str, rows: Sequence[Mapping[str, object]]) -> list[Problem]:
    """What a complete file holds: its writer's four scenarios, 13 each, and their spread."""
    problems: list[Problem] = []
    first = KEY_RE.fullmatch(str(rows[0].get("key", ""))) if rows else None
    writer = first.group(1) if first else ""
    scenarios = WRITER_SCENARIOS.get(writer)
    if scenarios is None:
        return [Problem(path, "no writer to check the share of")]
    counts = Counter(str(row["scenario"]) for row in rows)
    if counts != dict.fromkeys(scenarios, PER_SCENARIO):
        problems.append(
            Problem(
                path,
                f"writer {writer} owes {PER_SCENARIO} calls of each of {', '.join(scenarios)}; has {dict(counts)}",
            )
        )
        return problems
    for scenario in scenarios:
        own = [row for row in rows if row["scenario"] == scenario]
        labels = Counter(str(row["label"]) for row in own)
        if labels != LABEL_SHARES[scenario]:
            problems.append(
                Problem(
                    path,
                    f"{scenario} labels are {dict(labels)}; the brief gives {dict(LABEL_SHARES[scenario])}",
                )
            )
        scripts = Counter(str(row["style"]) for row in own)
        if scripts.get(DEVANAGARI, 0) != DEVANAGARI_PER_SCENARIO:
            problems.append(
                Problem(
                    path,
                    f"{scenario} has {scripts.get(DEVANAGARI, 0)} {DEVANAGARI} calls; exactly {DEVANAGARI_PER_SCENARIO} of {PER_SCENARIO}",
                )
            )
        if scenario == "varied_style":
            manners = Counter(str(row["manner"]) for row in own)
            low, high = MANNER_SHARE
            if any(not low <= manners.get(m, 0) <= high for m in MANNERS):
                problems.append(
                    Problem(path, f"varied_style manners are {dict(manners)}; each {low} or {high}")
                )
            for label in LABEL_SHARES[scenario]:
                if {str(r["manner"]) for r in own if r["label"] == label} != set(MANNERS):
                    problems.append(
                        Problem(path, f"varied_style {label} calls do not use all three manners")
                    )
    total = len(rows)
    lengths = Counter(length_class(_word_count(str(row["text"]))) for row in rows)
    for name, (low, high) in LENGTH_SHARES.items():
        if not low * total <= 100 * lengths.get(name, 0) <= high * total:
            problems.append(
                Problem(
                    path,
                    f"{lengths.get(name, 0)} of {total} calls are {name}; {low}-{high}% wanted",
                )
            )
    numerator, denominator = INTERESTED_SHARE
    said = sum(
        1
        for row in rows
        if INTERESTED_RE.search(" ".join(turns_of(str(row["text"]), Speaker.CUSTOMER)).lower())
    )
    if said * denominator >= numerator * total:
        problems.append(Problem(path, f'{said} of {total} calls say "interested"; under a fifth'))
    openings = Counter(_opening(str(row["text"])) for row in rows)
    for opening, n in sorted(openings.items()):
        if n > OPENING_REPEATS:
            problems.append(
                Problem(path, f"{n} calls open with the same {OPENING_WORDS} words ({opening!r})")
            )
    return problems


def _opening(text: str) -> str:
    agent = turns_of(text, Speaker.AGENT)
    return " ".join(_fold(agent[0]).split()[:OPENING_WORDS]) if agent else ""


def _check_overlaps(rows: Sequence[Mapping[str, object]], refs: References) -> list[Problem]:
    problems: list[Problem] = []
    words = {str(row["key"]): tokens(str(row["text"])) for row in rows}
    for a, b in overlaps(words).near:
        problems.append(Problem(a, f"near-duplicate of {b}"))
    for key, mine in words.items():
        for name, other in (*refs.frozen, *refs.others):
            if near_duplicates(mine, other) or contained(mine, other) or contained(other, mine):
                problems.append(Problem(key, f"overlaps the existing text {name}"))
                break
        if copies_a_line(mine, refs.corpora):
            problems.append(
                Problem(key, "copies a line of the baseline's training or probe corpus")
            )
    return problems


def check(
    files: Mapping[str, str], refs: References, *, partial: bool = False
) -> tuple[list[Problem], int]:
    """Problems with the drafts (file path -> its text) and the number of calls checked."""
    problems: list[Problem] = []
    all_rows: list[Mapping[str, object]] = []
    for path, body in files.items():
        rows: list[Mapping[str, object]] = []
        for number, line in enumerate(body.splitlines(), 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                problems.append(Problem(f"{path} line {number}", "not valid JSON"))
                continue
            where = (
                str(value.get("key", f"{path} line {number}"))
                if isinstance(value, dict)
                else f"{path} line {number}"
            )
            row_problems = _check_row(where, value)
            problems += row_problems
            if isinstance(value, dict) and set(value) == FIELDS:
                rows.append(value)
        problems += _check_file_keys(path, rows)
        if not partial and rows:
            problems += _check_share(path, rows)
        all_rows += rows
    keys = Counter(str(row["key"]) for row in all_rows)
    problems += [
        Problem(key, "key used more than once") for key, n in sorted(keys.items()) if n > 1
    ]
    problems += _check_overlaps(all_rows, refs)
    return problems, len(all_rows)


def summary(problems: Sequence[Problem], checked: int, *, partial: bool) -> str:
    verdict = "OK" if not problems else "FAILED"
    spread = "; share not checked (--partial)" if partial else ""
    return f"check_drafts: {verdict}: {checked} calls, {len(problems)} problems{spread}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the written calls.")
    parser.add_argument("drafts", nargs="+", type=Path)
    parser.add_argument(
        "--partial", action="store_true", help="skip the checks of a complete file's share"
    )
    args = parser.parse_args(argv)
    if missing := [str(path) for path in args.drafts if not path.is_file()]:
        print(f"check_drafts: no such file: {', '.join(missing)}")
        return 2
    files = {str(path): path.read_text(encoding="utf-8") for path in args.drafts}
    problems, checked = check(files, load_references(), partial=args.partial)
    for problem in problems:
        print(problem.line())
    print(summary(problems, checked, partial=args.partial))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
