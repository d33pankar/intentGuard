"""The comparison of a shadowed model with the active ones (ADR-0032) against a Python
oracle: random campaigns of calls decided by the default model, by another active model
a request named, or by the shadowed model itself (a cutover: those are left out); the
shadowed model's scores chosen by the test; some calls labelled by two annotators (with
a scenario and a style), a reviewer or an override; guards on some (left out of the
agreement and the labels' figures); a policy that may change half-way or read
calibrated scores; calls of another campaign and before the period; and the comparison
against every active model or against the default one alone. The oracle reads the rows
one by one and decides again with `domain.decisions.decide`; the selectors' SQL
aggregates must give every figure it gives. The disagreements' keyset pages walk exactly
the oracle's disagreeing calls. A case worked by hand pins the figures to numbers."""

from __future__ import annotations

import itertools
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st

from intentguard.accounts.models import User
from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import add_policy_version, create_campaign, create_product
from intentguard.communications.models import Assessment, Communication, ShadowAssessment
from intentguard.communications.services import IngestRequest, ingest
from intentguard.core.pagination import paginate
from intentguard.datasets.models import LabeledExample
from intentguard.datasets.services import TaskSelection, create_task, record_annotation
from intentguard.decisions.models import Decision, DecisionInput
from intentguard.decisions.services import process_communication
from intentguard.domain.decisions import PolicyParams, engine_decision
from intentguard.domain.labels import DecisionStatus, Label
from intentguard.domain.shadow import TRANSITIONS, outcome_of
from intentguard.experiments import selectors
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import artifacts as artifact_service
from intentguard.modelregistry.services import serving
from intentguard.orgs.models import Membership, Organization, Role
from intentguard.orgs.services import create_organization
from intentguard.reviews.services import record_review
from intentguard.scoring import registry
from support.annotation import member
from support.calibration import calibrate
from support.models import candidate, promoted
from support.shadow import FixedScorer, model_cache, run_shadow_jobs, shadow

pytestmark = pytest.mark.django_db

TEXTS = {
    "interested": "Agent: About the card. Customer: Yes, I'm interested, send me the details.",
    "declined": "Agent: About the card. Customer: No thanks, I'm not interested at all.",
    "opt_out": "Agent: About the card. Customer: Stop calling me. Do not contact me again.",
    "bare": "Agent: Can you hear me? Customer: Yes.",
    "unsure": "Agent: About the card. Customer: Maybe, not sure, call me some other time.",
}
SCORES = (0.05, 0.3, 0.45, 0.55, 0.65, 0.95)
LABELS = tuple(label.value for label in Label)
SOURCES = ("annotation", "review", "override")  # annotations first
SCENARIOS = ("clear_interest", "not_now", "")
STYLES = ("plain", "terse", "")
ANNOTATED_DAY = datetime(2026, 10, 1, 9, 0, tzinfo=UTC)
OTHER_DAY = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)
NOTE = "The customer asked for the details on the call."
_worlds = itertools.count()


@dataclass(frozen=True, slots=True)
class Call:
    text: str
    score: float  # the shadowed model's
    decider: str  # "default", "other" (a request names it) or "self" (the shadowed model)
    people: str | None  # None, "annotation", "review" or "override"
    label: str
    scenario: str
    style: str


calls = st.lists(
    st.builds(
        Call,
        text=st.sampled_from(sorted(TEXTS)),
        score=st.sampled_from(SCORES),
        decider=st.sampled_from(["default", "default", "other", "self"]),
        people=st.sampled_from([None, "annotation", "review", "override"]),
        label=st.sampled_from(LABELS),
        scenario=st.sampled_from(SCENARIOS),
        style=st.sampled_from(STYLES),
    ),
    min_size=1,
    max_size=10,
)


@pytest.fixture(autouse=True)
def _models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, float]:
    """The built-ins' rows, a model cache of the test's own, and the shadowed model's
    scores: each call's, by the reference its text ends with (set by the test), on the
    decision path and the shadows' alike."""
    model_cache(monkeypatch, tmp_path)
    scores: dict[str, float] = {}
    real = artifact_service.scorer_for

    def pick(text: str) -> float:
        return next(score for ref, score in scores.items() if ref in text.lower())

    def scorer_for(
        model: ModelVersion,
        prompt_style: str | None = None,
        *,
        pool: registry.BundlePool = registry.DECISIONS,
    ) -> object:
        if model.name == "shadowed":
            return FixedScorer(pick)
        return real(model, prompt_style, pool=pool)

    monkeypatch.setattr(serving, "scorer_for", scorer_for)
    return scores


