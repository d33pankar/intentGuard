"""No shadow row ever decides (ADR-0032): over random sequences of calls, two
organizations that ingest and score the same calls, one with shadow rules and their
jobs run (before, between and after the calls, a failing model among them), the other
without, hold the same decisions, decision inputs, `decisions_current` and
`customer_campaign_status`, row for row.

Rows are compared by what they say, not by their ids: each id becomes the label of what
it names (a customer by its phone, a call by its idempotency key, a policy by its
campaign and version), an id the label map does not know fails the test, and times are
left out (each organization wrote its rows at its own moment; the calls' event times are
given, so they compare)."""

from __future__ import annotations

import contextlib
import itertools
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.db import connection, transaction
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from intentguard.accounts.models import User
from intentguard.catalog.models import Campaign, Policy
from intentguard.catalog.services import add_policy_version, create_product
from intentguard.communications.models import Assessment, Communication, ShadowAssessment
from intentguard.communications.services import IngestRequest, ingest, score_shadow
from intentguard.customers.models import Customer, CustomerIdentifier
from intentguard.decisions.models import Decision
from intentguard.decisions.services import process_communication
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import artifacts as artifact_service
from intentguard.modelregistry.services import serving, sync_registry
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import create_organization
from intentguard.scoring import artifacts, registry
from intentguard.scoring.protocol import ScorerError
from support.models import candidate
from support.shadow import shadow, shadow_jobs

pytestmark = pytest.mark.django_db

TEXTS = {
    "interested": "Agent: About the card. Customer: Yes, I'm interested, send me the details.",
    "declined": "Agent: About the card. Customer: No thanks, I'm not interested at all.",
    "opt_out": "Agent: About the card. Customer: Stop calling me. Do not contact me again.",
    "bare": "Agent: Can you hear me? Customer: Yes.",
    "unsure": "Agent: About the card. Customer: Maybe, I'm not sure, call me some other time.",
}
PHONES = ("+91 98765 49001", "+91 98765 49002", "+91 98765 49003")
START = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)
# The default model (which decides, so a rule of it shadows nothing), a second candidate
# and a broken one, beside the candidate the first rule always shadows at 100%.
SHADOWED = ("baseline", "second", "failing")
_worlds = itertools.count()

steps = st.lists(
    st.tuples(st.sampled_from(sorted(TEXTS)), st.integers(min_value=0, max_value=2)),
    min_size=1,
    max_size=6,
)
rules = st.lists(
    st.tuples(st.sampled_from(SHADOWED), st.integers(min_value=1, max_value=100)),
    min_size=0,
    max_size=2,
    unique_by=lambda rule: rule[0],
)


class _Broken:
    remote = False  # scores in this process (ADR-0036)
    name, version, kind, prompt_style = "failing", "1", "linear", None

    def load(self) -> None:
        return None

    def score(self, text: str) -> object:
        raise ScorerError("the shadowed model failed")


@pytest.fixture(autouse=True)
def _models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A model cache of the test's own, the built-ins' rows, and a "failing" model whose
    every score fails, as a broken candidate's would."""
    monkeypatch.setattr(artifacts, "_cache_dir", tmp_path / "model-cache")
    registry.forget_bundle_scorers()
    sync_registry()
    real = artifact_service.scorer_for

    def scorer_for(
        model: ModelVersion,
        prompt_style: str | None = None,
        *,
        pool: registry.BundlePool = registry.DECISIONS,
    ) -> object:
        return (
            _Broken() if model.name.startswith("failing") else real(model, prompt_style, pool=pool)
        )

    monkeypatch.setattr(serving, "scorer_for", scorer_for)


def _organization(tag: str) -> Membership:
    n = next(_worlds)
    user = User.objects.create_user(email=f"{tag}-{n}@example.com", password="x" * 12)
    org = create_organization(name=f"{tag} {n}", slug=f"{tag}-{n}", owner=user)
    owner = Membership.objects.select_related("org", "user").get(org=org, user=user)
    create_product(actor=owner, code="gold-card", name="Gold Card")
    return owner


def _run_shadows(org: Organization) -> int:
    """Each waiting shadow job of the organization run once, as a worker would: a failure
    is the job's own. How many ran."""
    ran = 0
    calls = Communication.objects.filter(org=org).values_list("pk", flat=True)
    for job in list(shadow_jobs(calls)):
        # A failed shadow job is the job's own, as the worker sees it.
        with contextlib.suppress(Exception):
            score_shadow(
                uuid.UUID(str(job.args["communication_id"])),
                uuid.UUID(str(job.args["model_version_id"])),
            )
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_jobs WHERE id = %s", [job.id])
        ran += 1
    return ran


