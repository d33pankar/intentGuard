"""The replaceable scorer interface every model implements.

A scorer turns prepared text into a score in [0, 1] plus the parts of the
evidence only it knows (its verdict line, the prompt it used). Guards, the
label band and the decision are applied by the pipeline, never by a scorer,
so every model is judged by the same policy.

`remote` says whether scoring sends the text out of the process: true only for an LLM
scorer (ADR-0036), which the pipeline never calls once a guard has decided.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol

from intentguard.domain.signals import LlmEvidence


def is_runtime_panic(exc: BaseException) -> bool:
    """Whether `exc` is a Rust runtime's panic surfacing through pyo3
    (`pyo3_runtime.PanicException`, a `BaseException`): the one exception that is no
    `Exception` and still a model's failure (ADR-0031). Every other `BaseException` (an
    interpreter's exit, a cancellation, a group of them) is never the model's."""
    kind = type(exc)
    return kind.__module__ == "pyo3_runtime" and kind.__name__ == "PanicException"


class ScorerError(RuntimeError):
    """Inference failed. The pipeline records a failure; it never guesses. `title` is
    what a stored error says of it (ADR-0015): fixed text, never the message."""

    title = "The model failed to score"


class ScorerUnavailableError(ScorerError):
    """The model cannot be loaded or may not score now (its bundle is unavailable, or
    the version chosen at ingest is no longer active). The guards still decide what they
    decide without it (ADR-0012); only text the model must judge fails."""

    title = "The model could not be loaded"


class NonFiniteScoreError(ScorerError):
    """The model gave a score that is not a finite number."""

    title = "The model gave a score that is not a number"


@dataclass(frozen=True, slots=True)
class ScoreResult:
    score: float  # a score in [0, 1]; a probability only if the model version says so
    verdict: str
    prompt: tuple[str, ...] = ()
    details: Mapping[str, float] = field(default_factory=dict)
    llm: LlmEvidence | None = None  # an LLM scorer's answer (evidence schema 3)


class Scorer(Protocol):
    name: str
    version: str
    kind: str
    prompt_style: str | None
    remote: bool  # scoring sends the text to another service (an LLM's provider)

    def load(self) -> None:
        """Load weights once per process. Idempotent."""
        ...

    def score(self, text: str) -> ScoreResult:
        """Score normalized text. Raises ScorerError when inference fails."""
        ...
