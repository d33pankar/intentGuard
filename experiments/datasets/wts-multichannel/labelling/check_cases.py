"""Check written cases for `wts-multichannel` version 0 (slice 4.9) before they are labelled.

Usage (from apps/api):
    uv run python ../../experiments/datasets/wts-multichannel/labelling/check_cases.py \
        <drafts.jsonl> [<more drafts.jsonl> ...]

Prints one line per problem, then one summary line; exits 1 when there is a problem.

A draft line is one case: `{"key", "scenario", "case_label", "texts": [three texts]}`, each
text `{"order", "channel", "label", "text"}` (a `call` or an `email`) or `{"order",
"channel", "label", "form"}` (a `form`). The checks, all on the text as ingest would store
it (`stored_text`: a call as written, an email through `domain.email_reply.email_words`, a
form rendered by `domain.feedback.render`):

- fields and values; the scenario's case label; what the scenario's three texts must be;
  the written text labels giving the written case label under `wts-case-rule-1`;
- each channel's format and word range;
- the worker's guards (`scoring.pipeline.assess` and `opt_out_guard` on `prepare`d text):
  the opt-out rule fires in exactly one text of each `opt_out_one_channel` case (labelled
  DISENGAGED) and nowhere else, and no other text, an agent's turn or a form's question
  holds do-not-contact words; the bare-reply rule fires only on UNCERTAIN texts of
  `one_commits` and `thin_mixed`, and on one or two texts of every `thin_mixed` case;
- no near-duplicate among the drafts' texts; no near-duplicate or containment with a
  frozen benchmark text (`datasets/`, read only) or a `wts-calls` v0 text, and no copy of
  a line of the baseline's training or probe corpora (as
  `apps/api/tests/unit/test_wts_calls_dataset.py` checks);
- no phone number, email address, link, long digit run or Devanagari;
- for a file of nine cases or more: each writer's share, every channel in every position,
  the commitment, the refusal and the opt-out each on every channel, a rating at odds with
  its words, a committing text beside an opt-out, and "interested" in under a fifth of
  the texts.

Importable: `check(lines, references)` is pure given its references; `stored_text`,
`guards` and `case_rule` are what `make_blind.py` and `build_v0.py` share.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

from intentguard.domain.decisions import PolicyParams
from intentguard.domain.email_reply import email_words
from intentguard.domain.feedback import FormAnswer, FormRefusedError, FormSubmission, render
from intentguard.domain.masking import mask_text
from intentguard.domain.near_duplicates import (
    contained,
    copies_a_line,
    near_duplicates,
    overlaps,
    tokens,
)
from intentguard.domain.signals import opt_out_detected
from intentguard.domain.speakers import TURN_RE, Speaker
from intentguard.domain.text import collapse_whitespace, normalize_text
from intentguard.scoring.baseline import CLEAR_CORPUS, PROBE_CORPUS
from intentguard.scoring.pipeline import (
    GUARD_BARE_REPLY,
    GUARD_OPT_OUT,
    Prepared,
    assess,
    opt_out_guard,
    prepare,
)
from intentguard.scoring.protocol import ScoreResult, ScorerUnavailableError

REPO = Path(__file__).resolve().parents[4]
FROZEN = REPO / "datasets" / "synthetic" / "wts_benchmark.jsonl"
WTS_CALLS = REPO / "experiments" / "datasets" / "wts-calls" / "v0" / "items.jsonl"

INTERESTED, UNCERTAIN, DISENGAGED = "INTERESTED", "UNCERTAIN", "DISENGAGED"
LABELS = (INTERESTED, UNCERTAIN, DISENGAGED)
CHANNELS = ("call", "email", "form")
ORDERS = (1, 2, 3)
LABEL_RULE = "wts-label-rule-1"
CASE_LABEL_RULE = "wts-case-rule-1"
# Each scenario's case label, in the spec's order.
SCENARIOS: Mapping[str, str] = {
    "all_warm": INTERESTED,
    "one_commits": INTERESTED,
    "all_closed": DISENGAGED,
    "polite_then_refusal": DISENGAGED,
    "opt_out_one_channel": DISENGAGED,
    "all_vague": UNCERTAIN,
    "commit_and_refuse": UNCERTAIN,
    "thin_mixed": UNCERTAIN,
}
SHARES: Mapping[str, Mapping[str, int]] = {
    "a": {"all_warm": 13, "one_commits": 13, "all_closed": 8, "polite_then_refusal": 5},
    "b": {
        "polite_then_refusal": 4,
        "opt_out_one_channel": 9,
        "all_vague": 9,
        "commit_and_refuse": 9,
        "thin_mixed": 8,
    },
}
# Where the bare-reply rule may fire: the scenarios whose UNCERTAIN texts may be thin.
THIN_SCENARIOS = frozenset({"one_commits", "thin_mixed"})
THIN_MIXED_BARE = (1, 2)  # bare texts in a thin_mixed case: at least one, and one vague
CALL_WORDS = (35, 160)
EMAIL_WORDS = (15, 120)
FORM_WORDS = (1, 100)  # the customer's words of a form: its answers and its comment
QUESTION_WORDS = (2, 25)
FORM_SCALES = (5, 10)
FORM_ROWS = (1, 3)
FILE_CHECKS_FROM = 9  # cases a file needs before its spread is checked
INTERESTED_SHARE = (1, 5)  # texts saying "interested": under a fifth
REGION = "IN"

CASE_FIELDS = frozenset({"key", "scenario", "case_label", "texts"})
TEXT_FIELDS = frozenset({"order", "channel", "label", "text"})
FORM_TEXT_FIELDS = frozenset({"order", "channel", "label", "form"})
FORM_FIELDS = frozenset({"rating", "max_rating", "answers", "comment"})
ROW_FIELDS = frozenset({"question", "answer"})
KEY_RE = re.compile(r"[a-z]-\d{3}")
CALL_LINE_RE = re.compile(r"(Agent|Customer): \S")
EMAIL_HEADER_RE = re.compile(r"\s*(from|to|cc|bcc|sent|date|subject)\s*:", re.IGNORECASE)
LINK_RE = re.compile(
    r"https?://|www\.|\b[a-z0-9-]+\.(?:com|in|net|org|co|io|app|bank|info|biz)\b", re.IGNORECASE
)
DIGITS_RE = re.compile(r"\d{6,}|\d{4}[ -]\d{4}[ -]\d{4}")
DEVANAGARI_RE = re.compile("[\u0900-\u097f\ua8e0-\ua8ff\u1cd0-\u1cff]")
INTERESTED_RE = re.compile(r"\binterested\b")
LINE_BREAKS = frozenset("\x85\u2028\u2029")
# Do-not-contact wording beyond the system's rule (`domain.signals.OPT_OUT_PATTERNS`),
# English and romanized Hindi: no text but the one opt-out text may hold it.
SOFT_OPT_OUT = tuple(
    re.compile(pattern)
    for pattern in (
        r"\bdo ?not (call|ring|phone|contact|email|e-mail|mail|message|text|whatsapp|sms)\b",
        r"\bdon'?t (call|ring|phone|contact|email|e-mail|mail|message|text|whatsapp|sms)\b",
        r"\bnever (call|ring|phone|contact|email|mail|message|text)\b",
        r"\bstop (calling|ringing|phoning|contacting|emailing|mailing|messaging|texting|sending)\b",
        r"\bno (more|further) (calls|emails|mails|messages|texts|sms|contact)\b",
        r"\b(remove|delete|erase) (me|my)\b",
        r"\b(strike|cross|scratch|drop|take) (me|us|my \w+) (off|from)\b",
        r"\b(off|from) your (\w+ )?list\b",
        r"\bunsubscrib",
        r"\bopt(ing|ed)? out\b",
        r"\bdo.?not.?(call|disturb)\b",
        r"\bdnc\b",
        r"\blose my number\b",
        r"\bleave me alone\b",
        r"\b(call|calls|phone|message|messages|mail|mails)( \w+)? (mat|band|nahi|nahin)\b",
        r"\bmat (call|phone|karo|karna)\b",
    )
)


# ---- what a draft is ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FormDraft:
    rating: int
    max_rating: int
    answers: tuple[tuple[str, str], ...]  # (question, answer)
    comment: str


@dataclass(frozen=True, slots=True)
class Text:
    order: int
    channel: str
    label: str
    stored: str  # what ingest would store
    written: str | None = None  # a call's or an email's text as written
    form: FormDraft | None = None


@dataclass(frozen=True, slots=True)
class Case:
    key: str
    scenario: str
    case_label: str
    texts: tuple[Text, ...]  # in time order

    def text(self, order: int) -> Text:
        return next(text for text in self.texts if text.order == order)


@dataclass(frozen=True, slots=True)
class Guards:
    """What the worker's guards decide of one stored text."""

    opt_out: bool
    bare: bool


