"""Run configs (ADR-0028): a TOML file under `experiments/<name>/` says what a run
scores: the dataset version, the policy, and one entry per model, prompt style and
split, each with the figures it must reproduce when they are known.

The file is read with `tomllib` and validated by frozen Pydantic models that refuse
unknown keys, so a misspelt key fails instead of being ignored. A run row records
the file's path, the SHA-256 of its bytes and the config as parsed.
"""

from __future__ import annotations

import math
import tomllib
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from intentguard.domain.costs import Objective
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.guards import DEFAULT_GUARD_SET, GUARD_SETS, GuardSet, guard_set
from intentguard.domain.research import sha256_hex
from intentguard.scoring.thresholds import MAX_COST_RATIOS, MAX_REVIEW_COSTS

SLUG = r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$"
SEED_MAX = 2**32 - 1
EXPERIMENTS_FOLDER = "experiments"
RESULTS_FOLDER = "results"


class ConfigError(ValueError):
    """A config file that cannot be read or does not validate."""


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def check_guard_set_name(name: str) -> str:
    """A guard set that exists (ADR-0037). A config that names none reads the default, `v1`,
    so every key recorded before guard sets existed still holds."""
    if name not in GUARD_SETS:
        msg = f"guards is one of {', '.join(sorted(GUARD_SETS))}"
        raise ValueError(msg)
    return name


def parsed_config(config: BaseModel) -> dict[str, Any]:
    """A config as a run records it. `guards` is left out while it is the default: a run
    of a config that names none records the same config as before guard sets existed."""
    parsed = config.model_dump(mode="json")
    if parsed.get("guards") == DEFAULT_GUARD_SET:
        del parsed["guards"]
    return parsed


class DatasetRef(_Frozen):
    """The dataset version a config reads, and the folder it is registered from."""

    name: str = Field(pattern=SLUG, max_length=64)
    version: int = Field(ge=0)
    path: str = Field(min_length=1, max_length=255)  # relative to the repository root


class PolicyConfig(_Frozen):
    threshold: float = 0.5
    review_low: float = 0.4
    review_high: float = 0.6

    @model_validator(mode="after")
    def _ordered(self) -> PolicyConfig:
        self.params()  # 0 <= review_low <= threshold <= review_high <= 1
        return self

    def params(self) -> PolicyParams:
        return PolicyParams(
            threshold=self.threshold, review_low=self.review_low, review_high=self.review_high
        )


class Expectation(_Frozen):
    """Figures a run must reproduce: every one given is compared, any difference fails."""

    accuracy: float | None = None
    macro_f1: float | None = None
    false_stop: int | None = None
    false_continue: int | None = None
    review_rate: float | None = None


class RunSpec(_Frozen):
    model: str = Field(pattern=SLUG, max_length=64)
    prompt_style: str | None = Field(default=None, pattern=SLUG, max_length=32)
    split: Literal["train", "val", "test"]
    expect: Expectation | None = None
    # A `calibrate` entry's method, and the version of an organization's model it
    # calibrates (`run_experiment --org`; a built-in is named by its name alone). An
    # `eval` entry names a registered trained model by its name and `version` too: the
    # project's, or with `--org` the organization's (ADR-0031).
    method: Literal["isotonic", "platt"] | None = None
    version: str | None = Field(default=None, min_length=1, max_length=100)
    # A `threshold` val entry's source: the recorded val run of this model whose rows it
    # reads (ADR-0033). A test entry names none: it scores test with the frozen values.
    source_run: uuid.UUID | None = None
    # A `fusion` entry's scores pass through its model's calibration for the style (which
    # must exist); raw otherwise (slice 4.9).
    calibrated: bool = False


class CalibrationSettings(_Frozen):
    """How a `calibrate` config fits (ADR-0031): its folds for the out-of-fold figures,
    and the bins of its expected calibration error and reliability table."""

    folds: int = Field(default=5, ge=2, le=10)
    bins: int = Field(default=10, ge=2, le=50)


# The defaults of the product owner's question 9 (ADR-0033): `C_FS : C_FC` of 1, 2, 5 and
# 10 to 1, and review costs of 0.1, 0.2 and 0.5 for the three-way extension.
COST_RATIOS = (1.0, 2.0, 5.0, 10.0)
REVIEW_COSTS = (0.1, 0.2, 0.5)
MAX_COST = 1_000_000.0


