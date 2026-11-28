"""The opt-out rule's cost, and that bounding it changed no decision (ADR-0036, fix round 3).

Ingest asks the guards of an LLM-pinned text on the request path (`pipeline.needs_model`),
so each must cost one pass. Two opt-out patterns, `remove me from .*list` and `take me off
.*list`, were quadratic under `re.search`: every "remove me from " scanned to the end of the
text for a "list" and backed off (1 to 2 s at 200,000 characters). `signals._GapRule` reads
them as two searches. It decides exactly the same texts, so the guards' definition, its
hash and every run key (ADR-0028) stay as they were, and the published numbers cannot move:
this file holds it to the regular expressions on the frozen benchmark, both research
datasets and arbitrary text."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.domain import signals
from intentguard.domain.research import canonical_json, sha256_hex
from intentguard.domain.signals import OPT_OUT_PATTERNS, guard_definition, opt_out_detected
from intentguard.domain.text import collapse_whitespace, normalize_text
from intentguard.scoring import pipeline

REPO = Path(__file__).resolve().parents[4]
DATASETS = (
    REPO / "datasets" / "synthetic" / "wts_benchmark.jsonl",
    REPO / "experiments" / "datasets" / "wts-calls" / "v0" / "items.jsonl",
    REPO / "experiments" / "datasets" / "wts-multichannel" / "v0" / "items.jsonl",
)
# The hash of the guards' definition at the start of slice 4.10: every run key hashes it
# (`pipeline.parameters`). A guard that changes is a new configuration, and moves it.
GUARD_RULES_SHA256 = "cfde685813e932524c913fe3ca5e1aeb40e089e86e7e00f271b11f43fadcca07"

_ORIGINAL = tuple(re.compile(pattern) for pattern in OPT_OUT_PATTERNS)


def by_regex(text: str) -> bool:
    """The rule as it was written: each pattern a regular expression, searched whole."""
    lowered = collapse_whitespace(normalize_text(text)).lower()
    return any(rx.search(lowered) for rx in _ORIGINAL)


def test_the_guards_definition_and_its_hash_are_unchanged() -> None:
    assert guard_definition()["opt_out_patterns"] == list(OPT_OUT_PATTERNS)
    assert sha256_hex(canonical_json(guard_definition())) == GUARD_RULES_SHA256
    assert pipeline.parameters()["guard_rules_sha256"] == GUARD_RULES_SHA256


@pytest.mark.parametrize(
    ("text", "stops"),
    [
        ("Please remove me from your mailing list.", True),
        ("remove me from list", True),  # nothing between: `.*` is empty
        ("Remove me from all of your marketing and contact lists please", True),
        ("take me off your calling list", True),
        ("take me off the list", True),
        ("take me off", False),
        ("remove me from this call, it is a list of fees", True),  # a list, later: as the regex
        ("list the fees, then remove me from", False),  # the list is first
        ("I will remove you from the list", False),
        ("take my number off", True),
        ("remove\nme   from\n\nyour\nlist", True),  # whitespace is collapsed first
        ("REMOVE ME FROM YOUR LIST", True),
        ("remove me from " * 3, False),
        (("remove me from " * 3) + "list", True),
    ],
)
def test_the_gap_patterns_decide_as_they_did(text: str, stops: bool) -> None:
    assert opt_out_detected(text) is stops
    assert by_regex(text) is stops


@pytest.mark.parametrize("path", DATASETS, ids=lambda path: path.parent.name)
def test_every_text_of_the_frozen_data_is_decided_as_before(path: Path) -> None:
    """The guards decide the same on every text the published numbers come from: the
    frozen benchmark, `wts-calls` v0 and `wts-multichannel` v0 (and its scoped customer
    turns, which is what the pipeline reads)."""
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    assert len(rows) >= 62
    stops = 0
    for row in rows:
        for text in (row["text"], pipeline.prepare(row["text"]).scoped):
            assert opt_out_detected(text) is by_regex(text), row.get("key") or row.get("id")
        stops += opt_out_detected(pipeline.prepare(row["text"]).scoped)
    assert 0 < stops < len(rows)  # both kinds of text: the check is not vacuous


FRAGMENTS = [
    *("remove me from ", "take me off ", "list", "lists", "your ", "the ", "mailing ", "me "),
    *("from ", "off ", "\n", "  ", "unsubscribe me", "Customer: ", "Agent: ", "x", "REMOVE ME"),
    *("take my number off", "put me on the do not call", "do not call me", "dnc", ".", ", "),
]


@settings(max_examples=500, deadline=None)
@given(parts=st.lists(st.sampled_from(FRAGMENTS), max_size=14))
def test_no_text_is_decided_differently(parts: list[str]) -> None:
    text = "".join(parts)
    assert opt_out_detected(text) is by_regex(text)


@settings(max_examples=300, deadline=None)
@given(text=st.text(max_size=120))
def test_nor_is_any_arbitrary_text(text: str) -> None:
    assert opt_out_detected(text + " remove me from the") is by_regex(text + " remove me from the")
    assert opt_out_detected(text) is by_regex(text)


GAP_PATTERNS = [pattern for pattern in OPT_OUT_PATTERNS if ".*" in pattern]


@pytest.mark.parametrize("pattern", GAP_PATTERNS)
@pytest.mark.parametrize(
    "text",
    [
        "remove me from this\nlist",  # `.` stops at a newline: the list is on another line
        "take me off this\nlist",
        "list\nremove me from you",
        "remove me from this list\nthanks",
        "thanks\nremove me from this list",
        "remove me from this\nlist\nremove me from that list",
        "take me off the\n\n\nlist\ntake me off",
        "\nremove me from \n list\n",
        "remove me from \n",
        "",
    ],
)
def test_a_gap_rule_stops_at_a_newline_as_the_regular_expression_does(
    pattern: str, text: str
) -> None:
    """The guards read a text whitespace-collapsed, where no newline is left, but the rule
    does not rely on it: line by line it is the regular expression's, for any text."""
    rule = signals._GapRule(pattern)

    assert bool(rule.search(text)) is bool(re.search(pattern, text))


