"""The vocabulary of research runs (ADR-0028), shared by the database, the commands
and the scripts under `experiments/`.

A run has a kind (what it did) and a purpose (why). Selection runs choose a
configuration on train and val; the test split is read once per configuration by a
`final` run, and again only by `reproduction` runs that repeat it. Every hash a run
records is SHA-256 over canonical JSON, so two machines that see the same values
write the same digest.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from enum import StrEnum

TEST_SPLIT = "test"
SPLITS: tuple[str, ...] = ("train", "val", TEST_SPLIT)


class RunKind(StrEnum):
    EVAL = "eval"
    TRAIN = "train"
    CALIBRATE = "calibrate"
    THRESHOLD = "threshold"
    FUSION = "fusion"


class RunPurpose(StrEnum):
    SELECTION = "selection"
    FINAL = "final"
    REPRODUCTION = "reproduction"


# The purposes that may read the test split: its one first look, and the repeats of it.
TEST_PURPOSES: frozenset[str] = frozenset({RunPurpose.FINAL, RunPurpose.REPRODUCTION})
# The kinds of run a policy version may take its numbers from (ADR-0033): one that chose
# a threshold or band, and from 4.7 one that fitted a fusion.
POLICY_SOURCE_KINDS: frozenset[str] = frozenset({RunKind.THRESHOLD, RunKind.FUSION})


class SplitRefusedError(ValueError):
    """A reader was asked for the test split by a run that may not read it."""


def may_read(split: str, purpose: str) -> bool:
    """Whether a run with `purpose` may read `split`: train and val are open to every
    run, the test split only to a final run and its reproductions."""
    return split != TEST_SPLIT or purpose in TEST_PURPOSES


def check_read(split: str, purpose: str) -> None:
    if not may_read(split, purpose):
        msg = (
            f"The test split is read only by a final or a reproduction run, not by a "
            f"{purpose} run (ADR-0028)"
        )
        raise SplitRefusedError(msg)


def canonical_json(value: object) -> bytes:
    """`value` as JSON with sorted keys and no spaces, in UTF-8: equal values, equal bytes."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def text_sha256(text: str) -> str:
    """The hash of a transcript as ingest computes it (`Communication.text_sha256`), so a
    file item and a stored communication with the same text have the same hash."""
    return sha256_hex(text.encode("utf-8"))


def config_key(identity: Mapping[str, object]) -> str:
    """The digest of what identifies a configuration: the model, the pipeline and policy
    parameters, the dataset version. Callers leave the split, the purpose and the time
    out, so a configuration's val run and its test run share the key."""
    return sha256_hex(canonical_json(dict(identity)))


# The figures a model version keeps as its headline metrics (ADR-0030), from the run
# that measured it: the rest (confusion, rows, per scenario) stays with the run.
HEADLINE: tuple[str, ...] = (
    "n",
    "accuracy",
    "macro_f1",
    "false_stop_rate",
    "false_continue_rate",
    "review_rate",
    "intervals",
)


def headline_metrics(metrics: Mapping[str, object]) -> dict[str, object]:
    """A run's headline figures, with their intervals, out of its metrics."""
    return {key: metrics[key] for key in HEADLINE if key in metrics}