def _finite(values: tuple[float, ...], *, low: float, strict: bool, what: str) -> None:
    for value in values:
        if not math.isfinite(value) or value > MAX_COST or value < low or (strict and value == low):
            bound = "over" if strict else "at least"
            msg = f"each {what} is a finite number {bound} {low} and at most {MAX_COST:g}"
            raise ValueError(msg)
    if len(set(values)) != len(values):
        msg = f"the {what}s are distinct"
        raise ValueError(msg)


class ThresholdSettings(_Frozen):
    """What a `threshold` config chooses (ADR-0033): per cost ratio `C_FS : C_FC` (`C_FC`
    = 1) the two-way threshold, and per review cost the three-way band, by each objective.
    An empty `review_costs` chooses no band."""

    cost_ratios: tuple[float, ...] = Field(
        default=COST_RATIOS, min_length=1, max_length=MAX_COST_RATIOS
    )
    review_costs: tuple[float, ...] = Field(default=REVIEW_COSTS, max_length=MAX_REVIEW_COSTS)
    objectives: tuple[Objective, ...] = Field(
        default=(Objective.EXPECTED_LOSS, Objective.ACCURACY), min_length=1, max_length=2
    )

    @model_validator(mode="after")
    def _bounded(self) -> ThresholdSettings:
        _finite(self.cost_ratios, low=0.0, strict=True, what="cost ratio")
        _finite(self.review_costs, low=0.0, strict=False, what="review cost")
        if len(set(self.objectives)) != len(self.objectives):
            msg = "the objectives are distinct"
            raise ValueError(msg)
        return self


class FusionSettings(_Frozen):
    """What a `fusion` config judges its choices by (slice 4.9): `C_FS : C_FC` (`C_FC` =
    1) and a review's cost, by default question 9's middle setting, 5 to 1 and 0.2. The
    weight grid and the regularization values are fixed (`scoring.fusion_runs`)."""

    cost_ratio: float = 5.0
    review_cost: float = 0.2

    @model_validator(mode="after")
    def _bounded(self) -> FusionSettings:
        _finite((self.cost_ratio,), low=0.0, strict=True, what="cost ratio")
        _finite((self.review_cost,), low=0.0, strict=False, what="review cost")
        return self


class RunConfig(_Frozen):
    name: str = Field(pattern=SLUG, max_length=120)
    # train arrives with 4.3; `calibrate` fits calibrations, `threshold` chooses
    # thresholds on a val run's rows (ADR-0033), `fusion` chooses how a case's channels
    # fuse (slice 4.9).
    kind: Literal["eval", "calibrate", "threshold", "fusion"] = "eval"
    description: str = ""
    # The bootstrap's, recorded in every run: 0 to 2^32 - 1 (slice 4.9), a seed every
    # generator takes.
    seed: int = Field(default=0, ge=0, le=SEED_MAX)
    # The guard set the entries are scored with (ADR-0037): `v1` (the default) or `v2`. It is
    # part of a run's keys through the set's own hash.
    guards: str = DEFAULT_GUARD_SET
    dataset: DatasetRef
    policy: PolicyConfig = PolicyConfig()
    runs: tuple[RunSpec, ...] = Field(min_length=1)
    calibration: CalibrationSettings | None = None  # a calibrate config's; defaults apply
    thresholds: ThresholdSettings | None = None  # a threshold config's; defaults apply
    fusion: FusionSettings | None = None  # a fusion config's; defaults apply

    _guards_exist = field_validator("guards")(check_guard_set_name)

    @property
    def guard_set(self) -> GuardSet:
        return guard_set(self.guards)

    @model_validator(mode="after")
    def _kind_fits_runs(self) -> RunConfig:
        for spec in self.runs:
            if self.kind == "calibrate" and (spec.method is None or spec.split == "test"):
                msg = "a calibrate entry names its method and fits on train or val, never test"
                raise ValueError(msg)
            if self.kind != "calibrate" and spec.method:
                msg = "only a calibrate entry names a method"
                raise ValueError(msg)
            if self.kind == "threshold":
                _threshold_entry(spec)
            elif spec.source_run is not None:
                msg = "only a threshold entry names a source run"
                raise ValueError(msg)
            if self.kind == "fusion":
                _fusion_entry(spec)
            elif spec.calibrated:
                msg = "only a fusion entry reads calibrated scores"
                raise ValueError(msg)
        if self.kind == "fusion" and len({_model_of(spec) for spec in self.runs}) != 1:
            msg = "a fusion config names one model: its val and test entries score with it"
            raise ValueError(msg)
        if self.kind != "fusion" and self.fusion is not None:
            msg = "only a fusion config takes [fusion] settings"
            raise ValueError(msg)
        if self.kind != "calibrate" and self.calibration is not None:
            msg = "only a calibrate config takes [calibration] settings"
            raise ValueError(msg)
        if self.kind != "threshold" and self.thresholds is not None:
            msg = "only a threshold config takes [thresholds] settings"
            raise ValueError(msg)
        return self

    @property
    def threshold_settings(self) -> ThresholdSettings:
        return self.thresholds or ThresholdSettings()

    @property
    def fusion_settings(self) -> FusionSettings:
        return self.fusion or FusionSettings()

    @model_validator(mode="after")
    def _distinct_runs(self) -> RunConfig:
        seen: set[tuple[str, str | None, str | None, str]] = set()
        for spec in self.runs:
            key = (spec.model, spec.version, spec.prompt_style, spec.split)
            if key in seen:
                msg = f"two runs of {spec.model}/{spec.prompt_style or '-'} on {spec.split}"
                raise ValueError(msg)
            seen.add(key)
        return self


