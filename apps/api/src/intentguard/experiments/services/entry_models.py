"""The model an `eval` entry scores with (ADR-0028, ADR-0031): a built-in, named by its
name, or a registered trained model, named by its name and `version`.

A trained model is looked up among the run's owner's versions, then the project's
(`registered_version`): a project run names the project's alone, and a run of an
organization (`run_experiment --org`) its own or the project's, never another
organization's. It must be a bundle family this build scores, not disabled, and takes no
prompt style. Its scorer loads through the registry's verified path: the bundle is
fetched into the model cache and hashed against the row's checksum, and the registry
checks it again on the bytes it parses before the first use; the run's
`artifacts.bundle_sha256` is the hash of that verified file, never anything a config
says. The candidate's status does not matter: a candidate is measured before it is
promoted, and the run is the evidence a promotion names.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from intentguard.core.errors import InvalidInputError
from intentguard.experiments.configs import RunSpec
from intentguard.experiments.services.rules import ScorerIdentity
from intentguard.modelregistry import services as model_services
from intentguard.modelregistry.models import ModelStatus, ModelVersion
from intentguard.orgs.models import Organization
from intentguard.scoring import bundles, registry
from intentguard.scoring.protocol import Scorer


@dataclass(frozen=True, slots=True)
class EntryModel:
    identity: ScorerIdentity
    model: ModelVersion | None  # the registry row the run names
    # What defines a trained model's scores (its family and bundle); None for a
    # built-in, whose behaviour the registry knows by name.
    behaviour: Mapping[str, object] | None = None

    @property
    def trained(self) -> bool:
        return self.behaviour is not None


def entry_model(spec: RunSpec, owner: Organization | None, *, source: str) -> EntryModel:
    """The model `spec` names, checked before anything is scored."""
    if spec.model in registry.SPECS or spec.version is None:
        return _builtin(spec, source=source)
    model = model_services.registered_version(owner, spec.model, spec.version)
    if model is None:
        whose = "the project" if owner is None else f"{owner.slug} or the project"
        msg = f"{source}: {whose} has no model {spec.model} {spec.version}"
        raise InvalidInputError(msg)
    if model.family == model_services.LLM_FAMILY:
        msg = (
            f"{source}: {spec.model} {spec.version} is an LLM scorer; LLM scorers are not "
            "run by run_experiment yet; see ADR-0036"
        )
        raise InvalidInputError(msg)
    if model.family not in registry.BUNDLE_FAMILIES:
        msg = f"{source}: {spec.model} {spec.version} is not a model this build scores"
        raise InvalidInputError(msg)
    if model.status == ModelStatus.DISABLED:
        msg = f"{source}: {spec.model} {spec.version} is disabled"
        raise InvalidInputError(msg)
    if spec.prompt_style:
        msg = f"{source}: {spec.model} takes no prompt style"
        raise InvalidInputError(msg)
    return EntryModel(
        identity=ScorerIdentity(model.name, model.version, None),
        model=model,
        behaviour=registry.bundle_behaviour(model.family, model.artifact_sha256),
    )


def _builtin(spec: RunSpec, *, source: str) -> EntryModel:
    try:
        scorer_spec = registry.spec_for(spec.model)
        style = registry.resolve_prompt_style(scorer_spec, spec.prompt_style)
    except ValueError as exc:
        hint = "" if spec.model in registry.SPECS else " (name a trained model's version)"
        raise InvalidInputError(f"{source}: {exc}{hint}") from None
    if spec.version is not None and spec.version != scorer_spec.version:
        msg = f"{source}: {spec.model} is version {scorer_spec.version} in this build"
        raise InvalidInputError(msg)
    return EntryModel(
        identity=ScorerIdentity(scorer_spec.name, scorer_spec.version, style),
        model=model_services.registered_version(None, scorer_spec.name, scorer_spec.version),
    )


def verified_scorer(model: ModelVersion) -> tuple[Scorer, str]:
    """A trained model's scorer, and the SHA-256 of the bundle it loads: fetched into the
    cache (a download that hashes otherwise is refused), hashed again here, and verified
    by the registry on the bytes it parses."""
    path = model_services.fetch_bundle(model)
    with bundles.open_regular(path) as handle:
        sha256, _ = bundles.digest(handle)
    if sha256 != model.artifact_sha256:
        raise model_services.ArtifactMismatchError
    return registry.get_scorer(model_services.scorer_ref(model, None)), sha256
