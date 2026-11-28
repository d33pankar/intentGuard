"""The worker's job scorer (ADR-0030, ADR-0031): a model's failure on a text is
`ModelFailedOnTextError`, which the guards read as unavailability (an opt-out is still
decided at the cap), logged and stored by type alone; a runtime's panic is the one
`BaseException` taken for the model's, and every other one goes up as it is."""

from __future__ import annotations

import asyncio

import pytest

from intentguard.domain.decisions import PolicyParams
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import JobScorer, ModelFailedOnTextError
from intentguard.scoring.pipeline import OPT_OUT_SCORE_CAP, assess, prepare
from intentguard.scoring.protocol import ScorerError, ScoreResult, ScorerUnavailableError

QUOTED = "my phone is 9000000021"


def _panic() -> BaseException:
    panic: type[BaseException] = type("PanicException", (BaseException,), {})
    panic.__module__ = "pyo3_runtime"
    return panic(f"byte index 3 is not a char boundary; it is inside `{QUOTED}`")


class _Raising:
    name, version, kind = "baseline", "baseline-tfidf-lr-v1", "sklearn"
    prompt_style: str | None = None
    remote = False

    def __init__(self, exc: BaseException) -> None:
        self.exc = exc

    def load(self) -> None:
        return None

    def score(self, text: str) -> ScoreResult:
        raise self.exc


def _job(exc: BaseException) -> JobScorer:
    model = ModelVersion(name="baseline", version="baseline-tfidf-lr-v1", family="baseline")
    job = JobScorer(model, None, pinned=False)
    job._loaded = _Raising(exc)
    return job


@pytest.mark.parametrize("failure", [ScorerError(QUOTED), _panic()])
def test_a_models_failure_on_a_text_is_unavailability_for_the_guards(
    failure: BaseException,
) -> None:
    job = _job(failure)
    with pytest.raises(ModelFailedOnTextError) as raised:
        job.score("Customer: tell me more")
    assert isinstance(raised.value, ScorerUnavailableError)
    assert raised.value.__cause__ is None and raised.value.__suppress_context__  # not chained
    assert QUOTED not in str(raised.value)
    opted_out = assess(
        prepare("Agent: Hi. Customer: please do not call me again"), job, PolicyParams()
    )
    assert opted_out.opt_out_detected and opted_out.score == OPT_OUT_SCORE_CAP


@pytest.mark.parametrize(
    "exc",
    [
        BaseExceptionGroup("cancelled", [asyncio.CancelledError()]),
        asyncio.CancelledError(),
        KeyboardInterrupt(),
        type("Other", (BaseException,), {})(),
        ValueError("not the model's"),
    ],
)
def test_every_other_exception_goes_up_as_it_is(exc: BaseException) -> None:
    with pytest.raises(type(exc)):
        _job(exc).score("Customer: tell me more")
