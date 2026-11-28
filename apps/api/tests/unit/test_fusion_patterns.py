"""The patterns of a fusion run (slice 4.9, H3), pure: each case is masked to the seven
non-empty subsets of its channels, a case stays whole (never split across splits, never
mixed with another), the val selection reads train and val alone, its ties break as the
protocol fixes, and the frozen choices apply on test with paired comparisons."""

from __future__ import annotations

import contextlib
import json
from collections import Counter
from dataclasses import replace
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.domain.decisions import PolicyParams
from intentguard.domain.fusion import (
    CALIBRATION_MISSING,
    LEARNED,
    WEIGHTED,
    LearnedFusion,
    learned_from_config,
)
from intentguard.scoring import fusion_choices
from intentguard.scoring.fusion_fit import FusionFitError
from intentguard.scoring.fusion_runs import (
    EQUAL_WEIGHTS,
    NOT_RUN,
    PATTERNS,
    FusionRunError,
    Settings,
    Text,
    cases_of,
    examples_of,
    frozen_block,
    masked,
    pattern_name,
    selection_block,
    text_of,
)

SETTINGS = Settings(cost_ratio=5.0, review_cost=0.2, params=PolicyParams())
RUN_ID = "0196a7f0-0000-7000-8000-000000000001"


def _case(
    key: str,
    split: str,
    label: str,
    scores: dict[str, float],
    guards: dict[str, str] | None = None,
) -> list[Text]:
    return [
        Text(
            key=f"{key}-{channel}",
            case=key,
            split=split,
            channel=channel,
            order=order,
            label="",
            case_label=label,
            score=score,
            guard=(guards or {}).get(channel),
        )
        for order, (channel, score) in enumerate(scores.items(), 1)
    ]


def _texts() -> list[Text]:
    """Calls that tell the truth and emails that do not: weighting the email down pays."""
    return [
        *_case("t1", "train", "INTERESTED", {"call": 0.9, "email": 0.4, "form": 0.7}),
        *_case("t2", "train", "DISENGAGED", {"call": 0.1, "email": 0.8, "form": 0.3}),
        *_case("t3", "train", "INTERESTED", {"call": 0.8, "email": 0.3, "form": 0.6}),
        *_case("t4", "train", "DISENGAGED", {"call": 0.2, "email": 0.7, "form": 0.35}),
        *_case("t5", "train", "UNCERTAIN", {"call": 0.5, "email": 0.5, "form": 0.5}),
        *_case("v1", "val", "INTERESTED", {"call": 0.85, "email": 0.2, "form": 0.65}),
        *_case("v2", "val", "DISENGAGED", {"call": 0.15, "email": 0.9, "form": 0.3}),
        *_case("v3", "val", "DISENGAGED", {"call": 0.3, "email": 0.75, "form": 0.45}),
    ]


def test_seven_patterns_per_case_each_masking_the_others() -> None:
    assert [pattern_name(p) for p in PATTERNS] == [
        "call",
        "email",
        "form",
        "call+email",
        "call+form",
        "email+form",
        "call+email+form",
    ]
    texts = [*_case("a", "val", "INTERESTED", {"call": 0.9, "email": 0.4, "form": 0.7})]
    texts += _case("b", "val", "DISENGAGED", {"email": 0.1, "call": 0.2})  # no form

    inputs = masked(cases_of(texts), None)

    assert sorted(name for case, name in inputs if case == "a") == sorted(
        pattern_name(p) for p in PATTERNS
    )
    assert sorted(name for case, name in inputs if case == "b") == ["call", "call+email", "email"]
    assert [i.channel for i in inputs[("a", "email+form")]] == ["email", "form"]
    assert {i.key for i in inputs[("a", "call")]} == {"a-call"}