def _world(
    tag: str,
    calls: list[tuple[str, int]],
    shadowed: list[tuple[str, int]],
    *,
    after_each: bool,
    policy_change: bool,
    folder: Path,
) -> Organization:
    owner = _organization(tag)
    campaign = Campaign.objects.get(org=owner.org, is_default=True)
    for name, percent in shadowed:
        model = (
            ModelVersion.objects.get(is_default=True)
            if name == "baseline"
            else candidate(owner, folder, name=f"{name}-{tag}")
        )
        shadow(owner, campaign, model, percent=percent)
    for n, (kind, who) in enumerate(calls):
        if policy_change and n == len(calls) // 2:
            add_policy_version(
                campaign=campaign,
                created_by=owner.user,
                threshold=0.55,
                review_low=0.45,
                review_high=0.7,
            )
        request = IngestRequest(
            text=f"{TEXTS[kind]} Reference {n}.",
            product_code="gold-card",
            phone=PHONES[who],
            idempotency_key=f"call-{n}",
            event_time=START + timedelta(minutes=n),
        )
        process_communication(ingest(actor=owner, request=request).communication.pk)
        if after_each:
            _run_shadows(owner.org)
    _run_shadows(owner.org)
    return owner.org


def _labels(org: Organization) -> dict[uuid.UUID, str]:
    """What each id of the organization's rows names, in words both worlds share."""
    labels: dict[uuid.UUID, str] = {org.pk: "org"}
    phones = {
        identifier.customer_id: identifier.value_normalized
        for identifier in CustomerIdentifier.objects.filter(org=org, kind="phone")
    }
    labels |= {
        pk: f"customer:{phones[pk]}"
        for pk in Customer.objects.filter(org=org).values_list("pk", flat=True)
    }
    labels |= {c.pk: f"campaign:{c.name}" for c in Campaign.objects.filter(org=org)}
    labels |= {c.product_id: "product" for c in Campaign.objects.filter(org=org)}
    labels |= {
        p.pk: f"policy:{p.campaign.name}:{p.version}"
        for p in Policy.objects.filter(org=org).select_related("campaign")
    }
    labels |= {c.pk: f"call:{c.idempotency_key}" for c in Communication.objects.filter(org=org)}
    labels |= {
        a.pk: f"assessment:{a.communication.idempotency_key}"
        for a in Assessment.objects.filter(org=org).select_related("communication")
    }
    labels |= {
        d.pk: f"decision:{labels[d.customer_id]}:{d.version}"
        for d in Decision.objects.filter(org=org)
    }
    labels |= {m.pk: f"model:{m.name}:{m.version}" for m in ModelVersion.objects.visible_to(org)}
    return labels


QUERIES = {
    "decisions_decision": "SELECT * FROM decisions_decision WHERE org_id = %s",
    "decisions_decisioninput": (
        "SELECT i.* FROM decisions_decisioninput i"
        " JOIN decisions_decision d ON d.id = i.decision_id WHERE d.org_id = %s"
    ),
    "decisions_current": "SELECT * FROM decisions_current WHERE org_id = %s",
    "customer_campaign_status": "SELECT * FROM customer_campaign_status WHERE org_id = %s",
}
LEFT_OUT = frozenset({"id", "created_at", "updated_at"})


def _fingerprint(org: Organization) -> dict[str, list[tuple[tuple[str, object], ...]]]:
    labels = _labels(org)
    found: dict[str, list[tuple[tuple[str, object], ...]]] = {}
    with connection.cursor() as cursor:
        for table, query in QUERIES.items():
            cursor.execute(query, [org.pk])
            columns = [column.name for column in cursor.description or ()]
            rows = []
            for values in cursor.fetchall():
                row = []
                for column, value in zip(columns, values, strict=True):
                    if column in LEFT_OUT or isinstance(value, datetime):
                        continue
                    # An id the map does not know fails here.
                    shown = labels[value] if isinstance(value, uuid.UUID) else value
                    row.append((column, shown))
                rows.append(tuple(row))
            found[table] = sorted(rows, key=repr)
    return found


@settings(
    max_examples=12,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(
    calls=steps,
    shadowed=rules,
    after_each=st.booleans(),
    policy_change=st.booleans(),
)
def test_shadow_rules_change_no_decision(
    calls: list[tuple[str, int]],
    shadowed: list[tuple[str, int]],
    after_each: bool,
    policy_change: bool,
    tmp_path: Path,
) -> None:
    # A candidate takes every call, so the shadowed world always holds shadow rows.
    shadowed = [("candidate", 100), *shadowed]
    with transaction.atomic():
        plain = _world(
            "plain", calls, [], after_each=after_each, policy_change=policy_change, folder=tmp_path
        )
        shadowing = _world(
            "shadowed",
            calls,
            shadowed,
            after_each=after_each,
            policy_change=policy_change,
            folder=tmp_path,
        )

        expected = _fingerprint(plain)
        assert expected["decisions_decision"]  # there is something to compare
        assert _fingerprint(shadowing) == expected
        rows = ShadowAssessment.objects.filter(org=shadowing)
        assert rows.filter(model_version__name="candidate-shadowed").count() == len(calls)
        # The default model decided every call: a rule of it shadows none.
        assert not rows.filter(model_version__is_default=True).exists()
        assert not ShadowAssessment.objects.filter(org=plain).exists()
        transaction.set_rollback(True)
