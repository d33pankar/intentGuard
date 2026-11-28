"""The `Trainer` protocol (ADR-0031): one per rung, framework-free at import time, its
training packages imported lazily when it trains.

A trainer plans its optimizer steps, times a few of them (the probe, on a throwaway
copy, so probing never changes what training then does), and trains with its seed. The
trained model scores in process (the val run of a selection), and exports the members
of its family's bundle with the figures of the export's own checks: parity between the
trained model and the exported one, and the quantization's.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from intentguard.domain.decisions import PolicyParams
from intentguard.scoring.protocol import Scorer
from intentguard.scoring.training.data import TrainingData

PROBE_STEPS = 20
PROBE_LIMIT_SECONDS = 30 * 60  # a configuration predicted over 30 minutes is not run


@dataclass(frozen=True, slots=True)
class Probe:
    """The probe's measurement: seconds per optimizer step over `steps` steps, and what
    that predicts for the configuration's `planned_steps`."""

    steps: int
    seconds_per_step: float
    planned_steps: int
    limit_seconds: float = PROBE_LIMIT_SECONDS

    @property
    def predicted_seconds(self) -> float:
        return self.seconds_per_step * self.planned_steps

    @property
    def within_limit(self) -> bool:
        return self.predicted_seconds <= self.limit_seconds

    def describe(self) -> dict[str, object]:
        return {
            "steps": self.steps,
            "seconds_per_step": round(self.seconds_per_step, 4),
            "planned_steps": self.planned_steps,
            "predicted_seconds": round(self.predicted_seconds, 1),
            "limit_seconds": self.limit_seconds,
        }


@dataclass(frozen=True, slots=True)
class Export:
    """A bundle's members (the manifest aside) and the export's checks."""

    members: Mapping[str, bytes]
    checks: Mapping[str, object] = field(default_factory=dict)


class TrainedModel(Protocol):
    @property
    def family(self) -> str: ...

    @property
    def base_model(self) -> str:
        """The pin a bundle's manifest records, or blank."""
        ...

    def details(self) -> Mapping[str, object]:
        """What training did: steps, pairs, losses, seconds; never a text."""
        ...

    def scorer(self, *, name: str, version: str) -> Scorer:
        """The model as trained, scoring in process."""
        ...

    def export(self, workdir: Path, data: TrainingData, params: PolicyParams) -> Export:
        """The bundle's members, checked against the model as trained."""
        ...


class Trainer(Protocol):
    @property
    def rung(self) -> str: ...

    @property
    def family(self) -> str: ...

    @property
    def requires(self) -> tuple[str, ...]:
        """The packages it imports when it trains (the `train` group's, for an encoder)."""
        ...

    def check_ready(self) -> None:
        """Cheap refusals before the data is read (no torch): a base model that is not
        cached and may not be downloaded."""
        ...

    def check_data(self, data: TrainingData) -> None:
        """Cheap refusals of the data (no torch): `finetune` below its 200 items."""
        ...

    def planned_steps(self, data: TrainingData) -> int: ...

    def probe(self, data: TrainingData, steps: int = PROBE_STEPS) -> Probe: ...

    def train(self, data: TrainingData) -> TrainedModel: ...

    def environment(self) -> Mapping[str, object]:
        """The training packages' versions, the device and the threads."""
        ...