def test_a_case_stays_whole() -> None:
    whole = _case("a", "val", "INTERESTED", {"call": 0.9, "email": 0.4})
    straddling = [whole[0], replace(whole[1], split="test")]
    relabelled = [whole[0], replace(whole[1], case_label="DISENGAGED")]

    with pytest.raises(FusionRunError, match="case a"):
        cases_of(straddling)
    with pytest.raises(FusionRunError, match="case a"):
        cases_of(relabelled)
    with pytest.raises(FusionRunError, match="appears once"):
        cases_of([*whole, whole[0]])
    with pytest.raises(FusionRunError, match="call, email, form texts"):
        cases_of(_case("c", "val", "INTERESTED", {"chat": 0.9}))
    # Two cases never mix: each pattern's candidates are one case's texts.
    inputs = masked(cases_of(_texts()), None)
    assert all(
        {i.key.split("-")[0] for i in found} == {case} for (case, _), found in inputs.items()
    )


def test_a_selection_reads_train_and_val_never_test() -> None:
    texts = _texts()

    with pytest.raises(FusionRunError, match="never test"):
        selection_block(
            [*texts, *_case("s1", "test", "INTERESTED", {"call": 0.9})],
            SETTINGS,
            None,
            seed=1,
            run_id=RUN_ID,
        )
    block: dict[str, Any] = selection_block(texts, SETTINGS, None, seed=1, run_id=RUN_ID)
    assert {t["split"] for t in block["texts"]} == {"train", "val"}
    assert {r["case"] for r in block["rows"]} == {"v1", "v2", "v3"}
    with pytest.raises(FusionRunError, match="test texts only"):
        frozen_block(texts, SETTINGS, None, block, seed=1, selection_run_id=RUN_ID)


def test_the_choices_follow_the_val_loss() -> None:
    block: dict[str, Any] = selection_block(_texts(), SETTINGS, None, seed=1, run_id=RUN_ID)
    choices = block["choices"]
    assert isinstance(choices, dict)
    weighted, learned = choices["weighted"], choices["learned"]

    # The emails mislead, so the chosen weights leave them out.
    assert weighted["weights"]["email"] == 0.0
    assert weighted["candidates"] == 4**3 - 1 and weighted["selected_by"] == "expected_loss"
    assert learned["status"] == "fitted" and learned["C"] in (0.01, 0.1, 1.0, 10.0, 100.0)
    numbers = learned_from_config(learned["learned"])
    assert numbers is not None and numbers.fitted_by == RUN_ID
    assert numbers.score_coef["call"] > 0 > numbers.score_coef["email"]
    methods = {row["method"] for row in block["rows"]}
    assert methods == {"average", WEIGHTED, LEARNED}
    assert len(block["rows"]) == 3 * 3 * 7


def test_tied_weights_go_to_the_equal_weights_then_the_smallest_point() -> None:
    # One channel heard per case, each telling the truth: every point that weighs the
    # channel the same way ties, the equal weights among them.
    texts = [
        *_case("t1", "train", "INTERESTED", {"call": 0.9}),
        *_case("t2", "train", "DISENGAGED", {"call": 0.1}),
        *_case("v1", "val", "INTERESTED", {"call": 0.9, "email": 0.8, "form": 0.7}),
        *_case("v2", "val", "DISENGAGED", {"call": 0.1, "email": 0.2, "form": 0.3}),
    ]
    block: dict[str, Any] = selection_block(texts, SETTINGS, None, seed=1, run_id=RUN_ID)
    weighted = block["choices"]["weighted"]
    assert tuple(weighted["weights"].values()) == EQUAL_WEIGHTS and weighted["tied"] > 1

    # Emails that mislead: the points that drop the email tie, and the smallest wins.
    misleading = [
        *texts[:2],
        *_case("v1", "val", "INTERESTED", {"call": 0.9, "email": 0.1, "form": 0.8}),
        *_case("v2", "val", "DISENGAGED", {"call": 0.1, "email": 0.9, "form": 0.2}),
    ]
    chosen: dict[str, Any] = selection_block(misleading, SETTINGS, None, seed=1, run_id=RUN_ID)
    weighted = chosen["choices"]["weighted"]
    # The nine points that drop the email and keep the call and the form tie; (0.5, 0,
    # 0.5) is the smallest of them.
    assert (tuple(weighted["weights"].values()), weighted["tied"]) == ((0.5, 0.0, 0.5), 9)


