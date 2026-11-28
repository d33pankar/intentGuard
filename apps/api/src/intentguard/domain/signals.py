"""Deterministic signals shared by every scorer: guards, cues and evidence.

The explicit opt-out rule lives here so all models apply it identically. The
scoring pipeline runs the guards in this order, before any model:

1. opt-out: an explicit do-not-contact request decides DISENGAGED;
2. bare reply: a lone yes/no answers some question, not the offer, so the
   pipeline abstains with `insufficient_signal`.

Opt-out comes first so that "Unsubscribe me." is a stop, not a thin reply.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import islice, zip_longest

from pydantic import BaseModel, ConfigDict, Field

from intentguard.domain.speakers import TURN_RE, speaker_of
from intentguard.domain.text import collapse_whitespace, normalize_text

OPT_OUT_PATTERNS: tuple[str, ...] = (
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


class _GapRule:
    """A `before.*after` opt-out pattern, searched in linear time.

    `re.search` of `remove me from .*list` is quadratic: each "remove me from " scans to
    the end of the text for a "list" and backs off, so a text of 200,000 characters of it
    cost 1 to 2 s on the request path (ingest asks the guards, ADR-0036). Reading the
    pattern as two searches, the earliest `before` and then any `after` past it, decides
    exactly the same texts (the earliest `before` leaves the most text for `after`) and
    costs one pass. The pattern stays as it was, so the guards' definition, its hash and
    every run key (ADR-0028) are unchanged.

    `.` stops at a newline, so the two searches are made line by line (`search`): the
    answer is the regular expression's for any text, not only for one whose whitespace is
    collapsed, as the guards read it (`opt_out_detected`), where a line is the whole text."""

    __slots__ = ("_after", "_before", "pattern")

    def __init__(self, pattern: str) -> None:
        before, gap, after = pattern.partition(".*")
        # `before` literal: only then is its earliest match the one that leaves `after` the
        # most text (a regular expression's leftmost match need not end first).
        if not gap or ".*" in after or ".+" in pattern or re.search(r"[\\.^$*+?{}\[\]|()]", before):
            msg = f"not a `before.*after` pattern with literal text before the gap: {pattern!r}"
            raise ValueError(msg)
        self.pattern = pattern
        self._before = re.compile(before)
        self._after = re.compile(after)

    def search(self, text: str) -> re.Match[str] | None:
        """A match (of the `after` half) when `re.search(pattern, text)` finds one, else
        `None`: truthy exactly when the regular expression is, whatever `text` holds."""
        start = 0
        while start <= len(text):
            end = text.find("\n", start)
            end = len(text) if end < 0 else end
            opened = self._before.search(text, start, end)
            if opened is not None:
                found = self._after.search(text, opened.end(), end)
                if found is not None:
                    return found
            start = end + 1
        return None


def _opt_out_rule(pattern: str) -> re.Pattern[str] | _GapRule:
    return _GapRule(pattern) if ".*" in pattern else re.compile(pattern)


_OPT_OUT_RES = tuple(_opt_out_rule(p) for p in OPT_OUT_PATTERNS)

INTEREST_CUES: tuple[str, ...] = (
    "interested",
    "sounds good",
    "sign me up",
    "schedule",
    "follow-up",
    "follow up",
    "call me back",
    "send me",
    "send that",
    "email me",
    "more details",
    "tell me more",
    "give me",
    "go ahead",
    "look it over",
    "worth a look",
    "yes",
    "great",
    "perfect",
    "love it",
    "deal",
)
DISENGAGE_CUES: tuple[str, ...] = (
    "not interested",
    "no thanks",
    "don't call",
    "do not call",
    "stop calling",
    "remove me",
    "unsubscribe",
    "not now",
    "no promises",
    "think about it",
    "busy",
    "already have",
    "switched",
    "cancel",
    "no need",
    "waste",
)
# Lone generic affirmations answer *some* question ("is this a good time?" ->
# "yes"); they are reported as weak mentions, never as intent evidence.
WEAK_CUES = frozenset({"yes", "great", "perfect", "deal"})

_BARE_AFFIRM = frozenset(
    {"yes", "yeah", "yep", "yup", "yea", "sure", "ok", "okay", "alright", "fine"}
)
_BARE_NEGATE = frozenset({"no", "nope", "nah", "na"})
_BARE_FILLER = frozenset(
    {
        "uh",
        "um",
        "hmm",
        "mm",
        "oh",
        "ah",
        "well",
        "please",
        "thanks",
        "thank",
        "you",
        "hi",
        "hello",
        "hey",
        "bye",
        "goodbye",
    }
)
BARE_TOKENS = _BARE_AFFIRM | _BARE_NEGATE | _BARE_FILLER
MIN_SUBSTANTIVE_WORDS = 3
BARE_WORD_RE = re.compile(r"[a-z]+")

# Evidence quotes are whole sentences. A sentence ends at a run of . ! ? or …
# (with any closing quote or bracket) that ends its turn, or that is followed by
# whitespace and then a capital letter, after any opening quote or bracket.
# Anything else goes on: no space after the stop ("5.99", "x.com"), a digit or a
# lower-case word after it ("Rs. 999", "6 p.m. and", "interested... but not
# now"), or a lone period after a title or an initial ("Mr. Sharma", "R. K.
# Sharma", "e.g. Amex"). When unsure the sentence goes on: a longer quote only
# adds context, while a wrong cut can drop the negation before a cue.
_TERMINATOR_RE = re.compile(r"[.!?…]+[\"')\]]*(?=\s|$)")
_OPENERS = "\"'(["
_TITLES = frozenset({"dr", "jr", "mr", "mrs", "ms", "prof", "rs", "smt", "sr", "st", "vs"})
QUOTE_LIMIT = 200  # a longer sentence is quoted as a word window around the cue
# Schema 2 (ADR-0024) keeps the structure on the append-only assessment row and the
# text (quotes, excerpt) beside the communication, where retention removes it.
EVIDENCE_SCHEMA_VERSION = 2
# Schema 3 (ADR-0036): schema 2 plus an LLM scorer's part, written only for an LLM's
# assessment. Its structure (`llm`: the provider and its model id, the prompt version,
# the model's own label and probabilities, whether it is grounded, the quote counts and
# whether the text was cut) stays on the row; its rationale and quotes are text, beside
# the communication with the rest, where the purge removes them.
LLM_EVIDENCE_SCHEMA_VERSION = 3
REDACTED_QUOTE = "(quote removed by retention)"

OPT_OUT_VERDICT = "Explicit opt-out request detected."
BARE_REPLY_VERDICT = (
    "Bare yes/no only - not enough signal to judge intent. "
    "A one-word answer replies to some question, not the offer."
)


def _lowered(text: str) -> str:
    return collapse_whitespace(normalize_text(text)).lower()


def opt_out_detected(text: str) -> bool:
    lowered = _lowered(text)
    return any(rx.search(lowered) for rx in _OPT_OUT_RES)


def bare_response_detected(text: str) -> bool:
    """True when, after removing speaker labels, affirmations, negations and
    fillers, fewer than three words remain ("Yes.", "Nope", "Yes, go ahead")."""
    speech = TURN_RE.sub(" ", normalize_text(text))
    words = BARE_WORD_RE.findall(speech.lower())  # "i'm" -> i, m
    substance = [w for w in words if w not in BARE_TOKENS]
    return len(substance) < MIN_SUBSTANTIVE_WORDS


def guard_definition() -> dict[str, object]:
    """What decides the two guards: the opt-out patterns, and the words, the word
    pattern and the count that make a reply bare. A run's config key records its
    hash (ADR-0028), so a changed guard is a new configuration."""
    return {
        "opt_out_patterns": [rx.pattern for rx in _OPT_OUT_RES],
        "turn_pattern": TURN_RE.pattern,
        "bare_word_pattern": BARE_WORD_RE.pattern,
        "bare_tokens": sorted(BARE_TOKENS),
        "min_substantive_words": MIN_SUBSTANTIVE_WORDS,
    }


def _cue_re(cue: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![a-z]){re.escape(cue)}(?![a-z])")


def _spans(cues: Iterable[str], lowered: str) -> list[tuple[str, int, int]]:
    return [(cue, m.start(), m.end()) for cue in cues for m in _cue_re(cue).finditer(lowered)]


def cue_words(text: str) -> tuple[str, ...]:
    """Cues present as whole words, interest cues first. An interest cue that
    only occurs inside a disengage cue ("not interested") is not reported."""
    lowered = _lowered(text)
    disengage = _spans(DISENGAGE_CUES, lowered)
    hits: list[str] = []
    for cue in INTEREST_CUES:
        for m in _cue_re(cue).finditer(lowered):
            if not any(s <= m.start() and m.end() <= e for _, s, e in disengage):
                hits.append(cue)
                break
    hits.extend(cue for cue in DISENGAGE_CUES if any(c == cue for c, _, _ in disengage))
    return tuple(hits)


class CueHit(BaseModel):
    """One cue quoted in context: what matched, who said it, where."""

    model_config = ConfigDict(frozen=True)

    cue: str
    speaker: str = ""  # "Customer", "Agent" or "" when unknown
    quote: str
    strong: bool = True


class LlmEvidence(BaseModel):
    """What an LLM scorer answered (schema 3, ADR-0036). `label` and the probabilities
    are the model's own, kept for comparison: the score comes from the probabilities and
    the policy band makes the label. `quotes` are the ones that occur word for word in
    the text sent (`dropped_quotes` did not); with none the rationale is not grounded."""

    model_config = ConfigDict(frozen=True)

    provider: str
    provider_model: str
    prompt_version: str
    label: str
    p_interested: float
    p_uncertain: float
    p_disengaged: float
    grounded: bool
    quote_count: int
    dropped_quotes: int
    truncated: bool  # the text sent was cut at the prompt's limit
    renormalised: bool = False  # its probabilities summed within 0.02 of 1, and were scaled
    rationale: str = ""  # text: removed by retention
    quotes: list[str] = Field(default_factory=list)  # text: removed by retention


class Evidence(BaseModel):
    """Structured grounding for one assessment, as the API shows it: the structure
    (`schema_version` first) joined with its text. Stored in two parts since schema 2
    (`split_evidence`); `redacted` says the text is gone. An LLM's assessment carries
    `llm` too (schema 3)."""

    model_config = ConfigDict(frozen=True)

    schema_version: int = EVIDENCE_SCHEMA_VERSION
    verdict: str = ""
    guard: str | None = None  # "opt_out" | "bare_reply" | None
    prompt: list[str] = Field(default_factory=list)
    cues: list[CueHit] = Field(default_factory=list)
    excerpt: str = ""
    redacted: bool = False  # the quotes and the excerpt were removed by retention
    llm: LlmEvidence | None = None
    # No cue list was built: the cues are English words and the call is Hindi or code-mixed
    # (guard set v2, ADR-0037). The card shows the model's verdict and the excerpt alone.
    cues_skipped: bool = Field(
        default=False,
        description=(
            "No cue list was built: the call is Hindi or code-mixed and the cues are English "
            "words. The card shows the model's verdict and the excerpt, and says so."
        ),
    )

    @property
    def weak_cues(self) -> list[str]:
        return [h.cue for h in self.cues if not h.strong]

    def text(self) -> str:
        """Plain-text rendering for logs-free admin views and exports."""
        lines = [self.verdict] if self.verdict else []
        if self.prompt:
            lines.append("Prompt: " + " / ".join(repr(h) for h in self.prompt))
        for hit in self.cues:
            if hit.strong:
                who = f"{hit.speaker}: " if hit.speaker else ""
                quote = REDACTED_QUOTE if self.redacted else repr(hit.quote)
                lines.append(f"{hit.cue!r} - {who}{quote}")
        if self.weak_cues:
            lines.append(f"Weak mentions (not intent evidence): {', '.join(self.weak_cues)}")
        if self.excerpt and not self.redacted and not any(h.strong for h in self.cues):
            lines.append(f"Excerpt: {self.excerpt!r}")
        if self.cues_skipped:
            lines.append("No cue list: cues are English words and this call is not English.")
        if self.llm is not None:
            grounded = "grounded" if self.llm.grounded else "not grounded"
            lines.append(f"{self.llm.provider_model} ({self.llm.prompt_version}): {grounded}")
            if self.llm.rationale and not self.redacted:
                lines.append(f"Rationale: {self.llm.rationale!r}")
        return "\n".join(lines)


_LLM_TEXT = frozenset({"rationale", "quotes"})


def split_evidence(evidence: Evidence) -> tuple[dict[str, object], dict[str, object]]:
    """The two stored parts of `evidence`: its structure (schema 2: verdict, guard,
    prompt, and each cue's word, speaker and strength) for the append-only assessment
    row, and its text (the excerpt and the quotes in cue order) for the communication.
    An LLM's evidence is schema 3: its `llm` part's structure joins the row, and its
    rationale and quotes the text."""
    structure: dict[str, object] = {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "verdict": evidence.verdict,
        "guard": evidence.guard,
        "prompt": list(evidence.prompt),
        "cues": [{"cue": h.cue, "speaker": h.speaker, "strong": h.strong} for h in evidence.cues],
    }
    text: dict[str, object] = {
        "excerpt": evidence.excerpt,
        "quotes": [h.quote for h in evidence.cues],
    }
    if evidence.cues_skipped:
        structure["cues_skipped"] = (
            True  # absent otherwise: a row never written with it reads as before
        )
    if evidence.llm is not None:
        structure["schema_version"] = LLM_EVIDENCE_SCHEMA_VERSION
        structure["llm"] = evidence.llm.model_dump(exclude=set(_LLM_TEXT))
        text["llm"] = {"rationale": evidence.llm.rationale, "quotes": list(evidence.llm.quotes)}
    return structure, text


def _llm_part(structure: Mapping[str, object], text: Mapping[str, object] | None) -> LlmEvidence:
    """Schema 3's LLM part: the row's structure with the text's rationale and quotes,
    both empty once retention removed the text."""
    raw = structure.get("llm")
    fields = dict(raw) if isinstance(raw, Mapping) else {}
    said = text.get("llm") if text else None
    words = said if isinstance(said, Mapping) else {}
    rationale = words.get("rationale", "")
    return LlmEvidence.model_validate(
        {
            **{key: value for key, value in fields.items() if key not in _LLM_TEXT},
            "rationale": rationale if isinstance(rationale, str) else "",
            "quotes": _strings(words.get("quotes")),
        }
    )


def join_evidence(structure: Mapping[str, object], text: Mapping[str, object] | None) -> Evidence:
    """The evidence as the API shows it. A schema-1 row (written before 2.8) carries
    its quotes itself and reads as it was; a schema-2 row takes its quotes and excerpt
    from `text`, and without any (purged) is `redacted`, every quote and the excerpt
    empty."""
    version = structure.get("schema_version", 1)
    if isinstance(version, int) and version < EVIDENCE_SCHEMA_VERSION:
        return Evidence.model_validate(dict(structure))
    quotes = _strings(text.get("quotes")) if text else []
    raw_cues = structure.get("cues")
    cues = [
        CueHit(
            cue=str(cue.get("cue", "")),
            speaker=str(cue.get("speaker", "")),
            quote=quotes[i] if i < len(quotes) else "",
            strong=bool(cue.get("strong", True)),
        )
        for i, cue in enumerate(raw_cues if isinstance(raw_cues, list) else [])
        if isinstance(cue, Mapping)
    ]
    guard = structure.get("guard")
    return Evidence(
        schema_version=version if isinstance(version, int) else EVIDENCE_SCHEMA_VERSION,
        verdict=str(structure.get("verdict", "")),
        guard=str(guard) if guard is not None else None,
        prompt=_strings(structure.get("prompt")),
        cues=cues,
        excerpt=str(text.get("excerpt", "")) if text else "",
        redacted=text is None,
        llm=_llm_part(structure, text) if structure.get("llm") is not None else None,
        cues_skipped=structure.get("cues_skipped") is True,
    )


def _strings(value: object) -> list[str]:
    return [str(item) for item in value] if isinstance(value, list) else []


def _word_window(text: str, idx: int, cue_len: int, radius: int = 80) -> str:
    """`radius` characters of context around a cue, snapped to word boundaries."""
    start = max(0, idx - radius)
    end = min(len(text), idx + cue_len + radius)
    prefix = "" if start == 0 else "…"
    suffix = "" if end == len(text) else "…"
    if start > 0:
        space = text.find(" ", start, idx)
        if space != -1:
            start = space + 1
    if end < len(text):
        space = text.rfind(" ", idx + cue_len, end)
        if space != -1 and space > start:
            end = space
    return f"{prefix}{text[start:end]}{suffix}"


@dataclass(frozen=True, slots=True)
class _Turn:
    """One speaker's stretch of the flattened text, its label excluded."""

    speaker: str  # "Customer", "Agent", or "" for text that no label opens
    start: int
    end: int


def _turns(flat: str) -> list[_Turn]:
    """Turns as spans of `flat`. Text before the first label, or a text without
    labels, is one unattributed turn; consecutive turns are never merged, so
    every span is a plain slice of the text."""
    labels = list(TURN_RE.finditer(flat))
    if not labels:
        return [_Turn("", 0, len(flat))]
    opening = labels[0].start()
    turns = [_Turn("", 0, opening)] if opening else []
    ends = [m.start() for m in labels[1:]] + [len(flat)]
    turns.extend(
        _Turn(speaker_of(m.group(1)).value.capitalize(), m.end(), end)
        for m, end in zip(labels, ends, strict=True)
    )
    return turns


def _lower_keeping_offsets(text: str) -> str:
    """`text.lower()` with every offset preserved: "İ", which lower-cases to two
    characters, is left as it is so a match position still points into `text`."""
    lowered = text.lower()
    if len(lowered) == len(text):
        return lowered
    return "".join(low if len(low := ch.lower()) == 1 else ch for ch in text)


def _locate(
    cue: str, lowered: str, turns: Sequence[_Turn], negations: Sequence[tuple[int, int]]
) -> tuple[_Turn, int] | None:
    """The turn and offset of the cue's first occurrence. As in `cue_words`, an
    interest cue inside a disengage cue ("not interested") does not count."""
    rx = _cue_re(cue)
    negatable = cue not in DISENGAGE_CUES
    for turn in turns:
        for m in rx.finditer(lowered, turn.start, turn.end):
            if not (negatable and any(s <= m.start() and m.end() <= e for s, e in negations)):
                return turn, m.start()
    return None


def _is_title_or_initial(word: str) -> bool:
    """A title ("Mr", "Dr", "Rs") or a single letter: an initial ("R"), or the
    end of "e.g", "p.m" or "U.S"."""
    bare = word.lstrip(_OPENERS)
    last = bare.rsplit(".", 1)[-1]
    return bare.lower() in _TITLES or (len(last) == 1 and last.isalpha())


def _ends_sentence(flat: str, run: re.Match[str], start: int, end: int) -> bool:
    """Whether a terminator run inside the turn flat[start:end] ends its
    sentence, by the rule above `_TERMINATOR_RE`."""
    nxt = run.end()
    while nxt < end and (flat[nxt].isspace() or flat[nxt] in _OPENERS):
        nxt += 1
    if nxt == end:
        return True  # the turn ends here
    if not flat[nxt].isupper():
        return False  # "Rs. 999", "6 p.m. and", "interested... but not now"
    if run.group() != ".":
        return True
    word = flat[max(flat.rfind(" ", start, run.start()) + 1, start) : run.start()]
    return not _is_title_or_initial(word)  # "Mr. Sharma", "R. K. Sharma"


def _quote(flat: str, turn: _Turn, idx: int, cue_len: int) -> str:
    """The sentence of `turn` holding the cue at `idx`, or a word window of it
    when the sentence runs past QUOTE_LIMIT."""
    start, end = turn.start, turn.end
    for run in _TERMINATOR_RE.finditer(flat, turn.start, turn.end):
        if not _ends_sentence(flat, run, turn.start, turn.end):
            continue
        if run.end() > idx:
            end = run.end()
            break
        start = run.end()
    raw = flat[start:end]
    sentence = raw.strip()
    if len(sentence) <= QUOTE_LIMIT:
        return sentence
    lead = len(raw) - len(raw.lstrip())
    return _word_window(sentence, idx - start - lead, cue_len)


def head_tail(flat: str, limit: int = 200) -> str:
    """Opening and closing at word boundaries; closings usually carry the decision."""
    if len(flat) <= limit:
        return flat
    half = limit // 2
    head, tail_start = flat[:half], len(flat) - half
    space = head.rfind(" ")
    head = head[:space] if space > 0 else head
    space = flat.find(" ", tail_start)
    tail = flat[space + 1 :] if space != -1 else flat[tail_start:]
    return f"{head} … {tail}"


def build_evidence(
    verdict: str,
    text: str,
    cues: Sequence[str],
    *,
    prompt: Sequence[str] = (),
    guard: str | None = None,
    limit: int = 200,
    max_quotes: int = 3,
    llm: LlmEvidence | None = None,
    cues_skipped: bool = False,
) -> Evidence:
    """Each cue quoted as the sentence that holds it, without speaker labels and
    attributed to the label that opens its turn ("" when no label does); the
    opening+closing excerpt always rides along for the no-strong-cue case.

    Strong cues show as one card per distinct speaker and quote, at most
    `max_quotes` of them (see `_kept_quotes`); every cue whose card is kept, and
    every weak cue, is listed without using one."""
    flat = collapse_whitespace(normalize_text(text))
    lowered = _lower_keeping_offsets(flat)
    turns = _turns(flat)
    negations = [(s, e) for _, s, e in _spans(DISENGAGE_CUES, lowered)]
    hits: list[CueHit] = []
    for cue in cues:
        found = _locate(cue, lowered, turns, negations)
        if found is None:
            continue
        turn, idx = found
        hits.append(
            CueHit(
                cue=cue,
                speaker=turn.speaker,
                quote=_quote(flat, turn, idx, len(cue)),
                strong=cue not in WEAK_CUES,
            )
        )
    kept = _kept_quotes(hits, max_quotes)
    return Evidence(
        verdict=verdict,
        guard=guard,
        prompt=list(prompt),
        cues=[h for h in hits if not h.strong or (h.speaker, h.quote) in kept],
        excerpt=head_tail(flat, limit),
        llm=llm,
        cues_skipped=cues_skipped,
    )


def _kept_quotes(hits: Sequence[CueHit], budget: int) -> set[tuple[str, str]]:
    """The first `budget` distinct (speaker, quote) cards of strong cues, taken
    from interest and disengage cues in turn, so a customer who says three keen
    things and then "I already have this card" is shown saying both."""
    strong = [h for h in hits if h.strong]
    interest = dict.fromkeys((h.speaker, h.quote) for h in strong if h.cue not in DISENGAGE_CUES)
    disengage = dict.fromkeys((h.speaker, h.quote) for h in strong if h.cue in DISENGAGE_CUES)
    alternating = (
        card for pair in zip_longest(interest, disengage) for card in pair if card is not None
    )
    return set(islice(dict.fromkeys(alternating), budget))
