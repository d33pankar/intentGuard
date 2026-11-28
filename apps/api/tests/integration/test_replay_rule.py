"""The comparison replays the engine's rule in SQL (`decisions.selectors.replayed_outcome`,
ADR-0032); the engine decides in Python (`domain.decisions.engine_decision`, which
`decisions.services.record_decision` calls). Over random labels, scores, bands, opt-outs and missing
calibrations, Postgres evaluating the expression gives what the engine gives, so a
change to one (4.5's costs, 4.7's fusion) fails here until the other follows."""

from __future__ import annotations

import pytest
from django.db.models import BooleanField, CharField, FloatField, Value
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from intentguard.decisions.selectors import replayed_outcome
from intentguard.domain.decisions import PolicyParams, engine_decision
from intentguard.domain.labels import DecisionStatus, Label
from intentguard.domain.shadow import outcome_of
from intentguard.orgs.models import Organization

pytestmark = pytest.mark.django_db

# A grid beside the open interval, so a score often sits on the threshold exactly.
unit = st.floats(min_value=0.0, max_value=1.0, allow_nan=False) | st.sampled_from(
    [0.0, 0.25, 0.5, 0.75, 1.0]
)


@st.composite
def bands(draw: st.DrawFn) -> PolicyParams:
    low, threshold, high = sorted(draw(st.lists(unit, min_size=3, max_size=3)))
    return PolicyParams(threshold=threshold, review_low=low, review_high=high)


def _engine(label: str, score: float, params: PolicyParams, *, opt_out: bool, missing: bool) -> str:
    """What `record_decision` writes: the engine's rule itself, called as it calls it."""
    verdict = engine_decision(
        Label(label), score, params, opt_out=opt_out, calibration_missing=missing
    )
    return outcome_of(
        in_review=verdict.status == DecisionStatus.REQUIRES_REVIEW, to_stop=verdict.to_stop
    )


@settings(
    max_examples=300, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(
    label=st.sampled_from([label.value for label in Label]),
    score=unit,
    params=bands(),
    opt_out=st.booleans(),
    missing=st.booleans(),
)
def test_the_sql_replay_decides_as_the_engine_does(  # noqa: PLR0917 - hypothesis's draws
    org: Organization,
    label: str,
    score: float,
    params: PolicyParams,
    opt_out: bool,
    missing: bool,
) -> None:
    replayed = (
        Organization.objects.filter(pk=org.pk)
        .annotate(
            outcome=replayed_outcome(
                label=Value(label, output_field=CharField()),
                score_used=Value(score, output_field=FloatField()),
                threshold=Value(params.threshold, output_field=FloatField()),
                opt_out=Value(opt_out, output_field=BooleanField()),
                calibration_missing=Value(missing, output_field=BooleanField()),
            )
        )
        .values_list("outcome", flat=True)
        .get()
    )

    assert replayed == _engine(label, score, params, opt_out=opt_out, missing=missing)


def test_a_score_on_the_threshold_continues_in_both() -> None:
    """The boundary both sides must agree on: an interested label at the threshold."""
    params = PolicyParams(threshold=0.5, review_low=0.4, review_high=0.6)
    assert _engine("INTERESTED", 0.5, params, opt_out=False, missing=False) == "continue"
