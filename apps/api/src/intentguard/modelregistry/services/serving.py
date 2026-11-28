"""The model a scoring job uses (ADR-0030): the version settled at ingest, loaded only
when the text needs it, and held while the job writes what it decided.

- A communication names the version ingest settled (`requested_model_version`). The
  job scores with exactly that version: when it is no longer active (demoted or
  disabled since), the model path fails with `ModelVersionInactiveError`, a fixed
  message, and never falls back to another version of the name. Communications
  ingested before slice 4.2 name none and resolve their model's name as before.
- The scorer is lazy (`job_scorer`): the guards decide an opt-out and a bare reply
  without it (ADR-0012), so a model that cannot be loaded (a bundle gone or broken, a
  built-in's files that cannot be fetched or opened), or a version no longer active,
  fails only text the model must judge, with a fixed message; the cause is logged by
  its type.
- `hold_active` holds the version in the job's write transaction and refuses one no
  longer active: a demotion either waits for the job to commit or commits first and
  fails the job. Every writer of a version joins one fair queue first, the version's
  transaction-level advisory lock (`queue_for_version`): decisions and policy versions
  share it, so they never wait for each other, and a status change takes it
  exclusive, so it waits for those that hold it and every later one waits for it. The
  row locks after it (`FOR SHARE`, `FOR NO KEY UPDATE`) hold against writers that go
  around the services.
- A pinned version is the communication's organization's or the project's; any other
  fails the job before anything is scored (`ModelVersionNotVisibleError`), so no row
  of the organization names another's model.
- A shadow job (ADR-0032) scores with a version by its id, a candidate or an active
  one, never through `resolve_model` (`shadow_scorer`): loading refuses a version
  disabled since (`ModelVersionDisabledError`) and verifies a bundle as every first use
  does. It takes no turn in the version's queue and holds nothing: a status change
  while it scores may let one shadow row through, and no decision ever reads one.
- An `llm` version (ADR-0036) is remote: its scorer is built by the factory the
  communications slice connects at start-up (`connect_remote_scorer`), whose call is
  the one way out to a provider. The call runs while the job holds nothing: `assess`
  runs before the scoring job's write transaction, and `hold_active` then re-checks the
  version under its turn, so a demotion or a disable never waits for a provider, and a
  version disabled during the call fails the job (`ModelVersionInactiveError`). An
  LLM's errors go up as they are (`LlmCallError`), each with its fixed code.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Final

import structlog
from django.db import connection

from intentguard.core.db import transaction_lock
from intentguard.modelregistry.models import ModelStatus, ModelVersion
from intentguard.modelregistry.services.artifacts import (
    ArtifactMismatchError,
    ModelUnavailableError,
    scorer_for,
)
from intentguard.scoring import registry
from intentguard.scoring.bundles import BundleError
from intentguard.scoring.llm.errors import LlmCallError
from intentguard.scoring.protocol import (
    NonFiniteScoreError,
    Scorer,
    ScorerError,
    ScoreResult,
    ScorerUnavailableError,
    is_runtime_panic,
)

log = structlog.get_logger(__name__)

# The version's status, its row held until the transaction ends (Django's ORM has no
# FOR SHARE). One parameter, never interpolated.
SHARE_LOCK = "SELECT status FROM modelregistry_modelversion WHERE id = %s FOR SHARE"
LLM_FAMILY: Final = "llm"
SCORING: Final = "scoring"
SHADOW: Final = "shadow"

# Builds a remote version's scorer: the version, the call's purpose (`scoring`,
# `shadow`) and the communication it scores.
type RemoteScorerFactory = Callable[[ModelVersion, str, uuid.UUID | None], Scorer]
_remote_factory: list[RemoteScorerFactory] = []


def connect_remote_scorer(factory: RemoteScorerFactory) -> None:
    """The communications slice's builder of LLM scorers (`communications.apps`): this
    slice sits below the one that records calls, so it is handed the builder."""
    _remote_factory[:] = [factory]


class ModelVersionInactiveError(ScorerUnavailableError):
    """The version settled at ingest is no longer active."""

    title = "The model version chosen at ingest is no longer active"

    def __init__(self) -> None:
        super().__init__(self.title)


class ModelFailedOnTextError(ScorerUnavailableError):
    """The model failed on this text (its runtime refused it, ADR-0031). To the guards it
    is unavailable, so an opt-out is still decided at the cap; any other text fails, as
    before. A research run scores with the model itself and fails on it."""

    title = ScorerError.title

    def __init__(self) -> None:
        super().__init__(self.title)


class ModelVersionDisabledError(ScorerUnavailableError):
    """A shadowed version that an operator disabled: its shadow jobs score nothing."""

    title = "The shadowed model version is disabled"

    def __init__(self) -> None:
        super().__init__(self.title)


class ModelVersionNotVisibleError(ScorerUnavailableError):
    """The version a communication names is neither its organization's nor the
    project's: only ingest writes the pin, so another writer put it there."""

    title = "The model version chosen at ingest is not one the organization may use"

    def __init__(self) -> None:
        super().__init__(self.title)