@dataclass(frozen=True, slots=True)
class Problem:
    where: str
    message: str

    def line(self) -> str:
        return f"{self.where}: {self.message}"


@dataclass(frozen=True, slots=True)
class References:
    """The texts a draft may not copy: (id, tokens) of the frozen benchmark and of
    `wts-calls` v0, and the tokens of the baseline's training and probe lines."""

    frozen: tuple[tuple[str, frozenset[str]], ...] = ()
    calls: tuple[tuple[str, frozenset[str]], ...] = ()
    corpora: tuple[frozenset[str], ...] = ()


@dataclass(frozen=True, slots=True)
class Report:
    cases: tuple[Case, ...]
    problems: tuple[Problem, ...]
    file_checked: bool  # whether the file-level spread checks ran
    lines: int = 0
    scenarios: Mapping[str, int] = field(default_factory=dict)


# ---- the rules the spec fixes ------------------------------------------------------------


def case_rule(labels: Sequence[str], opt_outs: Sequence[bool]) -> str:
    """`wts-case-rule-1`: the case label from its texts' labels and opt-outs."""
    if any(opt_outs):
        return DISENGAGED
    if INTERESTED in labels and DISENGAGED in labels:
        return UNCERTAIN
    if INTERESTED in labels:
        return INTERESTED
    if DISENGAGED in labels:
        return DISENGAGED
    return UNCERTAIN


