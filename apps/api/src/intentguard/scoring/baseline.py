"""Baseline: TF-IDF + logistic regression on 22 synthetic lines (prototype port).

Trained deterministically on a tiny seed corpus covering clear interest and
clear rejection. It exists to make the system runnable and to anchor every
later comparison; its weaknesses (polite deflection) are documented and it is
never presented as production-grade.
"""

from __future__ import annotations

from typing import Any

from intentguard.domain.research import canonical_json, sha256_hex
from intentguard.domain.text import collapse_whitespace
from intentguard.scoring.protocol import ScoreResult

NAME = "baseline"
VERSION = "baseline-tfidf-lr-v1"
KIND = "sklearn"
LABEL = "Baseline (TF-IDF)"
DESCRIPTION = (
    "Fast deterministic TF-IDF + logistic regression on 22 synthetic lines. "
    "Best for quick scoring; struggles with polite deflection."
)

# label: 1 = interested, 0 = disengaged. Only CLEAR examples train the model.
CLEAR_CORPUS: tuple[tuple[str, int], ...] = (
    ("Yes, I'm interested. Please send me more details about the plan.", 1),
    ("That sounds good, let's schedule a follow-up call next week.", 1),
    ("Great, sign me up. What are the next steps?", 1),
    ("I love it, tell me more about the pricing options.", 1),
    ("Perfect, call me back tomorrow and we can discuss further.", 1),
    ("This looks useful, please send me the brochure and details.", 1),
    ("I'm interested in upgrading, what offers do you have for me?", 1),
    ("Yes please, I'd like to proceed with the application.", 1),
    ("Sounds perfect, let's go ahead with the subscription.", 1),
    ("Thank you, this is exactly what I was looking for.", 1),
    ("Yes, I'm very interested! Please sign me up today.", 1),
    ("Absolutely interested, send me the details right away.", 1),
    ("No thanks, I'm not interested in this product.", 0),
    ("Stop calling me, I already told you I'm not interested.", 0),
    ("Remove me from your list and do not contact me again.", 0),
    ("I already have a provider, please don't call again.", 0),
    ("This is a waste of time, cancel everything and don't call back.", 0),
    ("No need, I switched to another company last month.", 0),
    ("Put me on your do not call list right now.", 0),
    ("Unsubscribe me from all your calls and emails.", 0),
    ("Not interested at all, goodbye.", 0),
    ("No, definitely not interested, please hang up.", 0),
)

NGRAM_RANGE = (1, 2)
MIN_DF = 1
# High C: the tiny corpus must be separable; frozen since the prototype.
CLASSIFIER: dict[str, float | int] = {"C": 4.0, "max_iter": 1000, "random_state": 42}


def behaviour(prompt_style: str | None = None) -> dict[str, object]:
    """What defines this scorer's scores (ADR-0028): its training lines and its
    hyperparameters. It takes no prompt style."""
    return {
        "training_sha256": sha256_hex(canonical_json([list(line) for line in CLEAR_CORPUS])),
        "tfidf": {"ngram_range": list(NGRAM_RANGE), "min_df": MIN_DF},
        "classifier": dict(CLASSIFIER),
    }


# Held-out polite-deflection probes (never trained on); regression fixtures.
PROBE_CORPUS: tuple[str, ...] = (
    "Thank you for the information. I will contact you if I decide to proceed.",
    "Thanks, but not right now, I'm quite busy these days.",
    "We already have something similar, I'll let you know if anything changes.",
    "I'm not sure this is the right time, maybe later.",
    "Sounds okay but I need to think about it and discuss with family.",
    "Not now please, call me back sometime next quarter.",
    "I might be interested but the price seems too high right now.",
    "Thank you for calling, I'll think it over and get back to you.",
    "I'm happy with my current plan but keep me posted on new offers.",
    "Could you send the details? I'm not promising anything yet.",
    "It's interesting but I'm too busy to decide at the moment.",
    "Maybe later, I need to compare with other options first.",
)


class BaselineScorer:
    """Deterministic TF-IDF + logistic regression; weights are fitted on load."""

    name = NAME
    version = VERSION
    kind = KIND
    remote = False  # scores in this process: the text goes nowhere
    prompt_style: str | None = None

    def __init__(self) -> None:
        self._pipe: Any = None

    def load(self) -> None:
        if self._pipe is not None:
            return
        # scikit-learn is imported here, not at module import: the API process
        # lists scorers without paying for the dependency (ADR-0006).
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import Pipeline

        pipe = Pipeline(
            [
                ("tfidf", TfidfVectorizer(ngram_range=NGRAM_RANGE, min_df=MIN_DF)),
                ("clf", LogisticRegression(**CLASSIFIER)),
            ]
        )
        pipe.fit([t for t, _ in CLEAR_CORPUS], [y for _, y in CLEAR_CORPUS])
        self._pipe = pipe

    def score(self, text: str) -> ScoreResult:
        self.load()
        normalized = collapse_whitespace(text)
        p = float(self._pipe.predict_proba([normalized])[0][1])
        return ScoreResult(score=p, verdict=f"TF-IDF + logistic regression score {p:.2f}")
