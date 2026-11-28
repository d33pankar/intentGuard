"""Append-only history (ADR-0008, ADR-0014).

Every table with an append-only trigger refuses UPDATE and DELETE in the
database. Every foreign key from those tables is PROTECT, so deleting the
parent of a history row is refused by the ORM (ProtectedError) before any
statement reaches the trigger. Users are deactivated and campaigns archived;
neither is deleted.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from pathlib import Path

import httpx
import pytest
from django.apps import apps
from django.db import IntegrityError, connection, models, transaction
from django.db.models import ProtectedError
from django.test import Client, override_settings
from django.urls import reverse
from psycopg import sql

from intentguard.accounts.models import User
from intentguard.catalog.models import Campaign, Policy, Product
from intentguard.catalog.services import add_policy_version_for
from intentguard.communications.services import (
    IngestRequest,
    ingest,
    score_shadow,
    try_credential,
)
from intentguard.communications.services import llm as llm_call_path
from intentguard.contacts.services import SubmittedRecord, record_attempts
from intentguard.core.db import sqlstate
from intentguard.core.secrets import new_key
from intentguard.customers.services import (
    IdentityConflictError,
    merge_customers,
    resolve_customer,
)
from intentguard.datasets.models import AnnotationItem
from intentguard.datasets.services import (
    TaskSelection,
    create_task,
    record_adjudication,
    record_annotation,
)
from intentguard.decisions.services import process_communication
from intentguard.domain.contacts import ContactRecord
from intentguard.domain.egress import parse_allowlist
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import set_status, sync_registry
from intentguard.orgs.models import Membership, Organization, Role
from intentguard.reviews.services import record_conflict_review, record_review
from support.calibration import calibrate
from support.llm import HOST as LLM_HOST
from support.llm import Provider
from support.llm import consent as llm_consent
from support.llm import credential as llm_credential
from support.research import register_frozen, small_run
from support.shadow import model_cache, shadowed_candidate

pytestmark = pytest.mark.django_db

# The migrations name every append-only trigger trg_<model>_append_only. In LIKE an
# unescaped "_" matches any one character, so the literal underscores are escaped.
APPEND_ONLY_TRIGGER = r"trg\_%\_append\_only"
KNOWN_APPEND_ONLY_TABLES = frozenset(
    {
        "catalog_policy",
        "communications_assessment",
        "communications_shadowassessment",
        "contacts_contactattempt",
        "customers_customermerge",
        "datasets_adjudication",
        "datasets_annotation",
        "decisions_decision",
        "decisions_decisioninput",
        "datasets_datasetitem",
        "datasets_datasetversion",
        "datasets_labeledexample",
        "experiments_experimentrun",
        "modelregistry_calibration",
        "modelregistry_modelpromotion",
        "reviews_review",
    }
)
# intentguard_forbid_change() raises integrity_constraint_violation.
INTEGRITY_CONSTRAINT_VIOLATION = "23000"
STATEMENTS = {
    "UPDATE": sql.SQL("UPDATE {table} SET {pk} = {pk} WHERE {pk} = %s"),
    "DELETE": sql.SQL("DELETE FROM {table} WHERE {pk} = %s"),
}


def append_only_tables() -> set[str]:
    """Tables in the current schema that carry an append-only trigger."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT DISTINCT c.relname
              FROM pg_trigger t
              JOIN pg_class c ON c.oid = t.tgrelid
              JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE NOT t.tgisinternal
               AND n.nspname = current_schema()
               AND t.tgname LIKE %s
            """,
            [APPEND_ONLY_TRIGGER],
        )
        return {name for (name,) in cursor.fetchall()}


def append_only_models() -> dict[str, list[type[models.Model]]]:
    """Each discovered append-only table with the concrete models stored in it
    (auto-created many-to-many tables included)."""
    tables = append_only_tables()
    missing = KNOWN_APPEND_ONLY_TABLES - tables
    assert not missing, f"no append-only trigger on {sorted(missing)}"
    found: dict[str, list[type[models.Model]]] = defaultdict(list)
    for model in apps.get_models(include_auto_created=True):
        if model._meta.db_table in tables and not model._meta.proxy:
            found[model._meta.db_table].append(model)
    unmodelled = tables - found.keys()
    assert not unmodelled, f"no model for {sorted(unmodelled)}"
    return dict(found)


def answer_to(statement: sql.Composed, pk: uuid.UUID | int | str) -> str:
    """What the database says to `statement`; its savepoint is always rolled back."""
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(statement, [pk])
            transaction.set_rollback(True)
            return f"accepted ({cursor.rowcount} row)"
    except IntegrityError as exc:
        return f"{sqlstate(exc)}: {str(exc).splitlines()[0]}"


@pytest.fixture
def history(
    owner: Membership, product: Product, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A row in every append-only table: the product's policy v1, and the assessment,
    decision and decision input written by scoring one call. A slice that adds an
    append-only table makes sure this fixture leaves a row in it."""
    _llm_history(owner)  # an egress consent and an LLM call (ADR-0036)
    communication = ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: Yes, send me the details",
            product_code=product.code,
            phone="+91 98765 43210",
        ),
    ).communication
    outcome = process_communication(communication.pk)
    assert outcome.assessment is not None and outcome.decision is not None
    # A bare reply goes to review; deciding it writes a review and a labelled example.
    bare = ingest(
        actor=owner,
        request=IngestRequest(
            text="Agent: Can you hear me? Customer: Yes.",
            product_code=product.code,
            phone="+91 98765 43211",
        ),
    ).communication
    reviewed = process_communication(bare.pk).decision
    assert reviewed is not None and reviewed.status == "REQUIRES_REVIEW"
    record_review(
        actor=owner,
        kind="decide",
        decision_id=reviewed.pk,
        verdict="not_interested",
        label="DISENGAGED",
        note="",
    )
    # A contact attempt for the first call's customer (ADR-0020).
    recorded = record_attempts(
        actor=owner,
        submissions=[
            SubmittedRecord(
                row=1,
                record=ContactRecord(
                    event_id="history-1",
                    occurred_at="2026-10-30T09:00:00+00:00",
                    channel="call",
                    outcome="connected",
                    mid=communication.customer.mid,
                    product_code=product.code,
                ),
            )
        ],
        source="api",
    )
    assert recorded.created == 1
    # A merge record (ADR-0022): two customers, their conflict resolved as the same customer.
    a = resolve_customer(actor=owner, phone="+91 98765 43212", email="m1@example.com").customer
    b = resolve_customer(actor=owner, email="m2@example.com").customer
    with pytest.raises(IdentityConflictError) as refused:
        resolve_customer(actor=owner, phone="+91 98765 43212", email="m2@example.com")
    record_conflict_review(
        actor=owner,
        conflict_id=refused.value.conflict.pk,
        verdict="same_customer",
        survivor_mid=a.mid,
    )
    merge_customers(
        actor=owner, survivor_mid=a.mid, merged_mid=b.mid, conflict_id=refused.value.conflict.pk
    )
    # A dataset version with its items, and a run that read it (ADR-0028).
    small_run(register_frozen())
    # Two annotations that disagree, and the adjudication that settles them (ADR-0029).
    task = create_task(
        actor=owner,
        name="history",
        instructions="",
        label_rule="wts-label-rule-1",
        selection=TaskSelection(sample_size=1),
    )
    item = AnnotationItem.objects.get(task=task)
    second = Membership.objects.select_related("org", "user").get(
        pk=Membership.objects.create(
            org=owner.org,
            user=User.objects.create_user(email="second-reader@example.com", password=None),
            role=Role.REVIEWER,
        ).pk
    )
    for actor, label in ((owner, "INTERESTED"), (second, "UNCERTAIN")):
        record_annotation(actor=actor, task_id=task.pk, item_id=item.pk, label=label)
    record_adjudication(actor=owner, task_id=task.pk, item_id=item.pk, label="UNCERTAIN")
    # A model version's promotion row: an operator disables a built-in (ADR-0030).
    sync_registry()
    set_status(
        model=ModelVersion.objects.get(name="zeroshot"),
        enable=False,
        reason="Disabled for the history fixture",
    )
    # The baseline's calibration (ADR-0031).
    calibrate(ModelVersion.objects.owned_by(None).get(name="baseline"))
    # A shadow assessment: a candidate shadows a scored call (ADR-0032).
    model_cache(monkeypatch, tmp_path)
    campaign = Campaign.objects.get(product=product, is_default=True)
    shadowing, _ = shadowed_candidate(owner, campaign, tmp_path)
    shadowed = ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: Yes please, sign me up today",
            product_code=product.code,
            phone="+91 98765 43213",
        ),
    ).communication
    assert process_communication(shadowed.pk).shadow.jobs == 1
    assert score_shadow(shadowed.pk, shadowing.pk) == "scored"