def _ingested(text: str) -> str:
    """What `communications.services.ingestion.validate_text` keeps of a text."""
    return text.lstrip("\ufeff")


def submission(form: FormDraft) -> FormSubmission:
    """The form as ingest checks it; raises `FormRefusedError` out of bounds."""
    return FormSubmission(
        rating=form.rating,
        max_rating=form.max_rating,
        answers=tuple(FormAnswer(question=q, answer=a) for q, a in form.answers),
        comment=form.comment,
    )


def stored_text(channel: str, *, written: str | None = None, form: FormDraft | None = None) -> str:
    """The text ingest stores and the worker scores: a call as written, an email's own
    words (`email_words`), a form rendered as turns (`domain.feedback.render`)."""
    if channel == "form":
        if form is None:
            raise ValueError("a form text needs its form")
        return _ingested(render(submission(form)))
    if written is None:
        raise ValueError(f"a {channel} text needs its text")
    if channel == "email":
        return _ingested(email_words(_ingested(written)))
    return _ingested(written)


class _NoModel:
    """A scorer that may not score: the worker's lazy scorer when the model cannot be
    loaded. The guards decide without it; any other text raises."""

    name = "check-cases"
    version = "0"
    kind = "none"
    prompt_style: str | None = None
    remote = False  # never sends text anywhere (ADR-0036)

    def load(self) -> None:
        return None

    def score(self, text: str) -> ScoreResult:
        raise ScorerUnavailableError("the checker runs no model")


def guards(stored: str) -> Guards:
    """The worker's guards on a stored text: `assess` (opt-out, then bare reply, before
    any model) and `opt_out_guard` (what a communication whose scoring failed still
    decides), on the text as `prepare` scopes it."""
    prepared = prepare(stored)
    model = _NoModel()
    opt_out = opt_out_guard(prepared, model) is not None
    try:
        guard = assess(prepared, model, PolicyParams()).guard
    except ScorerUnavailableError:
        guard = None
    if opt_out != (guard == GUARD_OPT_OUT):
        raise RuntimeError("opt_out_guard and assess disagree on a text")
    return Guards(opt_out=opt_out, bare=guard == GUARD_BARE_REPLY)


def words(text: str) -> int:
    """Words as counted here: whitespace-separated, holding a letter or a digit, the turn
    labels left out."""
    return sum(1 for word in TURN_RE.sub(" ", text).split() if any(c.isalnum() for c in word))


# ---- reading drafts ----------------------------------------------------------------------


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _bad_characters(value: str) -> list[str]:
    found = []
    if any(
        (unicodedata.category(c).startswith("C") and c != "\n") or c in LINE_BREAKS for c in value
    ):
        found.append("a control character, tab or line separator other than a newline")
    if DEVANAGARI_RE.search(value):
        found.append("Devanagari (write romanized Hindi in Latin script only)")
    return found


