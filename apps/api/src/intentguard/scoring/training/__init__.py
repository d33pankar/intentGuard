"""Training on the laptop (ADR-0031): a `Trainer` per rung (`tfidf`, `setfit`,
`finetune`), framework-free at import time. scikit-learn, torch, transformers and
onnxruntime's quantizer are imported lazily, inside the trainers, from the `train`
dependency group (`uv run --group train`), which `just install`, CI and the image never
install. The worker serves what they export: `tfidf` bundles in plain Python,
`onnx_classifier` bundles on onnxruntime (`scoring.onnx_classifier`).

The caller (`experiments.services.training`) reads train and val through
`FileDataset.records` and hands a trainer a `TrainingData`; nothing here reads a
dataset, and the test split never reaches a trainer.
"""

from __future__ import annotations

from intentguard.scoring.training.data import Example, TrainingData, TrainingError, training_data
from intentguard.scoring.training.protocol import (
    PROBE_LIMIT_SECONDS,
    PROBE_STEPS,
    Export,
    Probe,
    TrainedModel,
    Trainer,
)
from intentguard.scoring.training.settings import (
    FINETUNE,
    RUNGS,
    SETFIT,
    TFIDF,
    FinetuneSettings,
    SetFitSettings,
    TfidfSettings,
    TrainSettings,
)


def trainer_for(
    settings: TfidfSettings | SetFitSettings | FinetuneSettings, *, download: bool = False
) -> Trainer:
    """The rung's trainer. `download` lets an encoder rung fetch its pinned base model
    into the model cache; without it a base model that is not cached is refused."""
    if isinstance(settings, TfidfSettings):
        from intentguard.scoring.training.tfidf import TfidfTrainer

        return TfidfTrainer(settings)
    if isinstance(settings, SetFitSettings):
        from intentguard.scoring.training.setfit import SetFitTrainer

        return SetFitTrainer(settings, download=download)
    from intentguard.scoring.training.finetune import FinetuneTrainer

    return FinetuneTrainer(settings, download=download)


def always_probes(trainer: Trainer) -> bool:
    """Whether the command probes this rung even without `--probe` (`finetune`)."""
    return bool(getattr(trainer, "always_probe", False))


__all__ = [
    "FINETUNE",
    "PROBE_LIMIT_SECONDS",
    "PROBE_STEPS",
    "RUNGS",
    "SETFIT",
    "TFIDF",
    "Example",
    "Export",
    "FinetuneSettings",
    "Probe",
    "SetFitSettings",
    "TfidfSettings",
    "TrainSettings",
    "TrainedModel",
    "Trainer",
    "TrainingData",
    "TrainingError",
    "always_probes",
    "trainer_for",
    "training_data",
]