def version_lock_name(model_id: uuid.UUID) -> str:
    """The name of a version's advisory lock (`core.db.lock_key` makes it the key): the
    one place it is derived."""
    return f"modelregistry.version:{model_id}"


def queue_for_version(model_id: uuid.UUID, *, exclusive: bool) -> None:
    """Wait for the version's turn, then hold it until the transaction ends: exclusive
    for a status change, shared for a policy version or a decision. Inside a
    transaction only (`core.db.transaction_lock` refuses otherwise)."""
    transaction_lock(version_lock_name(model_id), shared=not exclusive)


def share_lock_status(model_id: uuid.UUID) -> str | None:
    """The version's status, read after its shared turn in the queue and under a `FOR
    SHARE` row lock, both held until the transaction ends; None when there is no such
    row. Inside a transaction only: outside one both locks would end with their
    statements, holding nothing."""
    queue_for_version(model_id, exclusive=False)
    with connection.cursor() as cursor:
        cursor.execute(SHARE_LOCK, [model_id])
        row = cursor.fetchone()
    return None if row is None else str(row[0])


def _is_active(model: ModelVersion) -> bool:
    return ModelVersion.objects.filter(pk=model.pk, status=ModelStatus.ACTIVE).exists()


def _is_disabled(model: ModelVersion) -> bool:
    return ModelVersion.objects.filter(pk=model.pk, status=ModelStatus.DISABLED).exists()


def hold_active(model: ModelVersion) -> None:
    """Hold `model` active until the caller's transaction commits, or refuse."""
    if share_lock_status(model.pk) != ModelStatus.ACTIVE:
        raise ModelVersionInactiveError