def _read_form(value: object, where: str, problems: list[Problem]) -> FormDraft | None:
    if not isinstance(value, dict):
        problems.append(Problem(where, "form is not an object"))
        return None
    if set(value) != FORM_FIELDS:
        problems.append(Problem(where, f"form fields must be exactly {sorted(FORM_FIELDS)}"))
        return None
    rating, scale, rows, comment = (
        value["rating"],
        value["max_rating"],
        value["answers"],
        value["comment"],
    )
    ok = True
    if not _is_int(scale) or scale not in FORM_SCALES:
        problems.append(Problem(where, "max_rating must be 5 or 10"))
        ok = False
    elif not _is_int(rating) or not 0 <= rating <= scale:
        problems.append(Problem(where, f"rating must be a whole number from 0 to {scale}"))
        ok = False
    if not isinstance(comment, str):
        problems.append(Problem(where, "comment must be a string (it may be empty)"))
        ok = False
    if not isinstance(rows, list) or not FORM_ROWS[0] <= len(rows) <= FORM_ROWS[1]:
        problems.append(Problem(where, "answers must be a list of 1 to 3 rows"))
        return None
    answers: list[tuple[str, str]] = []
    for number, row in enumerate(rows, 1):
        if not isinstance(row, dict) or set(row) != ROW_FIELDS:
            problems.append(Problem(where, f"answers row {number} must be {{question, answer}}"))
            ok = False
            continue
        question, answer = row["question"], row["answer"]
        if not isinstance(question, str) or not question.strip():
            problems.append(Problem(where, f"answers row {number}: question is empty"))
            ok = False
        if not isinstance(answer, str) or not answer.strip():
            problems.append(Problem(where, f"answers row {number}: answer is empty"))
            ok = False
        if ok:
            answers.append((question, answer))
    if not ok:
        return None
    return FormDraft(rating=rating, max_rating=scale, answers=tuple(answers), comment=comment)


def _read_text(  # noqa: PLR0911 - one return per refusal
    value: object, where: str, problems: list[Problem]
) -> Text | None:
    if not isinstance(value, dict):
        problems.append(Problem(where, "a text is not an object"))
        return None
    channel = value.get("channel")
    if not isinstance(channel, str) or channel not in CHANNELS:
        problems.append(Problem(where, f"channel must be one of {', '.join(CHANNELS)}"))
        return None
    allowed = FORM_TEXT_FIELDS if channel == "form" else TEXT_FIELDS
    if set(value) != allowed:
        problems.append(Problem(where, f"a {channel} text's fields are exactly {sorted(allowed)}"))
        return None
    order, label = value["order"], value["label"]
    ok = True
    if not _is_int(order) or order not in ORDERS:
        problems.append(Problem(where, "order must be 1, 2 or 3"))
        ok = False
    if not isinstance(label, str) or label not in LABELS:
        problems.append(Problem(where, f"label must be one of {', '.join(LABELS)}"))
        ok = False
    written: str | None = None
    form: FormDraft | None = None
    strings: list[str] = []
    if channel == "form":
        form = _read_form(value["form"], where, problems)
        if form is None:
            return None
        strings = [part for pair in form.answers for part in pair] + [form.comment]
    else:
        written = value["text"]
        if not isinstance(written, str) or not written.strip():
            problems.append(Problem(where, "text is empty"))
            return None
        strings = [written]
    for bad in sorted({found for string in strings for found in _bad_characters(string)}):
        problems.append(Problem(where, f"holds {bad}"))
        ok = False
    if not ok:
        return None
    try:
        stored = stored_text(channel, written=written, form=form)
    except FormRefusedError as exc:
        problems.append(Problem(where, f"ingest refuses the form: {exc.field} {exc.message}"))
        return None
    return Text(
        order=order, channel=channel, label=label, stored=stored, written=written, form=form
    )


def _read_case(  # noqa: PLR0911 - one return per refusal
    value: object, where: str, problems: list[Problem]
) -> Case | None:
    if not isinstance(value, dict):
        problems.append(Problem(where, "not a JSON object"))
        return None
    if set(value) != CASE_FIELDS:
        problems.append(Problem(where, f"fields must be exactly {sorted(CASE_FIELDS)}"))
        return None
    key, scenario, case_label, texts = (
        value["key"],
        value["scenario"],
        value["case_label"],
        value["texts"],
    )
    if not isinstance(key, str) or not KEY_RE.fullmatch(key):
        problems.append(Problem(where, "key must be a writer's letter and three digits (a-001)"))
        return None
    ok = True
    if not isinstance(scenario, str) or scenario not in SCENARIOS:
        problems.append(Problem(key, f"unknown scenario {scenario!r}"))
        ok = False
    elif case_label != SCENARIOS[scenario]:
        problems.append(
            Problem(
                key, f"case_label of a {scenario} case is {SCENARIOS[scenario]}, not {case_label}"
            )
        )
        ok = False
    if not isinstance(texts, list) or len(texts) != len(ORDERS):
        problems.append(Problem(key, "texts must be a list of exactly three texts"))
        return None
    read = [_read_text(text, f"{key} text {n}", problems) for n, text in enumerate(texts, 1)]
    if not ok or any(text is None for text in read):
        return None
    parsed = tuple(text for text in read if text is not None)
    if [text.order for text in parsed] != list(ORDERS):
        problems.append(Problem(key, "texts must be listed in time order, order 1, 2 and 3"))
        return None
    if sorted(text.channel for text in parsed) != sorted(CHANNELS):
        problems.append(Problem(key, "a case holds exactly one call, one email and one form"))
        return None
    return Case(key=key, scenario=scenario, case_label=case_label, texts=parsed)