def _threshold_entry(spec: RunSpec) -> None:
    """A threshold entry chooses on val, from the val run it names, and scores test with
    what that choice froze: it never reads train, and its test entry names no run."""
    if spec.split == "train":
        msg = "a threshold entry chooses on val and scores test, never train"
        raise ValueError(msg)
    if spec.split == "val" and spec.source_run is None:
        msg = "a threshold val entry names the val run it reads (source_run)"
        raise ValueError(msg)
    if spec.split == "test" and spec.source_run is not None:
        msg = "a threshold test entry scores test itself: it names no source run"
        raise ValueError(msg)


def _model_of(spec: RunSpec) -> tuple[str, str | None, str | None, bool]:
    return (spec.model, spec.version, spec.prompt_style, spec.calibrated)


def _fusion_entry(spec: RunSpec) -> None:
    """A fusion entry chooses on val (its selection reads train and val) and scores test
    with what that choice froze: it never names train, a source run or expected figures."""
    if spec.split == "train":
        msg = "a fusion entry chooses on val (fitting on train) and scores test, never train"
        raise ValueError(msg)
    if spec.expect is not None:
        msg = "a fusion entry's figures are its block's: it names no expected figures"
        raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class LoadedConfig:
    config: RunConfig
    path: str  # relative to the repository root, POSIX
    sha256: str  # of the file's bytes

    @property
    def parsed(self) -> dict[str, Any]:
        return parsed_config(self.config)

    @property
    def results_folder(self) -> str:
        """Where the runs' exports go: `results/` beside the config file."""
        return str(Path(self.path).parent / "results")


def parse_config(data: bytes, *, source: str) -> RunConfig:
    try:
        return RunConfig.model_validate(tomllib.loads(data.decode("utf-8")))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        msg = f"{source} is not a TOML file: {exc}"
        raise ConfigError(msg) from None
    except ValidationError as exc:
        msg = f"{source} does not validate: {exc}"
        raise ConfigError(msg) from None


def check_config_path(path: str) -> str:
    """A config's path as a run records it: relative to the repository, POSIX, a `.toml`
    file in a folder under `experiments/`, and never under a `results/` folder, where
    runs write. An import is held to it, so no recorded path leads out of the
    repository."""
    pure = PurePosixPath(path)
    if (
        pure.is_absolute()
        or "\\" in path
        or any(part in ("", ".", "..") for part in path.split("/"))
    ):
        msg = f"{path!r} is not a path inside the repository"
        raise ConfigError(msg)
    if pure.parts[:1] != (EXPERIMENTS_FOLDER,) or len(pure.parts) < 3 or pure.suffix != ".toml":
        msg = f"A config lives in a folder under {EXPERIMENTS_FOLDER}/, not at {path}"
        raise ConfigError(msg)
    if RESULTS_FOLDER in pure.parts[:-1]:
        msg = f"{path} is under a results/ folder, where runs write"
        raise ConfigError(msg)
    return path


def load_config(file: Path, *, repo_root: Path) -> LoadedConfig:
    """Read and validate a config file, which must live under `experiments/`."""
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
    return LoadedConfig(parse_config(data, source=path), path, sha256_hex(data))