@dataclass
class World:
    owner: Membership
    model: ModelVersion
    campaign: Campaign
    start: datetime
    end: datetime


def _organization() -> tuple[Membership, Campaign, Campaign]:
    n = next(_worlds)
    user = User.objects.create_user(email=f"owner-{n}@example.com", password="x" * 12)
    org = create_organization(name=f"Lab {n}", slug=f"lab-{n}", owner=user)
    owner = Membership.objects.select_related("org", "user").get(org=org, user=user)
    product = create_product(actor=owner, code="gold-card", name="Gold Card")
    campaign = Campaign.objects.select_related("product").get(product=product, is_default=True)
    return owner, campaign, create_campaign(actor=owner, product=product, name="Winback")


def _build(
    calls_: list[Call],
    *,
    scores: dict[str, float],
    folder: Path,
    cut: int,
    policy_change: bool,
    calibrated: bool,
) -> World:
    owner, campaign, other = _organization()
    baseline = ModelVersion.objects.get(is_default=True)
    if calibrated:
        if not baseline.calibrations.exists():
            calibrate(baseline)
        add_policy_version(
            campaign=campaign,
            created_by=owner.user,
            score_kind="calibrated",
            model_version_id=baseline.pk,
        )
    # The shadowed model is active too, so a request may name it (a cutover's calls).
    model = promoted(owner, candidate(owner, folder, name="shadowed"))
    promoted(owner, candidate(owner, folder, name="other"))
    shadow(owner, campaign, model)
    shadow(owner, other, model)  # its calls are another campaign's: never counted
    start = timezone.now()
    for index, call in enumerate(calls_):
        if index == cut:
            start = timezone.now()  # what was scored before is before the period
        if policy_change and index == len(calls_) // 2:
            add_policy_version(campaign=campaign, created_by=owner.user, threshold=0.55)
        reference = f"reference {owner.org.slug}-{index}"
        scores[reference] = call.score
        _score(owner, campaign, call, reference, index)
    reference = f"reference {owner.org.slug}-other"
    scores[reference] = 0.95
    _score(owner, other, calls_[0], reference, 99)
    run_shadow_jobs(Communication.objects.filter(org=owner.org).values_list("pk", flat=True))
    _label(owner)
    return World(owner, model, campaign, start, timezone.now() + timedelta(seconds=1))


def _score(owner: Membership, campaign: Campaign, call: Call, reference: str, index: int) -> None:
    annotated = call.people == "annotation"
    request = IngestRequest(
        text=f"{TEXTS[call.text]} {reference.capitalize()}.",
        campaign_id=campaign.pk,
        phone=f"+91 98765 {50000 + index}",
        idempotency_key=reference,
        event_time=(ANNOTATED_DAY if annotated else OTHER_DAY) + timedelta(minutes=index),
        model={"default": None, "other": "other", "self": "shadowed"}[call.decider],
        metadata={
            "label": call.label,
            "people": call.people or "",
            "scenario": call.scenario,
            "style": call.style,
        },
    )
    process_communication(ingest(actor=owner, request=request).communication.pk)


def _label(owner: Membership) -> None:
    """A reviewer's verdict where the call went to review, an override where it was
    decided (to the other side), and two annotators' equal readings (with their tags)."""
    org = owner.org
    for communication in Communication.objects.filter(org=org, metadata__people="review"):
        decision = Decision.objects.filter(inputs__assessment__communication=communication).get()
        label = communication.metadata["label"]
        if decision.status != DecisionStatus.REQUIRES_REVIEW or label == Label.UNCERTAIN:
            continue
        verdict = "interested" if label == Label.INTERESTED else "not_interested"
        record_review(
            actor=owner, kind="decide", decision_id=decision.pk, verdict=verdict, label=label
        )
    for communication in Communication.objects.filter(org=org, metadata__people="override"):
        decision = Decision.objects.filter(inputs__assessment__communication=communication).get()
        opted_out = Assessment.objects.get(communication=communication).opt_out_detected
        if decision.status != DecisionStatus.DECIDED or opted_out:
            continue
        verdict, label = (
            ("interested", Label.INTERESTED)
            if decision.to_stop
            else ("not_interested", Label.DISENGAGED)
        )
        record_review(
            actor=owner,
            kind="override",
            decision_id=decision.pk,
            verdict=verdict,
            label=label,
            note=NOTE,
        )
    _annotate(owner)