def read_cases(lines: Iterable[str]) -> tuple[list[Case], list[Problem], int]:
    """The well-formed cases, the problems of the others, and the lines read. Keys must be
    unique and rise in file order."""
    cases: list[Case] = []
    problems: list[Problem] = []
    keys: list[str] = []
    count = 0
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        count += 1
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            problems.append(Problem(f"line {number}", "not JSON"))
            continue
        key = value.get("key") if isinstance(value, dict) else None
        if isinstance(key, str):
            if key in keys:
                problems.append(Problem(key, "key repeated: only its first case is checked"))
                continue
            if keys and key < keys[-1]:
                problems.append(Problem(key, f"keys must rise in file order (after {keys[-1]})"))
            keys.append(key)
        case = _read_case(value, f"line {number}", problems)
        if case is not None:
            cases.append(case)
    return cases, problems, count


# ---- checks on one case ------------------------------------------------------------------


def _where(case: Case, text: Text) -> str:
    return f"{case.key} text {text.order} ({text.channel})"


def _range_problem(count: int, bounds: tuple[int, int], what: str) -> str | None:
    low, high = bounds
    if low <= count <= high:
        return None
    return f"{what} {count} words; the range is {low} to {high}"


def _call_format(text: Text) -> list[str]:
    written = text.written or ""
    lines = written.split("\n")
    found: list[str] = []
    if not all(CALL_LINE_RE.match(line) for line in lines):
        found.append(
            "every line must be one turn starting 'Agent: ' or 'Customer: ' (no blank lines)"
        )
        return found
    speakers = [line.split(":", 1)[0] for line in lines]
    if speakers[0] != "Agent":
        found.append("the agent speaks first")
    if "Customer" not in speakers:
        found.append("the customer never speaks")
    if any(a == b for a, b in pairwise(speakers)):
        found.append("turns alternate: one speaker never has two lines in a row")
    if len(TURN_RE.findall(normalize_text(written))) != len(lines):
        found.append("a turn holds another turn label (Agent:, Customer:, Client:, Rep: ...)")
    if problem := _range_problem(words(written), CALL_WORDS, "the call has"):
        found.append(problem)
    return found


def _email_format(text: Text) -> list[str]:
    written = text.written or ""
    found: list[str] = []
    if any(line.lstrip().startswith(">") for line in written.split("\n")):
        found.append("holds quoted text (a line starting '>'): only the customer's own reply")
    if any(EMAIL_HEADER_RE.match(line) for line in written.split("\n")):
        found.append("holds a mail header line (From:, To:, Subject:, Date: ...)")
    if TURN_RE.search(normalize_text(written)):
        found.append("holds a turn label (Agent:, Customer:, Client: ...): ingest disarms it")
    if text.stored.split() != normalize_text(written).split():
        found.append(
            "ingest would not store it as written (a quote, an 'On ... wrote:' line, a '--' "
            "signature or a forwarded message is cut): write only the customer's reply"
        )
    if problem := _range_problem(words(written), EMAIL_WORDS, "the email has"):
        found.append(problem)
    return found


def _form_format(text: Text) -> list[str]:
    form = text.form
    if form is None:
        return ["a form text needs its form"]
    found: list[str] = []
    values = [part for pair in form.answers for part in pair] + [form.comment]
    if any("\n" in value for value in values):
        found.append("a question, an answer or the comment spans lines: keep each on one line")
    if any(TURN_RE.search(normalize_text(value)) for value in values):
        found.append(
            "a value holds a turn label (Agent:, Customer:, Client: ...): ingest disarms it"
        )
    for number, (question, _) in enumerate(form.answers, 1):
        if problem := _range_problem(words(question), QUESTION_WORDS, f"question {number} has"):
            found.append(problem)
    customer = sum(words(answer) for _, answer in form.answers) + words(form.comment)
    if problem := _range_problem(customer, FORM_WORDS, "the answers and the comment have"):
        found.append(problem)
    return found


