"""Train configs (ADR-0031): a TOML file under `experiments/<name>/` that `manage.py
train` turns into a `train` run, and with `--register` into a candidate model.

    name = "h1-setfit-minilm"
    kind = "train"
    seed = 0                     # the bootstrap's, as in every run

    [dataset]                    # the dataset version, read through its registered files
    name = "wts-synthetic"
    version = 1
    path = "datasets/synthetic"

    [model]                      # the name and version the run and the candidate carry
    name = "wts-setfit-minilm"
    version = "s0-i20"

    [train]                      # the rung and its settings (`scoring.training.settings`)
    rung = "setfit"
    base_model = "all-minilm-l6-v2"
    num_iterations = 20
    seed = 0

`[policy]` is the band the val run labels with, as in an `eval` config. The file is
validated by frozen models that refuse unknown keys, and a run records its path, the
SHA-256 of its bytes and the config as parsed. It lives apart from `configs.py`, whose
`eval` and `calibrate` configs list runs: a train config trains one model.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from intentguard.domain.guards import DEFAULT_GUARD_SET, GuardSet, guard_set
from intentguard.domain.research import sha256_hex
from intentguard.experiments.configs import (
    SLUG,
    ConfigError,
    DatasetRef,
    PolicyConfig,
    check_config_path,
    check_guard_set_name,
    parsed_config,
)
from intentguard.scoring import registry
from intentguard.scoring.training import TrainSettings

# As a registered model's name and version are checked (`modelregistry.services.candidates`).
MODEL_NAME = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
MODEL_VERSION = r"^[A-Za-z0-9][A-Za-z0-9._+-]*$"


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ModelRef(_Frozen):
    name: str = Field(pattern=MODEL_NAME, max_length=64)
    version: str = Field(pattern=MODEL_VERSION, max_length=100)
    label: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=2000)

    @field_validator("name")
    @classmethod
    def _not_a_builtin(cls, name: str) -> str:
        if name in registry.SPECS:
            msg = "a trained model may not take a built-in model's name"
            raise ValueError(msg)
        return name


class TrainConfig(_Frozen):
    name: str = Field(pattern=SLUG, max_length=120)
    kind: Literal["train"]
    description: str = ""
    seed: int = Field(default=0, ge=0)  # the bootstrap's, recorded in every run
    # The guard set that leaves out the train items a guard decides and scores val (ADR-0037).
    guards: str = DEFAULT_GUARD_SET
    dataset: DatasetRef
    policy: PolicyConfig = PolicyConfig()
    model: ModelRef
    train: TrainSettings

    _guards_exist = field_validator("guards")(check_guard_set_name)

    @property
    def guard_set(self) -> GuardSet:
        return guard_set(self.guards)


@dataclass(frozen=True, slots=True)
class LoadedTrainConfig:
    config: TrainConfig
    path: str  # relative to the repository root, POSIX
    sha256: str  # of the file's bytes

    @property
    def parsed(self) -> dict[str, Any]:
        return parsed_config(self.config)


def parse_train_config(data: bytes, *, source: str) -> TrainConfig:
    try:
        return TrainConfig.model_validate(tomllib.loads(data.decode("utf-8")))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        msg = f"{source} is not a TOML file: {exc}"
        raise ConfigError(msg) from None
    except ValidationError as exc:
        msg = f"{source} does not validate as a train config: {exc}"
        raise ConfigError(msg) from None


def load_train_config(file: Path, *, repo_root: Path) -> LoadedTrainConfig:
    """Read and validate a train config, which must live in a folder under
    `experiments/`, as every config does."""
    try:
        relative = file.resolve().relative_to(repo_root.resolve())
    except ValueError:
        msg = f"{file} is not inside the repository"
        raise ConfigError(msg) from None
    path = check_config_path(relative.as_posix())
    try:
        data = file.read_bytes()
    except OSError as exc:
        msg = f"{path} cannot be read ({type(exc).__name__})"
        raise ConfigError(msg) from None
    return LoadedTrainConfig(parse_train_config(data, source=path), path, sha256_hex(data))
