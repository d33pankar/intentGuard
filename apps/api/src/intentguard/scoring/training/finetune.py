"""The `finetune` rung (ADR-0031): the encoder (with its pooling) and a linear layer over
the three labels trained end to end with cross-entropy, AdamW with a linear warmup and
decay, on the CPU. The layer's weights become `head.json`'s rows, so the worker scores
it as it scores a SetFit head.

It runs only with `MIN_ITEMS` (200) or more training items, refused before anything is
loaded: with fewer it would memorize them (neither dataset of slice 4.3 reaches 200).
The command also probes it every time and runs it only when the probe predicts under
30 minutes.
"""

from __future__ import annotations

import random
import statistics
import time
from collections.abc import Mapping, Sequence
from typing import Any

from intentguard.scoring import onnx_classifier
from intentguard.scoring.onnx_classifier import Head
from intentguard.scoring.training import encoders, pairs
from intentguard.scoring.training.base_models import (
    Snapshot,
    base_model,
    require_cached,
    snapshot,
)
from intentguard.scoring.training.data import Example, TrainingData, TrainingError
from intentguard.scoring.training.encoder_model import TrainedEncoder
from intentguard.scoring.training.protocol import PROBE_STEPS, Probe
from intentguard.scoring.training.settings import FINETUNE, FinetuneSettings

MIN_ITEMS = 200
LABEL_ORDER = ("DISENGAGED", "INTERESTED", "UNCERTAIN")  # scikit-learn's order, sorted


def check_size(data: TrainingData) -> None:
    if len(data.train) < MIN_ITEMS:
        msg = (
            f"the finetune rung needs {MIN_ITEMS} or more training items; this dataset "
            f"has {len(data.train)} once guard items are left out (use the setfit rung)"
        )
        raise TrainingError(msg)


class FinetuneTrainer:
    rung = FINETUNE
    family = onnx_classifier.FAMILY
    requires: tuple[str, ...] = ("torch", "transformers", "onnx")  # the train group
    always_probe = True

    def __init__(self, settings: FinetuneSettings, *, download: bool = False) -> None:
        self.settings = settings
        self.base = base_model(settings.base_model)
        self._download = download
        self._snapshot: Snapshot | None = None

    @property
    def snapshot(self) -> Snapshot:
        if self._snapshot is None:
            self._snapshot = snapshot(self.base, download=self._download)
        return self._snapshot

    def check_ready(self) -> None:
        require_cached(self.base, download=self._download)

    def check_data(self, data: TrainingData) -> None:
        check_size(data)

    def planned_steps(self, data: TrainingData) -> int:
        check_size(data)
        return pairs.planned_steps(
            len(data.train), batch_size=self.settings.batch_size, epochs=self.settings.epochs
        )

    def environment(self) -> Mapping[str, object]:
        return encoders.environment()

    def _batches(self, data: TrainingData) -> list[Sequence[int]]:
        """Indexes of the training items, shuffled per epoch by the seed and the epoch."""
        batches: list[Sequence[int]] = []
        for epoch in range(self.settings.epochs):
            order = list(range(len(data.train)))
            random.Random(f"{self.settings.seed}:{epoch}").shuffle(order)  # noqa: S311 - a seeded order, not a secret
            batches.extend(pairs.batches(order, self.settings.batch_size))
        return batches

    def _start(self, data: TrainingData, steps: int) -> tuple[encoders.Session, Any, Any, Any]:
        import torch

        settings = self.settings
        session = encoders.load_session(
            self.snapshot, max_tokens=settings.max_tokens, seed=settings.seed
        )
        layer = torch.nn.Linear(session.dim, len(LABEL_ORDER))
        optimizer = encoders.adamw(
            session,
            learning_rate=settings.learning_rate,
            weight_decay=settings.weight_decay,
            extra=layer,
        )
        schedule = encoders.linear_schedule(
            optimizer, steps=steps, warmup_proportion=settings.warmup_proportion
        )
        return session, layer, optimizer, schedule

    def probe(self, data: TrainingData, steps: int = PROBE_STEPS) -> Probe:
        check_size(data)
        batches = self._batches(data)
        state = self._start(data, len(batches))
        ids = state[0].tokens.ids([example.text for example in data.train])
        timed = batches[: min(steps, len(batches))]
        started = time.perf_counter()
        for batch in timed:
            _step(state, ids, data.train, batch)
        elapsed = time.perf_counter() - started
        return Probe(
            steps=len(timed), seconds_per_step=elapsed / len(timed), planned_steps=len(batches)
        )

    def train(self, data: TrainingData) -> TrainedEncoder:
        check_size(data)
        batches = self._batches(data)
        state = self._start(data, len(batches))
        session, layer = state[0], state[1]
        ids = session.tokens.ids([example.text for example in data.train])
        started = time.perf_counter()
        losses = [_step(state, ids, data.train, batch) for batch in batches]
        weights = layer.weight.detach().tolist()
        bias = layer.bias.detach().tolist()
        head = Head(
            labels=LABEL_ORDER,
            coef=tuple(tuple(float(value) for value in row) for row in weights),
            intercept=tuple(float(value) for value in bias),
            max_tokens=session.max_tokens,
        )
        return TrainedEncoder(
            session=session,
            head=head,
            quantize=self.base.int8 and self.settings.quantize == "auto",
            figures={
                "items": len(data.train),
                "steps": len(batches),
                "loss_first": round(losses[0], 6),
                "loss_last": round(losses[-1], 6),
                "loss_mean_last_10": round(statistics.fmean(losses[-10:]), 6),
                "seconds": round(time.perf_counter() - started, 3),
            },
        )


def _step(
    state: tuple[encoders.Session, Any, Any, Any],
    ids: list[list[int]],
    examples: Sequence[Example],
    batch: Sequence[int],
) -> float:
    import torch

    session, layer, optimizer, schedule = state
    session.embedder.train()
    embeddings = session.embed_ids([ids[index] for index in batch])
    logits = layer(embeddings)
    targets = torch.tensor(
        [LABEL_ORDER.index(examples[index].label) for index in batch], dtype=torch.long
    )
    loss = torch.nn.functional.cross_entropy(logits, targets)
    loss.backward()
    optimizer.step()
    schedule.step()
    optimizer.zero_grad()
    return float(loss.item())