FORMATS = {"call": _call_format, "email": _email_format, "form": _form_format}


def _content(text: Text, prepared: Prepared) -> list[str]:
    stored = text.stored
    found: list[str] = []
    if not prepared.has_content:
        found.append("ingest refuses it: no content outside a header block")
    elif prepared.body.strip() != normalize_text(stored).strip():
        found.append("it opens with a line ingest reads as a header (Name:, Date:, Phone: ...)")
    if mask_text(stored, region=REGION) != stored or "@" in stored:
        found.append("holds a phone number or an email address")
    if LINK_RE.search(stored):
        found.append("holds a link or a web address")
    if DIGITS_RE.search(stored):
        found.append("holds a long run of digits (an account, card or phone number?)")
    return found


def _agent_words(prepared: Prepared) -> str:
    return " ".join(turn.text for turn in prepared.turns if turn.speaker == Speaker.AGENT)


def _soft_opt_out(text: str) -> str | None:
    lowered = collapse_whitespace(normalize_text(text)).lower()
    for pattern in SOFT_OPT_OUT:
        if match := pattern.search(lowered):
            return match.group(0)
    return None


def _opt_out_problems(case: Case, texts: Sequence[tuple[Text, Prepared, Guards]]) -> list[Problem]:
    problems: list[Problem] = []
    firing = [text for text, _, guard in texts if guard.opt_out]
    for text, prepared, guard in texts:
        where = _where(case, text)
        agent = _agent_words(prepared)
        if agent and (opt_out_detected(agent) or _soft_opt_out(agent)):
            problems.append(
                Problem(where, "the agent's turns or a form's questions hold do-not-contact words")
            )
        if guard.opt_out:
            if case.scenario != "opt_out_one_channel":
                problems.append(
                    Problem(
                        where,
                        "the opt-out rule fires: only an opt_out_one_channel case may opt out",
                    )
                )
            if text.label != DISENGAGED:
                problems.append(Problem(where, "the opt-out text must be labelled DISENGAGED"))
        elif phrase := _soft_opt_out(prepared.scoped):
            problems.append(
                Problem(
                    where,
                    f"holds do-not-contact words ({phrase!r}) the system's opt-out rule does not "
                    "fire on: only the one opt-out text of an opt_out_one_channel case may ask not "
                    "to be contacted, and it must fire the rule",
                )
            )
    if case.scenario == "opt_out_one_channel" and len(firing) != 1:
        problems.append(
            Problem(
                case.key,
                f"the opt-out rule fires in {len(firing)} texts: exactly one must hold the opt-out",
            )
        )
    return problems


def _bare_problems(case: Case, texts: Sequence[tuple[Text, Prepared, Guards]]) -> list[Problem]:
    problems: list[Problem] = []
    bare = [text for text, _, guard in texts if guard.bare]
    for text in bare:
        where = _where(case, text)
        if case.scenario not in THIN_SCENARIOS:
            problems.append(
                Problem(
                    where,
                    "the bare-reply rule fires (fewer than three substantive words from the "
                    "customer): only thin texts of one_commits and thin_mixed may be bare",
                )
            )
        if text.label != UNCERTAIN:
            problems.append(Problem(where, "a bare reply is UNCERTAIN"))
    low, high = THIN_MIXED_BARE
    if case.scenario == "thin_mixed" and not low <= len(bare) <= high:
        problems.append(
            Problem(
                case.key,
                f"the bare-reply rule fires in {len(bare)} texts: a thin_mixed case needs "
                f"{low} or {high} bare texts (a call or a form), the others vague",
            )
        )
    return problems


def _composition(case: Case, opt_outs: Sequence[bool]) -> str | None:
    """What the scenario's three texts must be, or None when they are."""
    labels = Counter(text.label for text in case.texts)
    n_int, n_unc, n_dis = labels[INTERESTED], labels[UNCERTAIN], labels[DISENGAGED]
    rules = {
        "all_warm": (n_int >= 2 and n_dis == 0, "two or three INTERESTED texts, none DISENGAGED"),
        "one_commits": (n_int == 1 and n_unc == 2, "one INTERESTED text and two UNCERTAIN"),
        "all_closed": (n_dis >= 2 and n_int == 0, "two or three DISENGAGED texts, none INTERESTED"),
        "polite_then_refusal": (
            n_unc >= 1 and n_dis >= 1 and n_int == 0,
            "an UNCERTAIN text and a DISENGAGED one, none INTERESTED",
        ),
        "opt_out_one_channel": (True, ""),
        "all_vague": (n_unc == 3, "three UNCERTAIN texts"),
        "commit_and_refuse": (
            n_int >= 1 and n_dis >= 1,
            "an INTERESTED text and a DISENGAGED one",
        ),
        "thin_mixed": (n_unc == 3, "three UNCERTAIN texts"),
    }
    ok, needs = rules[case.scenario]
    if case.scenario != "opt_out_one_channel" and any(opt_outs):
        return None  # reported by the opt-out check
    if ok:
        return None
    written = ", ".join(text.label for text in case.texts)
    return f"a {case.scenario} case needs {needs}; its texts are labelled {written}"


