"""Research runs (ADR-0028), for researchers: the project's runs and the organization's
own. Session only, read-only, `research.manage`; runs are written by the command
line, never through the API.

The comparison of a shadowed model with the active one (ADR-0032) is this slice's too,
served under `/models/{model_id}/comparison` (`comparison_router`, mounted beside the
registry's own router, as the inbox's endpoints are served under `/orgs`)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from django.http import HttpRequest
from django.utils import timezone
from ninja import Query, Router
from ninja.throttling import BaseThrottle

from intentguard.catalog import selectors as catalog_selectors
from intentguard.core.auth import session_auth
from intentguard.core.envelope import Envelope, ok
from intentguard.core.errors import FieldError, InvalidInputError
from intentguard.core.pagination import paginate
from intentguard.core.throttling import ActorRateThrottle
from intentguard.domain.auth import Permission
from intentguard.experiments import selectors
from intentguard.experiments.schemas import (
    ComparisonOut,
    DisagreementPage,
    ExperimentRunDetailOut,
    ExperimentRunPage,
    HypothesesOut,
)
from intentguard.modelregistry import selectors as model_selectors
from intentguard.modelregistry import services as model_services
from intentguard.orgs.context import current_membership
from intentguard.orgs.services import require

router = Router(tags=["experiments"], auth=session_auth)
comparison_router = Router(tags=["models"], auth=session_auth)
READ: list[BaseThrottle] = [ActorRateThrottle("read")]
COMPARISON_DAYS = 30  # the period when the request names none: the last 30 days
LABEL = r"^(INTERESTED|UNCERTAIN|DISENGAGED)$"


@router.get(
    "/hypotheses",
    response=Envelope[HypothesesOut],
    throttle=READ,
    operation_id="experiments_hypotheses",
    summary="The thesis hypotheses' verdicts, primary figures and runs (research.manage)",
    description=(
        "H1, H2 and H3 as the protocols read them, per dataset version: each verdict "
        "with its primary figure, 95% interval and `n`, and the runs behind it. The "
        "project's data, the same for every organization, from committed files checked "
        "against the run exports; a provisional version's verdicts say provisional."
    ),
)
def list_hypotheses(request: HttpRequest) -> Envelope[HypothesesOut]:
    require(current_membership(request), Permission.RESEARCH_MANAGE)
    return ok(HypothesesOut(items=selectors.hypotheses()))  # type: ignore[arg-type]


@router.get(
    "/runs",
    response=Envelope[ExperimentRunPage],
    throttle=READ,
    operation_id="experiment_runs_list",
    summary="Experiment runs, newest first (research.manage)",
)
def list_runs(
    request: HttpRequest,
    name: str | None = Query(default=None, max_length=120),
    kind: str | None = Query(default=None, pattern=r"^(eval|train|calibrate|threshold|fusion)$"),
    split: str | None = Query(default=None, pattern=r"^(train|val|test)$"),
    purpose: str | None = Query(default=None, pattern=r"^(selection|final|reproduction)$"),
    model: str | None = Query(default=None, max_length=64),
    model_version_id: uuid.UUID | None = Query(
        default=None,
        description="Only the runs that name this model version (a promotion's evidence)",
    ),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[ExperimentRunPage]:
    membership = require(current_membership(request), Permission.RESEARCH_MANAGE)
    queryset = selectors.runs_visible_to(
        membership.org,
        name=name,
        kind=kind,
        split=split,
        purpose=purpose,
        model=model,
        model_version_id=model_version_id,
    )
    page = paginate(queryset, cursor=cursor, limit=limit)
    return ok(ExperimentRunPage(items=page.items, next_cursor=page.next_cursor))  # type: ignore[arg-type]


@router.get(
    "/runs/{run_id}",
    response=Envelope[ExperimentRunDetailOut],
    throttle=READ,
    operation_id="experiment_runs_get",
    summary="One run with its metrics, intervals and per-item rows: ids, labels and scores",
)
def get_run(request: HttpRequest, run_id: uuid.UUID) -> Envelope[ExperimentRunDetailOut]:
    membership = require(current_membership(request), Permission.RESEARCH_MANAGE)
    return ok(ExperimentRunDetailOut.from_orm(selectors.run_or_404(membership.org, run_id)))


# ---- the comparison of a shadowed model (ADR-0032) ---------------------------------------


def _aware(moment: datetime | None) -> datetime | None:
    """A time without a zone is read as UTC."""
    if moment is None or timezone.is_aware(moment):
        return moment
    return moment.replace(tzinfo=UTC)


def _period(start: datetime | None, end: datetime | None) -> tuple[datetime, datetime]:
    """[from, to): the last 30 days by default; one that cannot be computed (a `to` in
    the first month of year 1) or runs backwards is a 422."""
    end = _aware(end) or timezone.now()
    try:
        start = _aware(start) or end - timedelta(days=COMPARISON_DAYS)
    except OverflowError:
        raise InvalidInputError(
            "The period starts before the calendar does",
            fields=[
                FieldError("to", f"give a `from`, or a `to` at least {COMPARISON_DAYS} days in")
            ],
        ) from None
    if start >= end:
        raise InvalidInputError(
            "The period ends before it starts", fields=[FieldError("from", "must be before to")]
        )
    return start, end


def _scope(
    request: HttpRequest,
    model_id: uuid.UUID,
    campaign_id: uuid.UUID,
    period: tuple[datetime | None, datetime | None],
    prompt_style: str | None,
    active_model_id: uuid.UUID | None,
) -> selectors.Scope:
    """The caller's model and active model (ones it may read), its own campaign, the
    period and the prompt style (the model's own default when none)."""
    membership = require(current_membership(request), Permission.RESEARCH_MANAGE)
    org = membership.org
    model = model_selectors.model_or_404(org, model_id)
    active = None if active_model_id is None else model_selectors.model_or_404(org, active_model_id)
    campaign = catalog_selectors.campaign_or_404(org, campaign_id)
    start, end = _period(*period)
    try:
        style = model_services.check_prompt_style(model, prompt_style or None) or ""
    except InvalidInputError as exc:
        raise InvalidInputError(
            "The model takes no such prompt style", fields=[FieldError("prompt_style", str(exc))]
        ) from None
    return selectors.Scope(org, model, campaign, style, start, end, active)


ACTIVE_MODEL = "Only the calls this model decided (null: every model that decided some)"


@comparison_router.get(
    "/{model_id}/comparison",
    response=Envelope[ComparisonOut],
    throttle=READ,
    operation_id="models_compare",
    summary="A shadowed model beside the active one on a campaign (research.manage)",
    description=(
        "Over the campaign's calls decided in [`from`, `to`) (the last 30 days by default; "
        "a time without a zone is UTC) by another model or style than the shadowed one's "
        "(`self_scored` counts the rest), optionally by one `active_model_id`, in "
        "`prompt_style` (the model's own default when blank): who decided them "
        "(`active_models`), coverage, agreement with its Wilson interval and the confusion "
        "of labels over the calls both models judged (`guard_decided` counts the rest), "
        "the decisions that would change when each call's one engine decision is replayed "
        "with the shadowed model's label and score under the same policy (continue to "
        "stop first), each model's accuracy against people per label source (annotation, "
        "review, override), and per scenario and style an annotation tagged. Counts only, "
        "never text (ADR-0032)."
    ),
)
def compare_model(
    request: HttpRequest,
    model_id: uuid.UUID,
    campaign_id: uuid.UUID = Query(...),
    start: datetime | None = Query(default=None, alias="from"),
    end: datetime | None = Query(default=None, alias="to"),
    prompt_style: str | None = Query(default=None, max_length=32),
    active_model_id: uuid.UUID | None = Query(default=None, description=ACTIVE_MODEL),
) -> Envelope[ComparisonOut]:
    scope = _scope(request, model_id, campaign_id, (start, end), prompt_style, active_model_id)
    return ok(ComparisonOut.from_orm(selectors.compare(scope)))


@comparison_router.get(
    "/{model_id}/comparison/disagreements",
    response=Envelope[DisagreementPage],
    throttle=READ,
    operation_id="models_compare_disagreements",
    summary="The communications the two models labelled apart, newest first (research.manage)",
    description=(
        "A keyset page over the comparison's scope: communication ids, both labels and "
        "scores, never text. `active_label` and `candidate_label` narrow it to one cell "
        "of the confusion."
    ),
)
def list_disagreements(
    request: HttpRequest,
    model_id: uuid.UUID,
    campaign_id: uuid.UUID = Query(...),
    start: datetime | None = Query(default=None, alias="from"),
    end: datetime | None = Query(default=None, alias="to"),
    prompt_style: str | None = Query(default=None, max_length=32),
    active_model_id: uuid.UUID | None = Query(default=None, description=ACTIVE_MODEL),
    active_label: str | None = Query(default=None, pattern=LABEL),
    candidate_label: str | None = Query(default=None, pattern=LABEL),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[DisagreementPage]:
    scope = _scope(request, model_id, campaign_id, (start, end), prompt_style, active_model_id)
    rows = selectors.disagreements(
        scope, active_label=active_label, candidate_label=candidate_label
    )
    page = paginate(rows, cursor=cursor, limit=limit)
    return ok(DisagreementPage(items=page.items, next_cursor=page.next_cursor))  # type: ignore[arg-type]