def _annotate(owner: Membership) -> None:
    org = owner.org
    annotated = Communication.objects.filter(org=org, metadata__people="annotation")
    if not annotated.exists():
        return
    task = create_task(
        actor=owner,
        name="Shadow comparison",
        instructions="",
        label_rule="wts-label-rule-1",
        selection=TaskSelection(
            sample_size=annotated.count(),
            event_from=ANNOTATED_DAY,
            event_to=ANNOTATED_DAY + timedelta(days=1),
        ),
    )
    readers = [
        member(org, Role.REVIEWER, f"reader-a-{org.slug}@example.com"),
        member(org, Role.RESEARCHER, f"reader-b-{org.slug}@example.com"),
    ]
    for item in task.items.select_related("communication"):
        assert item.communication is not None  # a communication task's item
        meta = item.communication.metadata
        for reader in readers:
            record_annotation(
                actor=reader,
                task_id=task.pk,
                item_id=item.pk,
                label=meta["label"],
                scenario=meta["scenario"],
                style=meta["style"],
            )


# ---- the oracle -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Pair:
    shadow: ShadowAssessment
    judged: bool  # no guard decided either side
    before: str | None
    after: str
    people: dict[str, str]  # the newest label per source
    scenario: str | None
    style: str | None


def _in_scope(world: World, row: Assessment, active: ModelVersion | None) -> bool:
    return (
        world.start <= row.created_at < world.end
        and (row.model_version_id, row.prompt_style) != (world.model.pk, "")
        and (active is None or row.model_version_id == active.pk)
    )


def _pairs(world: World, active: ModelVersion | None) -> list[Pair]:
    org = world.owner.org
    return [
        _pair(org, row)
        for row in ShadowAssessment.objects.filter(
            org=org, model_version=world.model, prompt_style=""
        ).select_related("primary", "policy", "communication")
        if row.communication.campaign_id == world.campaign.pk
        and _in_scope(world, row.primary, active)
    ]


def _pair(org: Organization, row: ShadowAssessment) -> Pair:
    inputs = list(
        DecisionInput.objects.filter(
            assessment=row.primary, decision__source="engine"
        ).select_related("decision")
    )
    before = None
    if inputs and inputs[0].decision.inputs.count() == 1:
        decision = inputs[0].decision
        before = outcome_of(
            in_review=decision.status == DecisionStatus.REQUIRES_REVIEW, to_stop=decision.to_stop
        )
    policy = row.policy
    params = PolicyParams(policy.threshold, policy.review_low, policy.review_high)
    replay = engine_decision(
        Label(row.label),
        row.score_used,
        params,
        opt_out=row.opt_out_detected,
        calibration_missing=row.calibration_missing,
    )
    after = outcome_of(
        in_review=replay.status == DecisionStatus.REQUIRES_REVIEW, to_stop=replay.to_stop
    )
    examples = sorted(
        LabeledExample.objects.filter(org=org, communication=row.communication),
        key=lambda e: (e.created_at, e.pk),
    )
    tagged = [e for e in examples if e.source == "annotation"]
    return Pair(
        shadow=row,
        judged=row.guard == "" and row.primary.guard == "",
        before=before,
        after=after,
        people={e.source: e.label for e in examples if e.source in SOURCES},
        scenario=next((e.scenario for e in reversed(tagged) if e.scenario), None),
        style=next((e.style for e in reversed(tagged) if e.style), None),
    )


def _people(pairs: list[Pair], source: str) -> tuple[int, int, int, int, int]:
    known = [p for p in pairs if p.judged and source in p.people]
    active = [p.people[source] == p.shadow.primary.label for p in known]
    shadowed = [p.people[source] == p.shadow.label for p in known]
    b = sum(1 for one, two in zip(active, shadowed, strict=True) if one and not two)
    c = sum(1 for one, two in zip(active, shadowed, strict=True) if two and not one)
    return len(known), sum(active), sum(shadowed), b, c


