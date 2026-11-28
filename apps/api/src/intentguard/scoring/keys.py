"""A configuration's keys (ADR-0028), pure, so the commands (`experiments.services.
run_keys`) and the scripts under `experiments/` compute the same digests.

`method` hashes what defines the scores: the kind, the model's name, version, prompt
style and behaviour, the pipeline's guards (the guard set's own hash, ADR-0037) and the
policy. `config` adds the dataset
version: its name, number and content hash. Neither holds a row id, a split, a
purpose or a time, so a configuration's val run and its test run share both.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict

from intentguard.domain.decisions import PolicyParams
from intentguard.domain.guards import V1, GuardSet
from intentguard.domain.research import config_key
from intentguard.scoring import pipeline


def method_identity(
    *,
    kind: str,
    name: str,
    version: str,
    prompt_style: str | None,
    behaviour: Mapping[str, object],
    params: PolicyParams,
    guards: GuardSet = V1,
) -> dict[str, object]:
    return {
        "kind": kind,
        "model": {
            "name": name,
            "version": version,
            "prompt_style": prompt_style,
            "behaviour": dict(behaviour),
        },
        "pipeline": pipeline.parameters(guards),
        "policy": asdict(params),
    }


def keys_of(
    method: Mapping[str, object], *, dataset: str, version: int, content_sha256: str
) -> tuple[str, str]:
    """`(config_key, method_key)` of a method on a dataset version."""
    data = {"dataset": dataset, "version": version, "content_sha256": content_sha256}
    return config_key({**method, "data": data}), config_key(method)
