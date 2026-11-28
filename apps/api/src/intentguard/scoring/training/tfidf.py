"""The `tfidf` rung (ADR-0031): TF-IDF and a multinomial logistic regression over the
three labels, fitted with scikit-learn (imported lazily) and stored as numbers in
`tfidf.json`, which the worker scores in plain Python (`scoring.tfidf`, ADR-0030).

There are no optimizer steps to probe: one fit takes seconds, so the probe times one
fit and the plan is one step. The fit is deterministic: lbfgs with a fixed
`random_state`, the config's seed.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

from intentguard.domain.decisions import PolicyParams
from intentguard.scoring import tfidf
from intentguard.scoring.protocol import Scorer
from intentguard.scoring.training.data import TrainingData
from intentguard.scoring.training.protocol import PROBE_STEPS, Export, Probe
from intentguard.scoring.training.settings import TFIDF, TfidfSettings

DIGITS = 9  # numbers rounded, so that another machine's last bits write the same file


def compact_json(document: object) -> bytes:
    """A model's numbers, one line, sorted keys."""
    return (
        json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


@dataclass(frozen=True, slots=True)
class TrainedTfidf:
    document: Mapping[str, object]
    seconds: float
    items: int
    family: str = tfidf.FAMILY
    base_model: str = ""

    @property
    def member(self) -> bytes:
        return compact_json(self.document)

    def details(self) -> Mapping[str, object]:
        terms = self.document.get("terms")
        return {
            "items": self.items,
            "features": len(terms) if isinstance(terms, list) else 0,
            "seconds": round(self.seconds, 3),
        }

    def scorer(self, *, name: str, version: str) -> Scorer:
        member = self.member
        return tfidf.TfidfScorer(name=name, version=version, read=lambda: member)

    def export(self, workdir: Path, data: TrainingData, params: PolicyParams) -> Export:
        # The scorer reads these very bytes in process and in the worker: nothing to
        # compare beyond the parser's checks, which the bundle's registration runs.
        tfidf.parse(self.member)
        return Export(members={tfidf.MEMBER: self.member}, checks={"parity": "identical bytes"})


class TfidfTrainer:
    rung = TFIDF
    family = tfidf.FAMILY
    requires: tuple[str, ...] = ("sklearn",)

    def __init__(self, settings: TfidfSettings) -> None:
        self.settings = settings

    def check_ready(self) -> None:
        return None

    def check_data(self, data: TrainingData) -> None:
        return None

    def planned_steps(self, data: TrainingData) -> int:
        return 1

    def probe(self, data: TrainingData, steps: int = PROBE_STEPS) -> Probe:
        started = time.perf_counter()
        self._fit(data)
        return Probe(steps=1, seconds_per_step=time.perf_counter() - started, planned_steps=1)

    def train(self, data: TrainingData) -> TrainedTfidf:
        started = time.perf_counter()
        document = self._fit(data)
        return TrainedTfidf(document, time.perf_counter() - started, len(data.train))

    def environment(self) -> Mapping[str, object]:
        return {"device": "cpu", "packages": {"scikit-learn": metadata.version("scikit-learn")}}

    def _fit(self, data: TrainingData) -> dict[str, object]:
        # Lazy import: scikit-learn trains here and nowhere else in the API's code.
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.linear_model import LogisticRegression

        settings = self.settings
        texts = [tfidf.prepare(example.text) for example in data.train]
        labels = [example.label for example in data.train]
        options: dict[str, object] = {
            "token_pattern": tfidf.WORD_PATTERN,
            "lowercase": True,
            "ngram_range": (1, settings.ngram_max),
            "sublinear_tf": settings.sublinear_tf,
            "norm": "l2",
        }
        vectorizer = TfidfVectorizer(
            min_df=settings.min_df, max_features=tfidf.MAX_FEATURES, **options
        )
        names = vectorizer.fit(texts).get_feature_names_out()
        kept = [str(term) for term in names if len(term) <= tfidf.MAX_TERM_CHARS]
        if len(kept) < len(names):
            # A term the worker's file may not hold (ADR-0030) is dropped before the fit,
            # so the model stored is the model trained.
            vectorizer = TfidfVectorizer(vocabulary=kept, **options)
        matrix = vectorizer.fit_transform(texts)
        classifier = LogisticRegression(
            C=settings.c, max_iter=settings.max_iter, random_state=settings.seed
        ).fit(matrix, labels)
        terms = [str(term) for term in vectorizer.get_feature_names_out()]
        return tfidf.document_of(
            labels=[str(label) for label in classifier.classes_],
            terms=terms,
            idf=[round(float(value), DIGITS) for value in vectorizer.idf_],
            coef=[[round(float(value), DIGITS) for value in row] for row in classifier.coef_],
            intercept=[round(float(value), DIGITS) for value in classifier.intercept_],
            lowercase=True,
            ngram_range=(1, settings.ngram_max),
            sublinear_tf=settings.sublinear_tf,
            norm="l2",
        )
