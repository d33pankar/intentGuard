"""LLM scorers as model versions (ADR-0036).

An LLM scorer is a model version of family `llm`, owned by the organization, made from
one of its active provider credentials (the endpoint, the provider's model id and the
key) and the prompt this build has (`config.prompt_version`), and born a `candidate`: it
never decides until it is shadowed, measured and promoted like any model. Registering
one needs an owner's consent for the credential's host (409 `consent_missing`); so does
naming one in a policy version or a shadow rule, and ingest settling one for a
communication (`check_llm_consent`).
"""

from __future__ import annotations

import uuid

from django.db import IntegrityError, transaction

from intentguard.audit.services import record
from intentguard.core.db import violated_constraint
from intentguard.core.errors import FieldError, InvalidInputError, NotFoundError
from intentguard.domain.audit import AuditAction
from intentguard.domain.auth import Permission
from intentguard.modelregistry.models import ModelStatus, ModelVersion
from intentguard.modelregistry.services.candidates import (
    DESCRIPTION_MAX,
    LABEL_MAX,
    TAKEN,
    ModelVersionTakenError,
    checked_name,
    checked_text,
    checked_version,
)
from intentguard.modelregistry.services.serving import LLM_FAMILY
from intentguard.orgs import selectors as org_selectors
from intentguard.orgs.context import audit_actor
from intentguard.orgs.models import Membership, ProviderCredential
from intentguard.orgs.services import CredentialRevokedError, check_consent, require
from intentguard.scoring.llm.prompt import PROMPT_VERSION
from intentguard.scoring.llm.scorer import KIND


def register_llm_scorer(
    *,
    actor: Membership,
    credential_id: uuid.UUID,
    name: str,
    version: str,
    label: str = "",
    description: str = "",
) -> ModelVersion:
    """The organization's new `llm` candidate from its credential, with its
    `model.registered` event (ids, the family, the provider and the host)."""
    require(actor, Permission.RESEARCH_MANAGE)
    checked = checked_name(name)
    checked_v = checked_version(version)
    shown = checked_text(label or name, field="label", limit=LABEL_MAX)
    about = checked_text(description, field="description", limit=DESCRIPTION_MAX)
    credential = org_selectors.credential_of(actor.org, credential_id)
    if credential is None:
        raise InvalidInputError(
            "Not a credential of this organization",
            fields=[FieldError("credential_id", "is not one of the organization's")],
        )
    if not credential.is_active:
        raise CredentialRevokedError("The credential is revoked: add another one")
    check_consent(actor.org_id, credential.host)
    try:
        with transaction.atomic():
            model = ModelVersion.objects.create(
                org=actor.org,
                name=checked,
                version=checked_v,
                kind=KIND,
                family=LLM_FAMILY,
                label=shown,
                description=about,
                prompt_styles=[],
                default_prompt_style="",
                config={
                    "prompt_version": PROMPT_VERSION,
                    "provider": credential.provider,
                    "host": credential.host,
                    "model": credential.model,
                },
                status=ModelStatus.CANDIDATE,
                created_by=actor.user,
                credential=credential,
            )
            record(
                org=actor.org,
                actor=audit_actor(actor),
                action=AuditAction.MODEL_REGISTERED,
                subject_type="model_version",
                subject_id=model.pk,
                subject_label=f"{checked} {checked_v}"[:120],
                context={
                    "family": LLM_FAMILY,
                    "credential_id": str(credential.pk),
                    "provider": credential.provider,
                    "host": credential.host,
                },
            )
    except IntegrityError as exc:
        if violated_constraint(exc) != TAKEN:
            raise
        raise ModelVersionTakenError(
            f"The organization already has {checked} {checked_v}"
        ) from None
    return model


def credential_of_model(model: ModelVersion) -> ProviderCredential:
    """An `llm` version's credential, read afresh."""
    if model.credential_id is None:
        raise NotFoundError("The model version has no credential")
    credential = org_selectors.credential_by_id(model.credential_id)
    if credential is None:  # pragma: no cover - PROTECT keeps it
        raise NotFoundError("The model version's credential is gone")
    return credential


def check_llm_consent(model: ModelVersion | None) -> None:
    """For an `llm` version, 409 `consent_missing` unless an owner's consent for its
    credential's host stands; nothing for any other model."""
    if model is None or model.family != LLM_FAMILY or model.org_id is None:
        return
    check_consent(model.org_id, credential_of_model(model).host)