class JobScorer:
    """A scorer for one job: the version's identity at once, its weights only when a
    text needs the model. Loading checks, when the version was settled at ingest, that
    it is still active, and turns a model that cannot be loaded into
    `ModelUnavailableError`. A database error is not the model's: it goes up as it
    is, so the job's retry and its logging treat it as one."""

    purpose = SCORING

    def __init__(
        self,
        model: ModelVersion,
        prompt_style: str | None,
        *,
        pinned: bool,
        communication_id: uuid.UUID | None = None,
    ) -> None:
        self.model = model
        self.remote = model.family == LLM_FAMILY
        self._communication_id = communication_id
        self.name = model.name
        self.version = (
            registry.spec_for(model.name).version
            if model.family in registry.BUILTIN_FAMILIES
            else model.version
        )
        self.kind = model.kind
        self.prompt_style = (
            registry.builtin_ref(model.name, prompt_style).prompt_style
            if model.family in registry.BUILTIN_FAMILIES
            else None
        )
        self._requested_style = prompt_style
        self._pinned = pinned
        self._loaded: Scorer | None = None

    def _scorer(self) -> Scorer:
        """The loaded scorer, from the decision path's bundle pool; a remote version's
        from the connected factory."""
        if self.remote:
            return self._remote()
        return scorer_for(self.model, self._requested_style)

    def _remote(self) -> Scorer:
        if not _remote_factory:
            raise ModelUnavailableError
        return _remote_factory[0](self.model, self.purpose, self._communication_id)

    def check_usable(self) -> None:
        """Refuse a version settled at ingest that is no longer active."""
        if self._pinned and not _is_active(self.model):
            raise ModelVersionInactiveError

    def load(self) -> None:
        if self._loaded is not None:
            return
        self.check_usable()
        try:
            self._loaded = self._scorer()
        except ScorerError:
            raise
        except (
            ArtifactMismatchError,
            BundleError,
            registry.UnknownScorerError,
            OSError,  # a file or a download that failed
            RuntimeError,  # a runtime that could not open the model's files
        ) as exc:
            log.warning(
                "model_load_failed",
                model_version_id=str(self.model.pk),
                error_type=type(exc).__name__,
            )
            raise ModelUnavailableError from None
        except BaseException as exc:
            # A runtime's panic is the model's; a database error, the interpreter's exits
            # and every other BaseException go up as they are.
            if not is_runtime_panic(exc):
                raise
            log.warning(
                "model_load_failed",
                model_version_id=str(self.model.pk),
                error_type=type(exc).__name__,
            )
            raise ModelUnavailableError from None

    def score(self, text: str) -> ScoreResult:
        self.load()
        assert self._loaded is not None  # noqa: S101 - established by load()
        try:
            return self._loaded.score(text)
        except ScorerUnavailableError, NonFiniteScoreError, LlmCallError:
            raise
        except BaseException as exc:
            if not isinstance(exc, ScorerError) and not is_runtime_panic(exc):
                raise
            # By type only: a runtime's message may quote the text it failed on, so it is
            # neither logged nor chained (ADR-0015).
            log.warning(
                "model_failed_on_text",
                model_version_id=str(self.model.pk),
                error_type=type(exc).__name__,
            )
            raise ModelFailedOnTextError from None


def job_scorer(
    model: ModelVersion,
    prompt_style: str | None,
    *,
    pinned: bool,
    org_id: uuid.UUID,
    communication_id: uuid.UUID | None = None,
) -> JobScorer:
    """The scorer of a job of organization `org_id` that scores with `model` (for
    `communication_id`, which a remote version's calls name): refused at once
    (`ModelVersionNotVisibleError`) unless the version is the organization's or the
    project's, before a guard could record it on the organization's rows."""
    if model.org_id not in (None, org_id):
        raise ModelVersionNotVisibleError
    return JobScorer(model, prompt_style, pinned=pinned, communication_id=communication_id)


class ShadowScorer(JobScorer):
    """A shadow job's scorer (ADR-0032): the version by its id, a candidate or an active
    one, loaded into the shadows' own bundle pool; loading refuses it once disabled, and
    fails as a job's scorer fails otherwise (a bundle verified before its first use, a
    runtime's failure by its type alone)."""

    purpose = SHADOW

    def __init__(
        self,
        model: ModelVersion,
        prompt_style: str | None,
        *,
        communication_id: uuid.UUID | None = None,
        purpose: str = SHADOW,
    ) -> None:
        super().__init__(model, prompt_style, pinned=False, communication_id=communication_id)
        self.purpose = purpose  # a backfill's calls say so (slice 4.11)

    def check_usable(self) -> None:
        if _is_disabled(self.model):
            raise ModelVersionDisabledError

    def _scorer(self) -> Scorer:
        """The loaded scorer, from the shadows' own bundle pool: a shadowed candidate never
        evicts a deciding model's scorer, nor holds the lock its load takes."""
        if self.remote:
            return self._remote()
        return scorer_for(self.model, self._requested_style, pool=registry.SHADOWS)


def shadow_scorer(
    model: ModelVersion,
    prompt_style: str | None,
    *,
    org_id: uuid.UUID,
    communication_id: uuid.UUID | None = None,
    purpose: str = SHADOW,
) -> ShadowScorer:
    """The scorer of a shadow job of organization `org_id`: refused at once unless the
    version is the organization's or the project's (`ModelVersionNotVisibleError`) and
    not disabled (`ModelVersionDisabledError`), before a guard could record it."""
    if model.org_id not in (None, org_id):
        raise ModelVersionNotVisibleError
    if model.status == ModelStatus.DISABLED:
        raise ModelVersionDisabledError
    return ShadowScorer(model, prompt_style, communication_id=communication_id, purpose=purpose)