def _llm_history(owner: Membership) -> None:
    """An owner's consent row, and a credential's test call through a mocked provider."""
    with override_settings(
        CREDENTIALS_KEYS=[new_key()], LLM_ALLOWED_HOSTS=parse_allowlist([LLM_HOST])
    ):
        chosen = llm_credential(owner)
        llm_consent(owner)
        provider = Provider()
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(llm_call_path, "TRANSPORT", httpx.MockTransport(provider))
            try_credential(actor=owner, credential_id=chosen.pk)
    assert provider.requests


@pytest.mark.usefixtures("history")
def test_every_append_only_table_rejects_update_and_delete() -> None:
    stored_in = append_only_models()

    answers: dict[tuple[str, str], str] = {}
    for table, table_models in sorted(stored_in.items()):
        model = table_models[0]
        pk_column = model._meta.pk.column
        assert pk_column is not None
        pk = model._base_manager.values_list("pk", flat=True).first()
        for operation, template in STATEMENTS.items():
            statement = template.format(table=sql.Identifier(table), pk=sql.Identifier(pk_column))
            answers[table, operation] = (
                "no row to test: extend the history fixture"
                if pk is None
                else answer_to(statement, pk)
            )

    assert answers == {
        (table, operation): (
            f"{INTEGRITY_CONSTRAINT_VIOLATION}: {table} rows are append-only ({operation})"
        )
        for table in stored_in
        for operation in STATEMENTS
    }


