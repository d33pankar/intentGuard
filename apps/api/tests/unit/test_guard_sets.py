"""Versioned guard sets (ADR-0037): `v1` is the English rules as they were, `v2` adds the Hindi
ones, and a text any `v1` rule decides, `v2` decides the same way.

The hash of `v1`'s definition is what every run key recorded before guard sets existed
(`test_guard_keys.py` recomputes the keys themselves); the hash of `v2`'s moves with every
pattern and word it holds, and is pinned here so a change to a list is a deliberate one."""

from __future__ import annotations

import json
import string
import unicodedata
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource

from intentguard.config.env import Env
from intentguard.domain import hindi_words, signals
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.guards import (
    DEFAULT_GUARD_SET,
    GUARD_SETS,
    V1,
    V2,
    UnknownGuardSetError,
    guard_set,
)
from intentguard.domain.research import canonical_json, sha256_hex
from intentguard.domain.signals import (
    Evidence,
    build_evidence,
    cue_words,
    join_evidence,
    split_evidence,
)
from intentguard.domain.text import normalize_text
from intentguard.domain.words import word_pattern, words_of
from intentguard.scoring import pipeline
from intentguard.scoring.protocol import ScoreResult

REPO = Path(__file__).resolve().parents[4]
V1_SHA256 = "cfde685813e932524c913fe3ca5e1aeb40e089e86e7e00f271b11f43fadcca07"
# Moves with any pattern or word v2 holds. Change it in the same commit as the list, and have
# a Hindi speaker read the list again (the plan's question 21).
V2_SHA256 = "21af4263cf7fc43fcc28b6118a14a9acabf1841e3d35a8c0282434799c2a78de"
DATASETS = (
    REPO / "datasets" / "synthetic" / "wts_benchmark.jsonl",
    REPO / "experiments" / "datasets" / "wts-calls" / "v0" / "items.jsonl",
    REPO / "experiments" / "datasets" / "wts-multichannel" / "v0" / "items.jsonl",
)


class FixedScorer:
    name = "fixed"
    version = "fixed-1"
    kind = "test"
    prompt_style: str | None = "direct"
    remote = False

    def load(self) -> None:
        return None

    def score(self, text: str) -> ScoreResult:
        return ScoreResult(score=0.9, verdict="fixed 0.9", prompt=())


PARAMS = PolicyParams()


# ---- the sets ---------------------------------------------------------------------------


def test_v1_is_what_domain_signals_holds_and_its_hash_is_the_recorded_one() -> None:
    assert V1.definition() == signals.guard_definition()
    assert V1.rules_sha256() == V1_SHA256
    assert sha256_hex(canonical_json(signals.guard_definition())) == V1_SHA256
    assert pipeline.parameters()["guard_rules_sha256"] == V1_SHA256


def test_v2_has_its_own_hash_and_the_pipeline_reports_it() -> None:
    assert V2.rules_sha256() == V2_SHA256
    assert V2.rules_sha256() != V1.rules_sha256()
    assert pipeline.parameters(V2)["guard_rules_sha256"] == V2_SHA256
    assert dict(pipeline.parameters(V2)) == {
        **pipeline.parameters(),
        "guard_rules_sha256": V2_SHA256,
    }


def test_v2s_definition_holds_v1s_patterns_and_is_plain_data() -> None:
    definition = V2.definition()

    assert definition["opt_out_patterns"] == list(signals.OPT_OUT_PATTERNS)
    assert definition["guard_set"] == "v2"
    assert json.loads(json.dumps(definition)) == definition  # canonical-JSON safe
    assert V2.definition() == definition  # stable


def test_the_registry_names_the_sets_and_refuses_another() -> None:
    assert (guard_set("v1"), guard_set("v2")) == (V1, V2)
    assert set(GUARD_SETS) == {"v1", "v2"} and DEFAULT_GUARD_SET == "v1"
    with pytest.raises(UnknownGuardSetError, match="v3"):
        guard_set("v3")


class ExplicitEnv(Env):
    """Env from constructor values only: the shell and the developer's .env stay out."""

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings,)


def test_the_environment_names_a_guard_set_and_defaults_to_v1() -> None:
    assert ExplicitEnv().guard_set == "v1"
    assert ExplicitEnv(guard_set="v2").guard_set == "v2"
    assert ExplicitEnv(guard_set=" v2 ").guard_set == "v2"
    with pytest.raises(ValueError, match="GUARD_SET must be one of v1, v2"):
        ExplicitEnv(guard_set="v3")
    with pytest.raises(ValueError, match="GUARD_SET"):
        ExplicitEnv(guard_set="")


