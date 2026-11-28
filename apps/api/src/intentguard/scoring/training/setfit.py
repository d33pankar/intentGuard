"""The `setfit` rung (ADR-0031): the SetFit method (Tunstall et al., 2022) on this
project's own code, not the `setfit` package (its pair sampler ignores the seed, it
loads the encoder from `main` whatever revision it is given, and its exporter needs
skl2onnx; checked at slice 4.3's pre-flight).

1. Pairs: `num_iterations` positive and negative pairs per training item, sampled with
   the config's seed (`training.pairs`).
2. Contrastive tuning: the encoder (with its pooling) embeds both texts of each pair,
   and the loss is the mean squared error between their cosine similarity and the
   pair's target (1 for a positive, 0 for a negative), as sentence-transformers'
   `CosineSimilarityLoss` computes it; AdamW with a linear warmup and decay, in a plain
   torch loop on the CPU.
3. The head: a multinomial logistic regression (scikit-learn, lbfgs, the seed as its
   `random_state`) fitted on the tuned encoder's embeddings of the training texts,
   stored as numbers in `head.json`.

The probe runs its steps on a fresh copy of the encoder and throws it away, so a
probed configuration trains exactly as an unprobed one.
"""

from __future__ import annotations

import random
import statistics
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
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
from intentguard.scoring.training.data import TrainingData
from intentguard.scoring.training.encoder_model import TrainedEncoder
from intentguard.scoring.training.protocol import PROBE_STEPS, Probe
from intentguard.scoring.training.settings import SETFIT, SetFitSettings

WEIGHT_DECAY = 0.01  # sentence-transformers' default for AdamW


@dataclass
class _Run:
    """One seeded encoder with its optimizer, schedule and the training texts' ids."""

    session: encoders.Session
    optimizer: Any
    schedule: Any
    ids: list[list[int]]


class SetFitTrainer:
    rung = SETFIT
    family = onnx_classifier.FAMILY
    requires: tuple[str, ...] = ("torch", "transformers", "onnx")  # the train group

    def __init__(self, settings: SetFitSettings, *, download: bool = False) -> None:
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
        return None

    def sampled_pairs(self, data: TrainingData) -> list[pairs.Pair]:
        labels = [example.label for example in data.train]
        return pairs.sample_pairs(
            labels, num_iterations=self.settings.num_iterations, seed=self.settings.seed
        )

    def planned_steps(self, data: TrainingData) -> int:
        return pairs.planned_steps(
            len(self.sampled_pairs(data)),
            batch_size=self.settings.batch_size,
            epochs=self.settings.epochs,
        )

    def environment(self) -> Mapping[str, object]:
        return encoders.environment()

    def _start(self, data: TrainingData, steps: int) -> _Run:
        settings = self.settings
        session = encoders.load_session(
            self.snapshot, max_tokens=settings.max_tokens, seed=settings.seed
        )
        optimizer = encoders.adamw(
            session, learning_rate=settings.learning_rate, weight_decay=WEIGHT_DECAY
        )
        schedule = encoders.linear_schedule(
            optimizer, steps=steps, warmup_proportion=settings.warmup_proportion
        )
        ids = session.tokens.ids([example.text for example in data.train])
        return _Run(session, optimizer, schedule, ids)

    def _epochs(self, data: TrainingData) -> list[Sequence[pairs.Pair]]:
        """The batches of every epoch: the sampled order first, then a reshuffle per
        epoch from a generator seeded by the seed and the epoch."""
        sampled = self.sampled_pairs(data)
        batches: list[Sequence[pairs.Pair]] = []
        for epoch in range(self.settings.epochs):
            order = list(sampled)
            if epoch:
                random.Random(f"{self.settings.seed}:{epoch}").shuffle(order)  # noqa: S311 - a seeded order, not a secret
            batches.extend(pairs.batches(order, self.settings.batch_size))
        return batches

    def probe(self, data: TrainingData, steps: int = PROBE_STEPS) -> Probe:
        batches = self._epochs(data)
        run = self._start(data, len(batches))
        timed = batches[: min(steps, len(batches))]
        started = time.perf_counter()
        for batch in timed:
            _step(run, batch)
        elapsed = time.perf_counter() - started
        return Probe(
            steps=len(timed), seconds_per_step=elapsed / len(timed), planned_steps=len(batches)
        )

    def train(self, data: TrainingData) -> TrainedEncoder:
        batches = self._epochs(data)
        run = self._start(data, len(batches))
        started = time.perf_counter()
        losses = [_step(run, batch) for batch in batches]
        tuned = time.perf_counter() - started
        head = self._head(run.session, data)
        return TrainedEncoder(
            session=run.session,
            head=head,
            quantize=self.base.int8 and self.settings.quantize == "auto",
            figures={
                "items": len(data.train),
                "pairs": len(self.sampled_pairs(data)),
                "steps": len(batches),
                "loss_first": round(losses[0], 6),
                "loss_last": round(losses[-1], 6),
                "loss_mean_last_10": round(statistics.fmean(losses[-10:]), 6),
                "tuning_seconds": round(tuned, 3),
                "seconds": round(time.perf_counter() - started, 3),
            },
        )

    def _head(self, session: encoders.Session, data: TrainingData) -> Head:
        # Lazy import: scikit-learn fits here; the head is stored as numbers.
        from sklearn.linear_model import LogisticRegression

        embeddings = session.embeddings([example.text for example in data.train])
        labels = [example.label for example in data.train]
        classifier = LogisticRegression(
            C=self.settings.head_c,
            max_iter=self.settings.head_max_iter,
            random_state=self.settings.seed,
        ).fit(embeddings, labels)
        return Head(
            labels=tuple(str(label) for label in classifier.classes_),
            coef=tuple(tuple(float(value) for value in row) for row in classifier.coef_),
            intercept=tuple(float(value) for value in classifier.intercept_),
            max_tokens=session.max_tokens,
        )


def _step(run: _Run, batch: Sequence[pairs.Pair]) -> float:
    """One optimizer step on a batch of pairs: both sides embedded in one pass."""
    import torch

    run.session.embedder.train()
    firsts = [run.ids[pair.first] for pair in batch]
    seconds = [run.ids[pair.second] for pair in batch]
    embeddings = run.session.embed_ids(firsts + seconds)
    left, right = embeddings[: len(batch)], embeddings[len(batch) :]
    similarity = torch.nn.functional.cosine_similarity(left, right)
    targets = torch.tensor([pair.target for pair in batch], dtype=similarity.dtype)
    loss = torch.nn.functional.mse_loss(similarity, targets)
    loss.backward()
    run.optimizer.step()
    run.schedule.step()
    run.optimizer.zero_grad()
    return float(loss.item())