def test_learned_is_not_run_without_both_labels_in_train() -> None:
    texts = [t for t in _texts() if not (t.split == "train" and t.case_label == "DISENGAGED")]

    block: dict[str, Any] = selection_block(texts, SETTINGS, None, seed=1, run_id=RUN_ID)

    learned = block["choices"]["learned"]
    assert learned["status"] == NOT_RUN and "DISENGAGED" in learned["reason"]
    assert {row["method"] for row in block["rows"]} == {"average", WEIGHTED}


def test_the_test_split_applies_the_frozen_choices() -> None:
    selection = selection_block(_texts(), SETTINGS, None, seed=4, run_id=RUN_ID)
    test = [
        *_case("s1", "test", "INTERESTED", {"call": 0.8, "email": 0.2, "form": 0.6}),
        *_case("s2", "test", "DISENGAGED", {"call": 0.2, "email": 0.85, "form": 0.4}),
        *_case("s3", "test", "UNCERTAIN", {"call": 0.5, "email": 0.5, "form": 0.5}),
    ]

    block: dict[str, Any] = frozen_block(
        test, SETTINGS, None, selection, seed=4, selection_run_id=RUN_ID
    )

    assert block["stage"] == "test" and block["selection_run_id"] == RUN_ID
    assert block["choices"] == selection["choices"]
    compared = {c["method"]: c for c in block["comparisons"]}
    assert set(compared) == {WEIGHTED, LEARNED}
    for comparison in compared.values():
        assert comparison["cases"] == 2 and comparison["difference"]["resamples"] == 10_000
        assert comparison["verdict"] in ("supported", "not_supported", "inconclusive")
    overall = [f for f in block["figures"] if f["pattern"] == "all"]
    assert [f["method"] for f in overall] == ["average", WEIGHTED, LEARNED]
    assert all(f["n"] == 21 and f["stop_or_continue"] == 14 for f in overall)
    assert frozen_block(test, SETTINGS, None, selection, seed=4, selection_run_id=RUN_ID) == block


def test_a_recorded_text_is_checked_as_it_is_read_back() -> None:
    text = _texts()[0]
    assert text_of(text.as_dict()) == text
    for bad in (
        {**text.as_dict(), "score": 1.5},
        {**text.as_dict(), "channel": "sms"},
        {**text.as_dict(), "guard": "maybe"},
        {**text.as_dict(), "order": 0},
        {**text.as_dict(), "text": "Customer: hello"},
    ):
        with pytest.raises(FusionRunError):
            text_of(bad)


# ---- fix round 1 --------------------------------------------------------------------------


def test_the_fit_reads_only_the_rows_the_learned_function_decides() -> None:
    """Rules 1 to 3 decide a row whatever the learned numbers say: an opt-out, no input
    that counts, a conflict. The fit leaves those rows out and counts what it kept."""
    texts = [
        *_case("t1", "train", "INTERESTED", {"call": 0.9, "email": 0.7, "form": 0.8}),
        # call+email and call+email+form are a conflict; the email alone a bare reply.
        *_case(
            "t2",
            "train",
            "DISENGAGED",
            {"call": 0.8, "email": 0.5, "form": 0.1},
            {"email": "bare_reply"},
        ),
        # Every pattern with the call is an opt-out.
        *_case(
            "t3",
            "train",
            "DISENGAGED",
            {"call": 0.15, "email": 0.2, "form": 0.3},
            {"call": "opt_out"},
        ),
    ]
    cases = cases_of(texts)
    inputs = masked(cases, None)

    examples = examples_of(cases, inputs, PolicyParams())

    # t1: 7 rows; t2: call, form, call+email (bare email: no conflict), email+form; the
    # call+form ones conflict; t3: email, form, email+form.
    assert Counter(e.label for e in examples) == {"INTERESTED": 7, "DISENGAGED": 7}
    block: dict[str, Any] = selection_block(
        [*texts, *_case("v1", "val", "INTERESTED", {"call": 0.9})],
        SETTINGS,
        None,
        seed=1,
        run_id=RUN_ID,
    )
    assert block["choices"]["learned"]["fit_rows"] == {"INTERESTED": 7, "DISENGAGED": 7}


