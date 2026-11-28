"""Evidence schema 2 (ADR-0024): the structure of an assessment's evidence stays on the
append-only row and its text (the quotes and the excerpt) lives beside the
communication, where retention can remove it; `split_evidence` and `join_evidence`
are each other's inverse, a join without text is redacted, and a schema-1 row (written
before 2.8) reads as it was."""

from __future__ import annotations

import json

from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.domain.signals import (
    EVIDENCE_SCHEMA_VERSION,
    CueHit,
    Evidence,
    join_evidence,
    split_evidence,
)


def _evidence() -> Evidence:
    return Evidence(
        verdict="Interested",
        guard=None,
        prompt=["p1"],
        cues=[
            CueHit(cue="interested", speaker="Customer", quote="I'm interested.", strong=True),
            CueHit(cue="great", speaker="", quote="great, ok", strong=False),
        ],
        excerpt="Customer: hello … bye",
    )


def test_split_keeps_the_structure_and_moves_the_text() -> None:
    structure, text = split_evidence(_evidence())

    assert EVIDENCE_SCHEMA_VERSION == 2
    assert structure == {
        "schema_version": 2,
        "verdict": "Interested",
        "guard": None,
        "prompt": ["p1"],
        "cues": [
            {"cue": "interested", "speaker": "Customer", "strong": True},
            {"cue": "great", "speaker": "", "strong": False},
        ],
    }
    assert text == {"excerpt": "Customer: hello … bye", "quotes": ["I'm interested.", "great, ok"]}
    assert "interested." not in json.dumps(structure) and "hello" not in json.dumps(structure)


def test_join_restores_the_evidence() -> None:
    structure, text = split_evidence(_evidence())

    joined = join_evidence(structure, text)

    assert joined == _evidence() and joined.redacted is False


def test_join_without_text_is_redacted() -> None:
    structure, _ = split_evidence(_evidence())

    joined = join_evidence(structure, None)

    assert joined.redacted is True and joined.excerpt == ""
    assert [(h.cue, h.speaker, h.quote, h.strong) for h in joined.cues] == [
        ("interested", "Customer", "", True),
        ("great", "", "", False),
    ]
    assert joined.verdict == "Interested" and joined.prompt == ["p1"]
    rendered = joined.text()
    assert "interested." not in rendered and "hello" not in rendered
    assert "removed" in rendered  # the cue line says the quote is gone


def test_a_schema_1_row_reads_as_it_was() -> None:
    """Written before 2.8: the quotes and the excerpt sit inside the stored structure."""
    stored = {**_evidence().model_dump(), "schema_version": 1}
    del stored["redacted"]  # the column had no such key then
    as_was = _evidence().model_copy(update={"schema_version": 1})

    assert join_evidence(stored, None) == as_was
    assert join_evidence(stored, {"excerpt": "ignored", "quotes": ["x", "y"]}) == as_was
    assert join_evidence(stored, None).redacted is False


# Quotes carry a marker no cue structure holds, so their absence from it can be checked.
_QUOTES = st.lists(
    st.text(alphabet=st.characters(categories=("Lu", "Ll")), min_size=1, max_size=60).map(
        lambda text: "q#" + text
    ),
    max_size=6,
)


@given(quotes=_QUOTES, excerpt=st.text(max_size=120), verdict=st.text(max_size=40))
@settings(max_examples=150)
def test_split_then_join_is_the_identity_for_any_text(
    quotes: list[str], excerpt: str, verdict: str
) -> None:
    evidence = Evidence(
        verdict=verdict,
        cues=[CueHit(cue=f"c{i}", quote=q, strong=i % 2 == 0) for i, q in enumerate(quotes)],
        excerpt=excerpt,
    )

    structure, text = split_evidence(evidence)

    assert join_evidence(structure, text) == evidence
    assert all(q not in json.dumps(structure["cues"]) for q in quotes)
