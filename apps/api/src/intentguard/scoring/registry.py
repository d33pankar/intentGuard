"""The scorers this build knows: the built-ins by name, and the families whose model
versions load from a bundle (ADR-0030). The database's `ModelVersion` rows say which
versions exist and which may decide; this module builds a scorer for one of them.
Weights load lazily, once per process, when the worker first needs a scorer.

`get_scorer` takes a `ScorerRef`: the version's name, version, family and prompt
style, and for a bundle family the folder holding its verified bundle and that
bundle's SHA-256. The built-ins are cached as before, one scorer per name and prompt
style. Bundle scorers are cached by version, prompt style and bundle in a pool
(`BundlePool`), at most `MAX_BUNDLE_SCORERS` each: the least recently used is dropped
first. The decision path loads into `DECISIONS`; shadow jobs (ADR-0032) into `SHADOWS`,
which has its own bound and its own load lock, so a shadowed candidate never evicts
the scorer a decision needs, nor makes a decision's load wait for its own.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from intentguard.scoring import baseline, bundles, onnx_classifier, tfidf, zeroshot
from intentguard.scoring.artifacts import HubArtifact
from intentguard.scoring.protocol import Scorer


class UnknownScorerError(ValueError):
    pass


class InvalidPromptStyleError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ScorerSpec:
    name: str
    version: str
    kind: str
    label: str
    description: str
    prompt_styles: tuple[str, ...]
    default_prompt_style: str | None
    build: Callable[[str | None], Scorer]
    # What defines its scores for a prompt style: its pinned weights, its training
    # data, its prompt. A run's config key records it (ADR-0028).
    behaviour: Callable[[str | None], Mapping[str, object]]
    # The pinned files the scorer downloads on first load; None when it needs none.
    artifact: HubArtifact | None = None


def _build_baseline(prompt_style: str | None) -> Scorer:
    return baseline.BaselineScorer()


def _build_zeroshot(prompt_style: str | None) -> Scorer:
    return zeroshot.ZeroShotScorer(prompt_style or zeroshot.DEFAULT_PROMPT_STYLE)


SPECS: dict[str, ScorerSpec] = {
    baseline.NAME: ScorerSpec(
        name=baseline.NAME,
        version=baseline.VERSION,
        kind=baseline.KIND,
        label=baseline.LABEL,
        description=baseline.DESCRIPTION,
        prompt_styles=(),
        default_prompt_style=None,
        build=_build_baseline,
        behaviour=baseline.behaviour,
    ),
    zeroshot.NAME: ScorerSpec(
        name=zeroshot.NAME,
        version=zeroshot.VERSION,
        kind=zeroshot.KIND,
        label=zeroshot.LABEL,
        description=zeroshot.DESCRIPTION,
        prompt_styles=tuple(zeroshot.PROMPT_STYLES),
        default_prompt_style=zeroshot.DEFAULT_PROMPT_STYLE,
        build=_build_zeroshot,
        behaviour=zeroshot.behaviour,
        artifact=zeroshot.ARTIFACT,
    ),
}

DEFAULT_SCORER = baseline.NAME

# Which code builds a model version's scorer (`ModelVersion.family`). The built-ins
# are this build's code; a bundle family loads the version's own bundle.
BUILTIN_FAMILIES = frozenset(SPECS)
# The bundle families this build can score.
BUNDLE_FAMILIES = frozenset({tfidf.FAMILY, onnx_classifier.FAMILY})
FAMILY_KINDS: Mapping[str, str] = {
    baseline.NAME: baseline.KIND,
    zeroshot.NAME: zeroshot.KIND,
    tfidf.FAMILY: tfidf.KIND,
    "onnx_classifier": "onnx",
    "llm": "llm",
}
MAX_BUNDLE_SCORERS = 4
BUNDLE_FILE = "bundle.zip"  # a cached bundle's file in its folder, named by its SHA-256


@dataclass(frozen=True, slots=True)
class ScorerRef:
    """Which scorer to build: a model version's name, version, family and prompt style,
    and for a bundle family the folder that holds its bundle and the bundle's SHA-256,
    which is verified before the first use."""

    name: str
    version: str
    family: str
    prompt_style: str | None = None
    bundle: Path | None = None
    sha256: str = ""
    # A family's own settings, as (name, value) pairs; `tfidf` takes none.
    options: tuple[tuple[str, str], ...] = ()

    @property
    def key(self) -> tuple[str, str, str, str | None, str]:
        return (self.family, self.name, self.version, self.prompt_style, self.sha256)


_instances: dict[tuple[str, str | None], Scorer] = {}
_load_lock = threading.Lock()  # one built-in load at a time: a warm-up thread and a job


class BundlePool:
    """Loaded bundle scorers, at most `limit`, the least recently used dropped first,
    with a load lock and an order lock of their own: one pool's loads never wait for
    another's, and filling one evicts nothing from another."""

    def __init__(self, name: str, limit: int = MAX_BUNDLE_SCORERS) -> None:
        self.name = name
        self.limit = limit
        self._scorers: OrderedDict[tuple[str, str, str, str | None, str], Scorer] = OrderedDict()
        self._load_lock = threading.Lock()  # one load at a time in this pool
        self._lru_lock = threading.Lock()  # the order, touched by every job

    def is_loaded(self, ref: ScorerRef) -> bool:
        with self._lru_lock:
            return ref.key in self._scorers

    def get(self, ref: ScorerRef) -> Scorer:
        with self._lru_lock:
            scorer = self._scorers.get(ref.key)
            if scorer is not None:
                self._scorers.move_to_end(ref.key)
                return scorer
        with self._load_lock:
            with self._lru_lock:
                scorer = self._scorers.get(ref.key)
            if scorer is None:
                scorer = _build_bundle_scorer(ref)
                scorer.load()
            with self._lru_lock:
                self._scorers[ref.key] = scorer
                self._scorers.move_to_end(ref.key)
                while len(self._scorers) > self.limit:
                    self._scorers.popitem(last=False)
        return scorer

    def forget(self) -> None:
        with self._lru_lock:
            self._scorers.clear()