@settings(max_examples=500, deadline=None)
@given(parts=st.lists(st.sampled_from(FRAGMENTS), max_size=14))
def test_a_gap_rule_decides_any_text_as_the_regular_expression_does(parts: list[str]) -> None:
    """Raw text, newlines and runs of spaces kept (`FRAGMENTS` holds both)."""
    text = "".join(parts)
    for pattern in GAP_PATTERNS:
        assert bool(signals._GapRule(pattern).search(text)) is bool(re.search(pattern, text)), text


def test_every_pattern_is_searched_in_one_pass() -> None:
    """No rule of the guard holds a `.*` or a `.+` a regular expression could back off
    over: the two gap patterns are `_GapRule`s, whose halves are plain."""
    for rule in signals._OPT_OUT_RES:
        for part in (rule._before, rule._after) if isinstance(rule, signals._GapRule) else (rule,):
            assert ".*" not in part.pattern and ".+" not in part.pattern, rule.pattern


@pytest.mark.parametrize(
    "pattern",
    [
        "no gap at all",
        "(a|ab).*c",  # a regular expression's leftmost match need not end first
        r"remove\s+me.*list",
        "one.*two.*three",
        "x.+y",
    ],
)
def test_a_gap_rule_is_only_for_literal_text_before_one_gap(pattern: str) -> None:
    with pytest.raises(ValueError, match="not a"):
        signals._GapRule(pattern)


def _took(text: str) -> float:
    """The best of three runs' CPU time of the guards over `text`, scoped as the pipeline
    reads it (CPU time, which a busy machine disturbs least)."""
    best = float("inf")
    for _ in range(3):
        started = time.process_time()
        pipeline.needs_model(text)
        best = min(best, time.process_time() - started)
    return best


@pytest.mark.parametrize(
    "phrase", ["remove me from ", "take me off ", "remove me from take me off "]
)
def test_the_guards_cost_one_pass_at_200k_characters(phrase: str) -> None:
    """No "list" anywhere, so each phrase scans to the end under the regular expression.
    Quadratic work grows sixteenfold when the text grows fourfold; one pass, fourfold."""
    small = (phrase * (100_000 // len(phrase) + 1))[:100_000]
    large = (phrase * (400_000 // len(phrase) + 1))[:400_000]

    assert _took(small[:100_000]) < 1.0
    assert _took(large) / _took(small) < 8.0
    at_the_cap = (phrase * (200_000 // len(phrase) + 1))[:200_000]
    assert _took(at_the_cap) < 3.0