# ---- v2 keeps what v1 decides -------------------------------------------------------------


def _rows(path: Path) -> list[dict[str, str]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


@pytest.mark.parametrize("path", DATASETS, ids=lambda path: path.parent.name)
def test_v2_decides_every_english_text_of_the_frozen_data_as_v1_does(path: Path) -> None:
    """The published numbers do not move under `guards = "v2"` either: on the benchmark and
    the two research datasets that are English, each text is decided by the same guard."""
    rows = _rows(path)
    decided = 0
    for row in rows:
        prepared = pipeline.prepare(row["text"])
        v1 = pipeline.decided_by_guard(prepared, V1)
        assert pipeline.decided_by_guard(prepared, V2) == v1, row.get("key") or row.get("id")
        decided += v1 is not None
    assert 0 < decided < len(rows)


FRAGMENTS = [
    *("do not call me", "don't call me", "remove me from the list", "take my number off"),
    *("unsubscribe me", "dnc", "call mat karo", "mera number hata do", "abhi ", "Customer: "),
    *("कॉल मत करो", "मुझे लिस्ट से हटा दो", "yes", "no", "haan", "ji", "हाँ", "ठीक है"),
    *(".", ", ", " ", "\n", "x", "stop calling me", "Agent: ", "dobara phone mat karna"),
]


@settings(max_examples=400, deadline=None)
@given(parts=st.lists(st.sampled_from(FRAGMENTS), max_size=10))
def test_whatever_v1_stops_v2_stops(parts: list[str]) -> None:
    text = "".join(parts)
    if V1.opt_out(text):
        assert V2.opt_out(text)


ASCII = st.text(alphabet=string.ascii_letters + string.digits + " .,!?'\n:-", max_size=120)


HINDI = hindi_words.BARE_TOKENS | hindi_words.HINDI_MARKERS | hindi_words.COPULA


@settings(max_examples=400, deadline=None)
@given(text=ASCII)
def test_on_ascii_text_without_a_hindi_word_v2_reads_bare_as_v1_does(text: str) -> None:
    """ASCII words are `[a-z]+` words in both sets; v2 differs from v1 by its Hindi tokens, its
    "hai" after a bare token and its two-word threshold for a Hindi reply, which only a Hindi
    word brings in. A text with none is read alike."""
    if not set(words_of(text.lower())) & HINDI:
        assert V1.bare_reply(text) is V2.bare_reply(text)


@settings(max_examples=300, deadline=None)
@given(
    parts=st.lists(
        st.sampled_from(
            [
                "yes",
                "no",
                "ok",
                "sure",
                "send",
                "me",
                "it",
                "the",
                "details",
                "please",
                "thanks",
                "i",
                "am",
                "interested",
                "sir",
                "madam",
                "ma'am",
                ".",
                ",",
            ]
        ),
        max_size=8,
    )
)
def test_on_english_words_v2_reads_bare_as_v1_does(parts: list[str]) -> None:
    text = " ".join(parts)
    assert V1.bare_reply(text) is V2.bare_reply(text)


# ---- bare replies in both scripts -----------------------------------------------------------

BARE = [
    "haan",
    "Haan.",
    "han",
    "haan ji",
    "ji",
    "ji haan",
    "nahi",
    "Nahin.",
    "nahi ji",
    "theek hai",
    "Thik hai",
    "accha",
    "acha",
    "hmm",
    "haan theek hai ji",
    "Customer: Haan ji. Customer: Theek hai.",
    "हाँ",
    "हां",
    "नहीं",
    "नही",
    "जी",
    "जी हाँ",
    "ठीक है",
    "अच्छा",
    "हम्म",
    "हाँ जी, ठीक है।",
    "Customer: हाँ। Customer: नहीं।",
    "Customer: haan ji. Customer: ठीक है.",
    "theek hai theek hai theek hai",
    "ha ha thik hai",
    "haan haan haan",
    "accha hai",
    "nahi hai",
    "ठीक है ठीक है ठीक है",
    "हाँ हाँ ठीक है",
    "नहीं जी",
    "haan ji, accha ji, theek hai ji",
    "nahi sir",
    "haan sir boliye",
    "ji sir boliye",
    "haan madam",
    "haan ma'am boliye",
    "haan Ma\u2019am boliye",  # a typographic apostrophe
    "bolo",
    "boliye",
    "haan bolo ji",
    "नहीं सर",
    "जी सर बोलिए",
    "हाँ मैडम",
    "बोलो",
]
NOT_BARE = [
    "मुझे इसमें दिलचस्पी है",
    "Customer: हां, मुझे और जानकारी चाहिए",
    "नहीं, मुझे कार्ड नहीं चाहिए",
    "haan mujhe card chahiye",
    "haan mujhe interest hai",
    "nahi mujhe interest nahi hai",
    "kal phone karna aur details bhej dena",
    "ठीक है, कल फ़ोन करना",
    "क्या ये कार्ड मुफ्त है",
    "Yes I'm interested",
    "ji haan interested hoon",
    "interested hoon",
    "mujhe nahi chahiye",
    "nahi chahiye",
    "haan mujhe chahiye",
    "mujhe interest hai",
    "मुझे नहीं चाहिए",
    "नहीं चाहिए",
    "हाँ मुझे चाहिए",
    "haan sir mujhe card chahiye",
    "nahi sir mujhe interest nahi hai",
    "sir mujhe card chahiye",
    "जी सर मुझे कार्ड चाहिए",
]


@pytest.mark.parametrize("text", BARE)
def test_a_lone_answer_is_a_bare_reply_in_either_script(text: str) -> None:
    assert V2.bare_reply(text)


@pytest.mark.parametrize("text", NOT_BARE)
def test_a_sentence_in_either_script_is_not_a_bare_reply(text: str) -> None:
    assert not V2.bare_reply(text)


def test_an_english_reply_keeps_its_count_with_sir_and_madam() -> None:
    """ "sir" and "madam" are bare only in a reply that is Hindi: English counts as v1 does."""
    for text in ("Thanks sir, send it", "Yes sir, send it", "Yes ma'am", "sir madam thanks"):
        assert V1.bare_reply(text) is V2.bare_reply(text), text
    assert not V2.bare_reply("Thanks sir, send it")
    assert V2.bare_reply("Yes sir")  # a lone yes is bare in both


def test_v1_takes_a_devanagari_sentence_for_a_bare_reply_and_v2_does_not() -> None:
    sentence = "मुझे इसमें दिलचस्पी है"
    assert V1.bare_reply(sentence) and not V2.bare_reply(sentence)
    assert V1.bare_reply("हाँ") and V2.bare_reply("हाँ")


def test_a_devanagari_sentence_is_decided_by_the_model_not_the_bare_rule() -> None:
    prepared = pipeline.prepare("Agent: क्या आप रुचि रखते हैं? Customer: मुझे इसमें दिलचस्पी है।")
    assert pipeline.decided_by_guard(prepared, V1) == pipeline.GUARD_BARE_REPLY
    assert pipeline.decided_by_guard(prepared, V2) is None
    assert pipeline.needs_model("Customer: मुझे इसमें दिलचस्पी है।", V2)
    assert not pipeline.needs_model("Customer: मुझे इसमें दिलचस्पी है।", V1)


# ---- a word is a letter and its marks -----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("नहीं", ["नहीं"]),  # matra ी and anusvara ं
        ("हाँ", ["हाँ"]),  # chandrabindu ँ
        ("हां", ["हां"]),  # anusvara ं
        ("ठीक है", ["ठीक", "है"]),
        ("क्या", ["क्या"]),  # virama ्
        ("दिलचस्पी", ["दिलचस्पी"]),  # virama and matra
        ("फ़ोन", ["फ़ोन"]),  # nukta mark, then the matra
        ("फ़ोन", ["फ़ोन"]),  # the precomposed nukta letter
        ("अच्छा, मुझे चाहिए।", ["अच्छा", "मुझे", "चाहिए"]),
        ("haan! ji.", ["haan", "ji"]),
        ("i'm", ["i", "m"]),
        ("r2d2", ["r", "d"]),
        ("हाँ 123 जी", ["हाँ", "जी"]),
        ("ं ् ़", []),  # marks with no letter are no word
        ("café señor", ["café", "señor"]),
    ],
)
def test_a_letter_and_the_marks_after_it_are_one_word(text: str, expected: list[str]) -> None:
    assert words_of(text) == expected