def _shown_people(people: selectors.AgainstPeople) -> tuple[int, int, int, int, int]:
    return (people.n, people.active.count, people.candidate.count, people.b, people.c)


def _breakdown(pairs: list[Pair], tag: str) -> dict[str, tuple[int, int, int, tuple[int, ...]]]:
    keys = sorted({str(getattr(p, tag)) for p in pairs if getattr(p, tag) is not None})
    out: dict[str, tuple[int, int, int, tuple[int, ...]]] = {}
    for key in keys:
        group = [p for p in pairs if getattr(p, tag) == key]
        judged = [p for p in group if p.judged]
        agreed = sum(p.shadow.label == p.shadow.primary.label for p in judged)
        out[key] = (
            len(group) - len(judged),
            len(judged),
            agreed,
            _people(group, "annotation"),
        )
    return out


def _shown(
    breakdowns: list[selectors.Breakdown],
) -> dict[str, tuple[int, int, int, tuple[int, ...]]]:
    return {
        b.key: (b.guard_decided, b.agreement.n, b.agreement.count, _shown_people(b.people))
        for b in breakdowns
    }


def _scope(world: World, active: ModelVersion | None) -> selectors.Scope:
    return selectors.Scope(
        world.owner.org, world.model, world.campaign, "", world.start, world.end, active
    )