def check_case(case: Case) -> tuple[list[Problem], list[Guards]]:
    """Every check on one case, and each text's guards in time order."""
    problems: list[Problem] = []
    texts = []
    for text in case.texts:
        prepared = prepare(text.stored)
        guard = guards(text.stored)
        texts.append((text, prepared, guard))
        where = _where(case, text)
        problems.extend(Problem(where, found) for found in FORMATS[text.channel](text))
        problems.extend(Problem(where, found) for found in _content(text, prepared))
    problems.extend(_opt_out_problems(case, texts))
    problems.extend(_bare_problems(case, texts))
    opt_outs = [guard.opt_out for _, _, guard in texts]
    if composition := _composition(case, opt_outs):
        problems.append(Problem(case.key, composition))
    ruled = case_rule([text.label for text in case.texts], opt_outs)
    if ruled != case.case_label:
        problems.append(
            Problem(
                case.key,
                f"{CASE_LABEL_RULE} gives {ruled} from the written text labels and the opt-out "
                f"rule, not the written case label {case.case_label}",
            )
        )
    return problems, [guard for _, _, guard in texts]


# ---- checks across texts -----------------------------------------------------------------


def _text_id(case: Case, text: Text) -> str:
    return f"{case.key} text {text.order} ({text.channel})"


def check_overlaps(cases: Sequence[Case], references: References) -> list[Problem]:
    """No near-duplicates among the drafts' texts; none of a reference text either way,
    nor containment either way; no copy of a baseline line."""
    sets = {_text_id(case, text): tokens(text.stored) for case in cases for text in case.texts}
    problems = [
        Problem(f"{a} and {b}", "near-duplicates: each holds 80% or more of the other's words")
        for a, b in overlaps(sets).near
    ]
    for where, words_ in sets.items():
        for name, others in (
            ("the frozen benchmark", references.frozen),
            ("wts-calls v0", references.calls),
        ):
            hits = [
                other_id
                for other_id, other in others
                if near_duplicates(words_, other)
                or contained(words_, other)
                or contained(other, words_)
            ]
            if hits:
                problems.append(
                    Problem(where, f"overlaps {name} (item {', '.join(hits[:3])}): rewrite it")
                )
        if copies_a_line(words_, references.corpora):
            problems.append(
                Problem(where, "copies a line of the baseline's training or probe corpus")
            )
    return problems