@pytest.mark.parametrize("text", ["नहीं", "हाँ", "ठीक है", "क्या", "दिलचस्पी", "फ़ोन", "फ़ोन", "मेरा नंबर"])
def test_the_words_are_the_same_in_nfc_nfkc_and_the_form_normalize_text_gives(text: str) -> None:
    """Every form of a text splits into as many words: NFC and NFKC differ only in how the
    nukta letters are composed, and `normalize_text` (NFKC) is what the guards read."""
    counts = {
        len(words_of(form))
        for form in (
            text,
            unicodedata.normalize("NFC", text),
            unicodedata.normalize("NFKC", text),
            normalize_text(text),
        )
    }
    assert len(counts) == 1


def test_a_nukta_letter_is_decomposed_by_normalize_text_and_stays_one_word() -> None:
    precomposed = "फ़ोन"
    normalized = normalize_text(precomposed)

    assert normalized == "फ़ोन" and len(words_of(normalized)) == 1
    assert words_of(precomposed) == [precomposed]


def test_the_word_rule_is_part_of_the_definition() -> None:
    assert V2.definition()["word_rule"] == word_pattern()
    assert "[a-z]+" not in str(V2.definition()["word_rule"])


# ---- the evidence card ----------------------------------------------------------------------

HINGLISH = "Customer: Yes, mujhe interest hai. Bahut accha deal hai, details bhej dijiye."