@settings(
    max_examples=10,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(
    calls_=calls,
    cut=st.integers(min_value=0, max_value=3),
    policy_change=st.booleans(),
    calibrated=st.booleans(),
    only_default=st.booleans(),
)
def test_the_aggregates_match_the_oracle(  # noqa: PLR0917 - hypothesis's draws
    calls_: list[Call],
    cut: int,
    policy_change: bool,
    calibrated: bool,
    only_default: bool,
    tmp_path: Path,
    _models: dict[str, float],
) -> None:
    with transaction.atomic():
        world = _build(
            calls_,
            scores=_models,
            folder=tmp_path,
            cut=cut,
            policy_change=policy_change,
            calibrated=calibrated,
        )
        active = ModelVersion.objects.get(is_default=True) if only_default else None
        shown = selectors.compare(_scope(world, active))
        _check(world, active, shown)
        _walk_disagreements(world, active)
        transaction.set_rollback(True)


def _check(world: World, active: ModelVersion | None, shown: selectors.Comparison) -> None:
    org = world.owner.org
    decided = [
        a
        for a in Assessment.objects.filter(org=org, communication__campaign=world.campaign)
        if world.start <= a.created_at < world.end
    ]
    itself = {
        a.communication_id
        for a in decided
        if (a.model_version_id, a.prompt_style) == (world.model.pk, "")
    }
    scored = [a for a in decided if _in_scope(world, a, active)]
    pairs = _pairs(world, active)
    assert (shown.scored, shown.self_scored) == (len(scored), len(itself))
    assert (shown.coverage.count, shown.coverage.n) == (len(pairs), len(scored))
    by_model = Counter((a.model_version_id, a.prompt_style) for a in scored)
    by_primary = Counter(
        (p.shadow.primary.model_version_id, p.shadow.primary.prompt_style) for p in pairs
    )
    assert {(a.model.pk, a.prompt_style): (a.scored, a.shadowed) for a in shown.active_models} == {
        key: (count, by_primary.get(key, 0)) for key, count in by_model.items()
    }
    judged = [p for p in pairs if p.judged]
    assert shown.guard_decided == len(pairs) - len(judged)
    agreed = sum(p.shadow.label == p.shadow.primary.label for p in judged)
    assert (shown.agreement.count, shown.agreement.n) == (agreed, len(judged))
    cells = Counter((p.shadow.primary.label, p.shadow.label) for p in judged)
    assert {(c.active, c.candidate): c.count for c in shown.confusion} == {
        (a, b): cells.get((a, b), 0) for a in LABELS for b in LABELS
    }
    replayed = [p for p in pairs if p.before is not None]
    assert (shown.replayed, shown.unchanged) == (
        len(replayed),
        sum(p.before == p.after for p in replayed),
    )
    moves = Counter((p.before, p.after) for p in replayed if p.before != p.after)
    assert [(c.before, c.after, c.count) for c in shown.changes] == [
        (before, after, moves.get((before, after), 0)) for before, after in TRANSITIONS
    ]
    assert [p.source for p in shown.against_people] == list(SOURCES)
    for people in shown.against_people:
        assert _shown_people(people) == _people(pairs, people.source), people.source
    assert _shown(shown.by_scenario) == _breakdown(pairs, "scenario")
    assert _shown(shown.by_style) == _breakdown(pairs, "style")
    # What the example exercised, for `--hypothesis-show-statistics`.
    event(f"decisions changed: {bool(moves)}")
    event(f"people labelled some: {any(p.n for p in shown.against_people)}")
    event(f"guards left out: {shown.guard_decided > 0}")
    event(f"self-decided left out: {shown.self_scored > 0}")
    event(f"several active models: {len(shown.active_models) > 1}")
    event(f"calibration missing: {any(p.shadow.calibration_missing for p in pairs)}")


def _disagreements(
    world: World,
    active: ModelVersion | None,
    *,
    active_label: str | None = None,
    candidate_label: str | None = None,
) -> QuerySet[ShadowAssessment]:
    return selectors.disagreements(
        _scope(world, active), active_label=active_label, candidate_label=candidate_label
    )


def _walk_disagreements(world: World, active: ModelVersion | None) -> None:
    """Pages of two, cursor to cursor, hold exactly the disagreeing pairs, newest first,
    with both labels and scores; one cell's filter holds that cell's."""
    expected = sorted(
        (p.shadow for p in _pairs(world, active) if p.shadow.label != p.shadow.primary.label),
        key=lambda s: (s.created_at, s.pk),
        reverse=True,
    )
    walked: list[ShadowAssessment] = []
    cursor = None
    while True:
        page = paginate(_disagreements(world, active), cursor=cursor, limit=2)
        walked.extend(page.items)
        cursor = page.next_cursor
        if cursor is None:
            break
    assert [row.pk for row in walked] == [row.pk for row in expected]
    for row, want in zip(walked, expected, strict=True):
        assert (row.active_label, row.active_score) == (  # type: ignore[attr-defined]
            want.primary.label,
            want.primary.score,
        )
        assert row.active_model_version_id == want.primary.model_version_id  # type: ignore[attr-defined]
        assert (row.candidate_label, row.candidate_score) == (want.label, want.score)  # type: ignore[attr-defined]
        assert row.candidate_score_used == want.score_used  # type: ignore[attr-defined]
    if expected:
        first = expected[0]
        cell = _disagreements(
            world, active, active_label=first.primary.label, candidate_label=first.label
        )
        assert {row.pk for row in cell} == {
            row.pk
            for row in expected
            if (row.primary.label, row.label) == (first.primary.label, first.label)
        }


# ---- a case worked by hand ------------------------------------------------------------------

HAND = {  # text, the shadowed model's score
    "ref-1": ("Customer: Yes, I'm interested, send me the details.", 0.05),
    "ref-2": ("Customer: No thanks, I'm not interested at all.", 0.95),
    "ref-3": ("Customer: Maybe, not sure, call me some other time.", 0.95),
    "ref-4": ("Agent: Can you hear me? Customer: Yes.", 0.95),  # a bare reply
    "ref-5": ("Customer: Stop calling me. Do not contact me again.", 0.95),  # an opt-out
}


def test_a_case_worked_by_hand(
    owner: Membership, product: Product, tmp_path: Path, _models: dict[str, float]
) -> None:
    """Five calls the default model decides and a candidate shadows. The default model
    says (read from its assessments, then worked through by hand): ref-1 INTERESTED,
    continue; ref-2 DISENGAGED, stop; ref-3 its label L3. The candidate says DISENGAGED
    (0.05), INTERESTED (0.95), INTERESTED (0.95); the two guards say what the default
    model's guards said. A reviewer reads ref-3 as INTERESTED if it went to review."""
    campaign = Campaign.objects.get(product=product, is_default=True)
    model = candidate(owner, tmp_path, name="shadowed")
    shadow(owner, campaign, model)
    start = timezone.now()
    for n, (ref, (text, score)) in enumerate(HAND.items()):
        _models[ref] = score
        request = IngestRequest(
            text=f"Agent: About the card. {text} {ref.upper()}.",
            product_code="gold-card",
            phone=f"+91 98765 6100{n}",
        )
        process_communication(ingest(actor=owner, request=request).communication.pk)
    assert run_shadow_jobs() == ["scored"] * 5
    labels = {
        ref: Assessment.objects.get(communication__text__contains=ref.upper()).label for ref in HAND
    }
    assert (labels["ref-1"], labels["ref-2"]) == ("INTERESTED", "DISENGAGED")
    assert (labels["ref-4"], labels["ref-5"]) == ("UNCERTAIN", "DISENGAGED")  # the guards

    shown = selectors.compare(
        selectors.Scope(owner.org, model, campaign, "", start, timezone.now(), None)
    )

    # Three model-judged pairs; the two guard pairs agree and are left out of agreement.
    l3 = labels["ref-3"]
    agreed = int(l3 == "INTERESTED")  # ref-1 and ref-2 are crossed; ref-3 agrees if L3 is
    assert (shown.scored, shown.coverage.count, shown.guard_decided) == (5, 5, 2)
    assert (shown.agreement.count, shown.agreement.n) == (agreed, 3)
    cells = {(c.active, c.candidate): c.count for c in shown.confusion if c.count}
    assert cells == Counter(
        {("INTERESTED", "DISENGAGED"): 1, ("DISENGAGED", "INTERESTED"): 1, (l3, "INTERESTED"): 1}
    )
    # Replayed under v1 (threshold 0.5): ref-1 continue to stop, ref-2 stop to continue,
    # ref-3 whatever L3 decided to continue; the guards' decisions stay.
    changes = {(c.before, c.after): c.count for c in shown.changes if c.count}
    ref3_before = {"INTERESTED": "continue", "DISENGAGED": "stop", "UNCERTAIN": "review"}[l3]
    expected = Counter({("continue", "stop"): 1, ("stop", "continue"): 1})
    if ref3_before != "continue":
        expected[(ref3_before, "continue")] += 1
    assert changes == expected
    assert (shown.replayed, shown.unchanged) == (5, 5 - sum(expected.values()))
    assert all(p.n == 0 for p in shown.against_people)
    assert [a.model.pk for a in shown.active_models] == [
        ModelVersion.objects.get(is_default=True).pk
    ]


def test_a_windowed_campaigns_fused_decisions_are_not_replayed(
    owner: Membership, product: Product, tmp_path: Path, _models: dict[str, float]
) -> None:
    """ADR-0035: a fused decision read a window under its time's policy, even with one
    input, so the replay counts per-communication decisions alone, and says so."""
    campaign = create_campaign(
        actor=owner, product=product, name="Monthly", window_policy="monthly"
    )
    model = candidate(owner, tmp_path, name="shadowed")
    shadow(owner, campaign, model)
    start = timezone.now()
    for n, ref in enumerate(("ref-1", "ref-2")):
        text, score = HAND[ref]
        _models[ref] = score
        request = IngestRequest(
            text=f"Agent: About the card. {text} {ref.upper()}.",
            campaign_id=campaign.pk,
            phone=f"+91 98765 6200{n}",
            event_time=datetime(2026, 11, 3 + n, 9, 0, tzinfo=UTC),
        )
        process_communication(ingest(actor=owner, request=request).communication.pk)
    assert run_shadow_jobs() == ["scored"] * 2
    assert set(Decision.objects.filter(campaign=campaign).values_list("window_id", flat=True)) == {
        "2026-11"
    }

    shown = selectors.compare(
        selectors.Scope(owner.org, model, campaign, "", start, timezone.now(), None)
    )

    assert shown.fused_not_replayed is True
    assert (shown.coverage.count, shown.replayed, shown.unchanged) == (2, 0, 0)
    assert all(change.count == 0 for change in shown.changes)
    default = Campaign.objects.get(product=product, is_default=True)
    assert (
        selectors.compare(
            selectors.Scope(owner.org, model, default, "", start, timezone.now(), None)
        ).fused_not_replayed
        is False
    )