DECISIONS = BundlePool("decisions")  # the scoring job's: what decides
SHADOWS = BundlePool("shadows")  # shadow jobs' (ADR-0032): never what decides


def spec_for(name: str) -> ScorerSpec:
    try:
        return SPECS[name]
    except KeyError as exc:
        available = ", ".join(sorted(SPECS))
        raise UnknownScorerError(f"Unknown model {name!r}. Available: {available}") from exc


def resolve_prompt_style(spec: ScorerSpec, prompt_style: str | None) -> str | None:
    """The style to use, or an error when the model does not accept the request."""
    return check_prompt_style(
        spec.name, spec.prompt_styles, spec.default_prompt_style, prompt_style
    )


def check_prompt_style(
    name: str, styles: tuple[str, ...], default: str | None, prompt_style: str | None
) -> str | None:
    """The style a model with `styles` uses for `prompt_style` (its default when none)."""
    if not prompt_style:
        return default or None
    if prompt_style not in styles:
        if not styles:
            raise InvalidPromptStyleError(f"Model {name!r} takes no prompt style")
        listed = ", ".join(styles)
        raise InvalidPromptStyleError(f"Unknown prompt style; one of: {listed}")
    return prompt_style


def behaviour(name: str, prompt_style: str | None) -> dict[str, object]:
    """What defines a built-in scorer's scores with `prompt_style` (its default when None)."""
    spec = spec_for(name)
    return dict(spec.behaviour(resolve_prompt_style(spec, prompt_style)))


def bundle_behaviour(family: str, sha256: str) -> dict[str, object]:
    """What defines a bundle model's scores: its family's code and its bundle's bytes."""
    return {"family": family, "artifact_sha256": sha256}


def cached(name: str) -> bool:
    """Whether the scorer's files are on local disk, so loading it downloads nothing."""
    artifact = spec_for(name).artifact
    return artifact is None or artifact.cached()