def test_a_hindi_call_shows_no_english_cue_list_under_v2() -> None:
    scorer = FixedScorer()
    prepared = pipeline.prepare(HINGLISH)

    v1 = pipeline.assess(prepared, scorer, PARAMS)
    v2 = pipeline.assess(prepared, scorer, PARAMS, guards=V2)

    assert cue_words(prepared.scoped) and v1.evidence.cues and not v1.evidence.cues_skipped
    assert v2.evidence.cues == [] and v2.evidence.cues_skipped is True
    assert v2.evidence.verdict == v1.evidence.verdict  # the model's verdict stays
    assert v2.evidence.excerpt and "No cue list" in v2.evidence.text()
    assert (v1.guard_set, v2.guard_set) == ("v1", "v2")
    assert (v1.label, v1.score) == (v2.label, v2.score)  # the cue list decides nothing


def test_an_english_call_keeps_its_cues_under_v2() -> None:
    text = "Customer: Yes, go ahead and send me the brochure, I am interested."
    scorer = FixedScorer()
    prepared = pipeline.prepare(text)

    v1 = pipeline.assess(prepared, scorer, PARAMS)
    v2 = pipeline.assess(prepared, scorer, PARAMS, guards=V2)

    assert v2.evidence == v1.evidence and not v2.evidence.cues_skipped


def test_a_devanagari_opt_out_is_decided_with_a_verdict_and_no_cues() -> None:
    prepared = pipeline.prepare("Customer: दोबारा फ़ोन मत करना। मेरा नंबर हटा दो।")
    result = pipeline.assess(prepared, FixedScorer(), PARAMS, guards=V2)

    assert result.guard == pipeline.GUARD_OPT_OUT and result.opt_out_detected
    assert result.evidence.verdict == signals.OPT_OUT_VERDICT
    assert result.evidence.cues == [] and result.evidence.cues_skipped
    assert result.guard_set == "v2"
    stopped = pipeline.opt_out_guard(prepared, FixedScorer(), V2)
    assert stopped is not None and stopped.evidence.cues_skipped and stopped.guard_set == "v2"
    assert pipeline.opt_out_guard(prepared, FixedScorer()) is None  # v1 reads none of it


def test_the_flag_is_stored_only_when_set_and_survives_the_two_parts() -> None:
    plain = build_evidence("v", "Customer: yes please", ["yes"])
    skipped = build_evidence("v", HINGLISH, (), cues_skipped=True)

    structure, text = split_evidence(plain)
    assert "cues_skipped" not in structure  # a row written as before reads as before
    assert join_evidence(structure, text).cues_skipped is False
    structure, text = split_evidence(skipped)
    assert structure["cues_skipped"] is True
    assert join_evidence(structure, text) == skipped
    assert join_evidence(structure, None).cues_skipped is True  # retention leaves the flag
    assert Evidence.model_validate(skipped.model_dump()) == skipped