def test_the_all_rows_accuracy_interval_is_a_bootstrap_over_cases() -> None:
    block: dict[str, Any] = selection_block(_texts(), SETTINGS, None, seed=5, run_id=RUN_ID)
    overall = next(f for f in block["figures"] if f["pattern"] == "all")
    one = next(f for f in block["figures"] if f["pattern"] == "call")

    assert (overall["interval"], overall["cases"], overall["n"]) == ("case_bootstrap", 3, 21)
    accuracy = overall["accuracy"]
    assert (accuracy["n"], accuracy["method"], accuracy["seed"], accuracy["resamples"]) == (
        3,
        "percentile_bootstrap",
        5,
        10_000,
    )
    assert accuracy["low"] <= accuracy["estimate"] <= accuracy["high"]
    assert (one["interval"], one["accuracy"]["method"], one["accuracy"]["n"]) == (
        "wilson",
        "wilson",
        3,
    )


REAL_FIT = fusion_choices.fit


def _perturbed(monkeypatch: pytest.MonkeyPatch, by: float) -> None:
    """A refit that lands `by` away from the recorded numbers, as another platform's."""
    real = REAL_FIT

    def fit(*args: Any, **kwargs: Any) -> LearnedFusion:
        found = real(*args, **kwargs)
        return replace(found, intercept=found.intercept + by)

    monkeypatch.setattr(fusion_choices, "fit", fit)


def test_an_import_accepts_a_refit_within_its_tolerance(monkeypatch: pytest.MonkeyPatch) -> None:
    """The recorded numbers stand when each lies within 3e-6 of a refit (honest refit
    noise measured at most 2e-6), and the choice and the figures follow from them, not
    from the refit; 1e-5 away is a forgery's room, refused."""
    recorded: dict[str, Any] = selection_block(_texts(), SETTINGS, None, seed=1, run_id=RUN_ID)

    _perturbed(monkeypatch, 1e-7)
    again = selection_block(_texts(), SETTINGS, None, seed=1, run_id=RUN_ID, recorded=recorded)
    assert again == recorded

    _perturbed(monkeypatch, 1e-5)
    with pytest.raises(FusionRunError, match="not what a fit gives"):
        selection_block(_texts(), SETTINGS, None, seed=1, run_id=RUN_ID, recorded=recorded)


def test_every_candidate_records_its_numbers() -> None:
    block: dict[str, Any] = selection_block(_texts(), SETTINGS, None, seed=1, run_id=RUN_ID)
    learned = block["choices"]["learned"]

    assert [c["C"] for c in learned["candidates"]] == [0.01, 0.1, 1.0, 10.0, 100.0]
    chosen = next(c for c in learned["candidates"] if c["C"] == learned["C"])
    assert chosen["learned"] == learned["learned"] and chosen["loss"] == learned["loss"]
    assert all(learned_from_config(c["learned"]) is not None for c in learned["candidates"])


RECORDED = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(min_value=-(10**400), max_value=10**400)
    | st.floats(allow_nan=True, allow_infinity=True)
    | st.text(max_size=6),
    lambda inner: (
        st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=6), inner, max_size=3)
    ),
    max_leaves=10,
)
_GOOD: dict[str, Any] = {}