def builtin_ref(name: str, prompt_style: str | None = None) -> ScorerRef:
    spec = spec_for(name)
    return ScorerRef(
        name=spec.name,
        version=spec.version,
        family=spec.name,
        prompt_style=resolve_prompt_style(spec, prompt_style),
    )


def bundle_file(ref: ScorerRef) -> Path:
    if ref.bundle is None or not bundles.is_sha256(ref.sha256):
        msg = f"{ref.name} {ref.version}: a {ref.family} model loads from a verified bundle"
        raise UnknownScorerError(msg)
    return ref.bundle / BUNDLE_FILE


def get_scorer(
    ref: ScorerRef | str, prompt_style: str | None = None, *, pool: BundlePool = DECISIONS
) -> Scorer:
    """A loaded scorer for `ref`, or for the built-in named `ref` with `prompt_style`; a
    bundle's from `pool`. The built-ins are this build's code, one instance per process
    whichever path asks (warmed at start-up)."""
    if isinstance(ref, str):
        ref = builtin_ref(ref, prompt_style)
    if ref.family in BUILTIN_FAMILIES:
        return _builtin(ref)
    if ref.family in BUNDLE_FAMILIES:
        return pool.get(ref)
    raise UnknownScorerError(f"No scorer for the {ref.family!r} family in this build")


def is_loaded(ref: ScorerRef, *, pool: BundlePool = DECISIONS) -> bool:
    """Whether `get_scorer(ref, pool=pool)` would load nothing: a bundle need not be
    fetched."""
    if ref.family in BUILTIN_FAMILIES:
        return (ref.name, ref.prompt_style) in _instances
    return pool.is_loaded(ref)


def _builtin(ref: ScorerRef) -> Scorer:
    spec = spec_for(ref.name)
    style = resolve_prompt_style(spec, ref.prompt_style)
    key = (spec.name, style)
    scorer = _instances.get(key)
    if scorer is None:
        with _load_lock:
            scorer = _instances.get(key)
            if scorer is None:
                scorer = spec.build(style)
                scorer.load()
                _instances[key] = scorer
    return scorer


def _build_bundle_scorer(ref: ScorerRef) -> Scorer:
    if ref.prompt_style:
        raise InvalidPromptStyleError(f"Model {ref.name!r} takes no prompt style")
    path = bundle_file(ref)

    def members(names: tuple[str, ...]) -> dict[str, bytes]:
        # The bundle's SHA-256 is verified on the file this read parses (ADR-0030), opened
        # only as a regular file: never through a link, never blocking on a pipe; and it
        # is a bundle of the family the version was registered with.
        with bundles.open_regular(path) as handle:
            bundle = bundles.open_bundle(handle, expected_sha256=ref.sha256)
            if bundle.manifest.family != ref.family:
                msg = f"the bundle is a {bundle.manifest.family} bundle, not {ref.family}"
                raise bundles.BundleError(msg)
            return {name: bundle.read(name) for name in names}

    if ref.family == onnx_classifier.FAMILY:
        return onnx_classifier.OnnxClassifierScorer(
            name=ref.name, version=ref.version, read=lambda: members(onnx_classifier.MEMBERS)
        )
    return tfidf.TfidfScorer(
        name=ref.name, version=ref.version, read=lambda: members((tfidf.MEMBER,))[tfidf.MEMBER]
    )


def forget_bundle_scorers() -> None:
    """Drop every loaded bundle scorer, in every pool (tests; an operator's reload)."""
    for pool in (DECISIONS, SHADOWS):
        pool.forget()


def warm(names: tuple[str, ...] | None = None) -> dict[str, str | None]:
    """Load the given built-in scorers (all by default) so a worker never pays
    first-request latency. Returns the error per scorer, None when it loaded."""
    outcome: dict[str, str | None] = {}
    for name in names or tuple(SPECS):
        try:
            get_scorer(name)
            outcome[name] = None
        except Exception as exc:
            outcome[name] = f"{type(exc).__name__}: {exc}"
    return outcome