def test_foreign_keys_from_append_only_models_protect() -> None:
    foreign_keys = [
        (model, field)
        for table_models in append_only_models().values()
        for model in table_models
        for field in model._meta.get_fields()
        # OneToOneField is a ForeignKey; reverse relations and many-to-many are not.
        if isinstance(field, models.ForeignKey)
    ]
    assert foreign_keys, "the append-only models have foreign keys to check"
    not_protected = sorted(
        f"{model._meta.label}.{field.name} is "
        f"{getattr(field.remote_field.on_delete, '__name__', 'unset')}"
        for model, field in foreign_keys
        if field.remote_field.on_delete is not models.PROTECT
    )
    assert not_protected == []


def test_deleting_a_policy_author_is_protected(org: Organization, product: Product) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)
    author = User.objects.create_user(email="author@example.com", password=None)
    membership = Membership.objects.create(org=org, user=author, role=Role.ADMIN)
    authored = add_policy_version_for(
        actor=membership, campaign=campaign, threshold=0.55, review_high=0.7, note="wider band"
    )

    with pytest.raises(ProtectedError) as refused, transaction.atomic():
        author.delete()
    assert set(refused.value.protected_objects) == {authored}

    with pytest.raises(ProtectedError) as refused, transaction.atomic():
        campaign.delete()
    assert set(refused.value.protected_objects) == set(Policy.objects.filter(campaign=campaign))

    assert Membership.objects.filter(pk=membership.pk).exists()
    assert Policy.objects.get(pk=authored.pk).created_by == author
    assert Policy.objects.filter(campaign=campaign).count() == 2


@pytest.mark.parametrize("model_name", ["user", "campaign"])
def test_the_admin_shows_its_cannot_delete_page(
    owner: Membership, product: Product, model_name: str
) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)
    policy = Policy.objects.get(campaign=campaign)  # v1, written by the owner
    url = (
        reverse("admin:accounts_user_delete", args=[owner.user_id])
        if model_name == "user"
        else reverse("admin:catalog_campaign_delete", args=[campaign.pk])
    )
    staff = User.objects.create_superuser(email="staff@example.com", password=None)
    client = Client()
    client.force_login(staff)

    response = client.post(url, {"post": "yes"})  # the confirmation form's submit

    assert response.status_code == 200
    assert response.context is not None
    assert response.context["protected"], "the page lists the protected policy version"
    assert User.objects.filter(pk=owner.user_id).exists()
    assert Campaign.objects.filter(pk=campaign.pk).exists()
    assert Policy.objects.filter(pk=policy.pk, created_by=owner.user_id).exists()