def _good() -> dict[str, Any]:
    if not _GOOD:
        _GOOD.update(selection_block(_texts(), SETTINGS, None, seed=1, run_id=RUN_ID))
    return _GOOD


@settings(max_examples=300, deadline=None)
@given(field=st.sampled_from(sorted(Text.__dataclass_fields__)), value=RECORDED, junk=RECORDED)
def test_the_block_readers_refuse_what_they_cannot_read(
    field: str, value: object, junk: object
) -> None:
    """A crafted export's texts, calibration, choices or candidates are refused
    (`FusionRunError`), never raised on."""
    with contextlib.suppress(FusionRunError):
        text_of({**_texts()[0].as_dict(), field: value})
    with contextlib.suppress(FusionRunError):
        masked(cases_of(_texts()), junk)
    with contextlib.suppress(FusionRunError):
        fusion_choices.recorded_candidates(junk)
    with contextlib.suppress(FusionRunError):
        fusion_choices.recorded_candidates({"candidates": [junk] * 5})
    good = _good()
    for forged in (
        junk,
        {**good, "choices": junk},
        {**good, "choices": {**good["choices"], "learned": junk}},
        {**good, "choices": {**good["choices"], "weighted": {"weights": junk}}},
        {**good, "stage": junk},
    ):
        with contextlib.suppress(FusionRunError):
            frozen_block(
                _test_texts(),
                SETTINGS,
                None,
                forged if isinstance(forged, dict) else {"stage": forged},
                seed=1,
                selection_run_id=RUN_ID,
            )


def _test_texts() -> list[Text]:
    return [
        *_case("s1", "test", "INTERESTED", {"call": 0.8, "email": 0.2, "form": 0.6}),
        *_case("s2", "test", "DISENGAGED", {"call": 0.2, "email": 0.85, "form": 0.4}),
    ]


def test_a_refused_candidate_stands_only_for_the_refits_own_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fit(*args: Any, **kwargs: Any) -> LearnedFusion:
        if kwargs["regularization"] == 100.0:
            raise FusionFitError("the fit did not converge in 10000 iterations")
        return REAL_FIT(*args, **kwargs)

    monkeypatch.setattr(fusion_choices, "fit", fit)
    recorded: dict[str, Any] = selection_block(_texts(), SETTINGS, None, seed=1, run_id=RUN_ID)
    refused = recorded["choices"]["learned"]["candidates"][-1]
    assert (refused["C"], refused["status"]) == (100.0, "refused")
    assert selection_block(_texts(), SETTINGS, None, seed=1, run_id=RUN_ID, recorded=recorded)

    for reason in ("it was a Tuesday", "x" * 2_000_000):
        forged = json.loads(json.dumps(recorded))
        forged["choices"]["learned"]["candidates"][-1]["reason"] = reason
        with pytest.raises(FusionRunError):
            selection_block(_texts(), SETTINGS, None, seed=1, run_id=RUN_ID, recorded=forged)


def test_a_row_with_no_calibration_never_enters_the_fit() -> None:
    """A score the band could not read (no calibration for its version) sends its row to
    review whatever the learned numbers say: the fit leaves it out, as rules 1 to 3."""
    texts = [
        *_case("t1", "train", "INTERESTED", {"call": 0.9, "email": 0.8}),
        *_case("t2", "train", "DISENGAGED", {"call": 0.1, "email": 0.2}),
    ]
    cases = cases_of(texts)
    inputs = masked(cases, None)
    for key in [k for k in inputs if k[0] == "t1"]:
        inputs[key] = [
            replace(i, review_reason=CALIBRATION_MISSING) if i.channel == "call" else i
            for i in inputs[key]
        ]

    examples = examples_of(cases, inputs, PolicyParams())

    # t1 keeps the email alone: the call alone and call+email are reviews for the call's
    # missing calibration; t2 keeps its three.
    assert Counter(e.label for e in examples) == {"INTERESTED": 1, "DISENGAGED": 3}