def _spread_problems(
    cases: Sequence[Case], guarded: Mapping[str, Sequence[Guards]]
) -> list[Problem]:
    problems: list[Problem] = []
    floor = max(1, len(cases) // FILE_CHECKS_FROM)
    positions = Counter((text.channel, text.order) for case in cases for text in case.texts)
    for channel in CHANNELS:
        for order in ORDERS:
            if positions[(channel, order)] < floor:
                problems.append(
                    Problem(
                        "file",
                        f"the {channel} is text {order} in {positions[(channel, order)]} cases: "
                        f"spread the time order (at least {floor})",
                    )
                )
    roles: dict[str, set[str]] = {"commitment": set(), "refusal": set(), "opt-out": set()}
    for case in cases:
        for text, guard in zip(case.texts, guarded[case.key], strict=True):
            if guard.opt_out:
                roles["opt-out"].add(text.channel)
            elif text.label == INTERESTED:
                roles["commitment"].add(text.channel)
            elif text.label == DISENGAGED:
                roles["refusal"].add(text.channel)
    for role, channels in roles.items():
        if channels and (missing := [c for c in CHANNELS if c not in channels]):
            problems.append(
                Problem(
                    "file", f"no {role} on the {' or '.join(missing)}: each role on every channel"
                )
            )
    return problems


def _rating_at_odds(text: Text) -> bool:
    form = text.form
    if form is None:
        return False
    high = 2 * form.rating > form.max_rating
    return (text.label == INTERESTED and not high) or (text.label == DISENGAGED and high)


def check_file(cases: Sequence[Case], guarded: Mapping[str, Sequence[Guards]]) -> list[Problem]:
    """The shares, always; the spread, for a file of `FILE_CHECKS_FROM` cases or more."""
    problems: list[Problem] = []
    by_writer: dict[str, Counter[str]] = {}
    for case in cases:
        by_writer.setdefault(case.key[0], Counter())[case.scenario] += 1
    for writer, counts in sorted(by_writer.items()):
        share = SHARES.get(writer)
        if share is None:
            continue
        for scenario in SCENARIOS:
            if counts[scenario] != share.get(scenario, 0):
                problems.append(
                    Problem(
                        "file",
                        f"writer {writer} has {counts[scenario]} {scenario} cases; the share is "
                        f"{share.get(scenario, 0)}",
                    )
                )
    if len(cases) < FILE_CHECKS_FROM:
        return problems
    problems.extend(_spread_problems(cases, guarded))
    forms = [text for case in cases for text in case.texts if text.channel == "form"]
    if not any(_rating_at_odds(text) for text in forms):
        problems.append(
            Problem("file", "no form's rating is at odds with its words: the rating must be noise")
        )
    opt_out_cases = [case for case in cases if case.scenario == "opt_out_one_channel"]
    if len(opt_out_cases) >= 3 and not any(
        text.label == INTERESTED for case in opt_out_cases for text in case.texts
    ):
        problems.append(
            Problem("file", "no opt_out_one_channel case has a committing text beside the opt-out")
        )
    texts = [text for case in cases for text in case.texts]
    saying = sum(1 for text in texts if INTERESTED_RE.search(prepare(text.stored).scoped.lower()))
    numerator, denominator = INTERESTED_SHARE
    if denominator * saying >= numerator * len(texts):
        problems.append(
            Problem(
                "file",
                f"{saying} of {len(texts)} texts say 'interested' or 'not interested': "
                "keep it under a fifth",
            )
        )
    return problems


# ---- the whole check ---------------------------------------------------------------------


def check(lines: Iterable[str], references: References) -> Report:
    cases, problems, count = read_cases(lines)
    guarded: dict[str, Sequence[Guards]] = {}
    for case in cases:
        found, case_guards = check_case(case)
        problems.extend(found)
        guarded[case.key] = case_guards
    problems.extend(check_overlaps(cases, references))
    problems.extend(check_file(cases, guarded))
    return Report(
        cases=tuple(cases),
        problems=tuple(problems),
        file_checked=len(cases) >= FILE_CHECKS_FROM,
        lines=count,
        scenarios=dict(Counter(case.scenario for case in cases)),
    )


def _jsonl(path: Path) -> list[dict[str, object]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def load_references(frozen: Path = FROZEN, calls: Path = WTS_CALLS) -> References:
    """The frozen benchmark, `wts-calls` v0 and the baseline's corpora, read only."""
    return References(
        frozen=tuple((str(row["id"]), tokens(str(row["text"]))) for row in _jsonl(frozen)),
        calls=tuple((str(row["key"]), tokens(str(row["text"]))) for row in _jsonl(calls)),
        corpora=tuple(tokens(text) for text, _ in CLEAR_CORPUS)
        + tuple(tokens(text) for text in PROBE_CORPUS),
    )


def read_lines(paths: Sequence[Path]) -> list[str]:
    return [line for path in paths for line in path.read_text(encoding="utf-8").splitlines()]


def summary(report: Report) -> str:
    texts = sum(len(case.texts) for case in report.cases)
    scenarios = ", ".join(
        f"{scenario} {report.scenarios[scenario]}"
        for scenario in SCENARIOS
        if scenario in report.scenarios
    )
    spread = "" if report.file_checked else f"; spread not checked (under {FILE_CHECKS_FROM} cases)"
    verdict = "OK" if not report.problems else "FAILED"
    return (
        f"{verdict}: {report.lines} lines, {len(report.cases)} well-formed cases ({texts} texts)"
        f"{': ' + scenarios if scenarios else ''}{spread}; {len(report.problems)} problem(s)"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("drafts", nargs="+", type=Path)
    args = parser.parse_args(argv)
    if missing := [str(path) for path in args.drafts if not path.is_file()]:
        print(f"check_cases: no such file: {', '.join(missing)}")
        return 2
    report = check(read_lines(args.drafts), load_references())
    for problem in report.problems:
        print(problem.line())
    print(summary(report))
    return 1 if report.problems else 0


if __name__ == "__main__":
    sys.exit(main())
