from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from django.db.models import (
    BooleanField,
    Case,
    Count,
    Exists,
    F,
    Max,
    Min,
    Model,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    TextField,
    Value,
    When,
    Window,
)
from django.db.models.functions import Cast, Concat, RowNumber, TruncMonth
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.communications.models import (
    UNGUARDED_ERROR_PREFIX,
    Assessment,
    Batch,
    BatchRecord,
    BatchStatus,
    Communication,
    CommunicationStatus,
    IngestedFile,
    RecordOutcome,
)
from intentguard.core.errors import NotFoundError
from intentguard.customers import selectors as customer_selectors
from intentguard.domain.windows import MONTHLY, ROLLING_30D, monthly_window
from intentguard.modelregistry.models import ModelStatus
from intentguard.orgs.models import Organization

# Everything a communication payload reads through a relation, in the same query:
# the campaign's product name is per row, and the create endpoints serialize the
# payload in the event loop, where a lazy load raises SynchronousOnlyOperation.
_PAYLOAD_RELATIONS = ("customer__merged_into", "campaign__product")


def communications_of(
    org: Organization,
    *,
    customer_mid: str | None = None,
    campaign_id: uuid.UUID | None = None,
    status: str | None = None,
    batch_id: uuid.UUID | None = None,
    channel: str | None = None,
) -> QuerySet[Communication]:
    qs = Communication.objects.for_org(org).select_related(*_PAYLOAD_RELATIONS)
    if batch_id is not None:
        qs = qs.filter(batch_id=batch_id)
    if channel:
        qs = qs.filter(channel=channel)
    if customer_mid:
        # The whole merge group: a merged customer's calls stay on its own rows.
        qs = qs.filter(customer_id__in=customer_selectors.merge_group_ids_of(org, customer_mid))
    if campaign_id is not None:
        qs = qs.filter(campaign_id=campaign_id)
    if status:
        qs = qs.filter(status=status)
    return qs


def communication_or_404(org: Organization, communication_id: uuid.UUID) -> Communication:
    communication = (
        Communication.objects.for_org(org)
        .select_related(*_PAYLOAD_RELATIONS)
        .filter(pk=communication_id)
        .first()
    )
    if communication is None:
        raise NotFoundError("Communication not found")
    return communication


def communication_by_key(org: Organization, idempotency_key: str) -> Communication | None:
    """The stored communication with this idempotency key (sent by the client or derived)."""
    return (
        Communication.objects.for_org(org)
        .select_related(*_PAYLOAD_RELATIONS)
        .filter(idempotency_key=idempotency_key)
        .first()
    )


def communication_by_keys(org: Organization, keys: Sequence[str]) -> Communication | None:
    """The stored communication holding one of these idempotency keys: the derived keys
    of a transcript for every customer of a merge group. Two members may have stored
    the same transcript before they were merged; the first stored answers."""
    return (
        Communication.objects.for_org(org)
        .select_related(*_PAYLOAD_RELATIONS)
        .filter(idempotency_key__in=list(keys))
        .order_by("created_at", "id")
        .first()
    )


def communication_by_ref(
    org: Organization, channel: str, interaction_ref: str
) -> Communication | None:
    """The stored communication with this interaction ref on the channel. Refs are
    stored stripped, and a ref is unique per organization and channel. A blank ref
    names nothing, since every communication without one has the blank ref."""
    ref = interaction_ref.strip()
    if not ref:
        return None
    return (
        Communication.objects.for_org(org)
        .select_related(*_PAYLOAD_RELATIONS)
        .filter(channel=channel, interaction_ref=ref)
        .first()
    )


def statuses_of(org: Organization, communication_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
    """The scoring status of each of these communications."""
    rows = (
        Communication.objects.for_org(org)
        .filter(pk__in=list(communication_ids))
        .values_list("pk", "status")
    )
    return dict(rows)


def latest_labels(
    org: Organization, communication_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """The label of each scored communication's latest assessment."""
    rows = (
        Assessment.objects.for_org(org)
        .filter(communication_id__in=list(communication_ids))
        .order_by("created_at")
        .values_list("communication_id", "label")
    )
    return dict(rows)  # oldest first, so each communication keeps its latest label


def assessments_of(communication: Communication) -> QuerySet[Assessment]:
    return (
        Assessment.objects.filter(communication=communication)
        .select_related("communication", "model_version")
        .order_by("-created_at")
    )


def latest_assessment(communication: Communication) -> Assessment | None:
    return assessments_of(communication).first()


# ---- windows (ADR-0035) ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WindowCandidate:
    """A window's candidate: the latest assessment of a scored communication, with its
    communication; `witness_only` when it is an opt-out the window holds by its receipt
    alone (its event time outside the window)."""

    assessment: Assessment
    witness_only: bool


def _pair_communications(
    org: Organization | uuid.UUID,
    customer_ids: Sequence[uuid.UUID],
    campaign_id: uuid.UUID,
    including: uuid.UUID | None,
) -> QuerySet[Communication]:
    """The scored communications of a merge group for a campaign, and `including` (the
    one being scored, whose status the same transaction sets)."""
    scored = Q(status=CommunicationStatus.SCORED)
    return Communication.objects.for_org(org).filter(
        scored | Q(pk=including) if including is not None else scored,
        customer_id__in=list(customer_ids),
        campaign_id=campaign_id,
    )


def _latest_assessment_of(field: str) -> Subquery:
    """A communication's latest assessment's `field`, as a correlated subquery (null when
    it has none)."""
    latest = Assessment.objects.filter(communication=OuterRef("pk")).order_by("-created_at", "-id")
    return Subquery(latest.values(field)[:1])


def held_by_event(start: datetime, end: datetime, *, end_inclusive: bool) -> Q:
    """A window holds a communication by its event time (`domain.windows.Window.contains`)."""
    return Q(event_time__gte=start) & (
        Q(event_time__lte=end) if end_inclusive else Q(event_time__lt=end)
    )


def held_by_receipt(start: datetime, receipt_until: datetime | None) -> Q:
    """The SQL twin of `domain.windows.holds_receipt`, its specification: received from
    the window's start, before `receipt_until` when given (a month's end); a rolling
    window holds every later receipt."""
    return Q(created_at__gte=start) & (
        Q(created_at__lt=receipt_until) if receipt_until is not None else Q()
    )


def case_communications(
    org: Organization | uuid.UUID,
    customer_ids: Sequence[uuid.UUID],
    campaign_id: uuid.UUID,
    *,
    start: datetime,
    end: datetime,
    end_inclusive: bool,
    receipt_until: datetime | None,
) -> QuerySet[Communication]:
    """A case's communications (slice 4.9): what the engine holds of the window
    (ADR-0035). The merge group's communications for the campaign whose event time is in
    the window, whatever their status, and the opt-outs it holds by their receipt (the
    same predicates as `window_assessments`' witness: an opt-out is effective on
    receipt), in time order (event time, then receipt, then id). What a person reads of
    the case, and what a version holds of it. Nothing marks why a text is in: an
    opt-out's text says what it says."""
    return (
        Communication.objects.for_org(org)
        .filter(customer_id__in=list(customer_ids), campaign_id=campaign_id)
        .annotate(opted_out=_latest_assessment_of("opt_out_detected"))
        .filter(
            held_by_event(start, end, end_inclusive=end_inclusive)
            | (held_by_receipt(start, receipt_until) & Q(opted_out=True))
        )
        .order_by("event_time", "created_at", "id")
    )


@dataclass(frozen=True, slots=True)
class Placement:
    """Where a communication sits: its customer, campaign, event time and receipt, and
    whether its latest assessment found an opt-out (which a window holds by receipt)."""

    communication_id: uuid.UUID
    customer_id: uuid.UUID
    campaign_id: uuid.UUID
    event_time: datetime
    received_at: datetime
    opted_out: bool


def placements(
    org: Organization | uuid.UUID, communication_ids: Iterable[uuid.UUID]
) -> list[Placement]:
    """Each communication's customer, campaign, event time and receipt, in one query:
    which cases it is in (the purge's receiver, slice 4.9)."""
    rows = (
        Communication.objects.for_org(org)
        .filter(pk__in=list(communication_ids))
        .annotate(opted_out=_latest_assessment_of("opt_out_detected"))
        .values_list("pk", "customer_id", "campaign_id", "event_time", "created_at", "opted_out")
    )
    return [Placement(*row[:5], opted_out=bool(row[5])) for row in rows]


def newest_event_time(
    org: Organization | uuid.UUID,
    customer_ids: Sequence[uuid.UUID],
    campaign_id: uuid.UUID,
    *,
    including: uuid.UUID | None = None,
) -> datetime | None:
    """The pair's newest event time over its scored communications and `including`:
    where a rolling window ends; None when it has none."""
    newest: datetime | None = _pair_communications(
        org, customer_ids, campaign_id, including
    ).aggregate(newest=Max("event_time"))["newest"]
    return newest


def unguarded_recent(
    *, since: datetime, after: tuple[datetime, uuid.UUID] | None, limit: int
) -> list[tuple[datetime, uuid.UUID, uuid.UUID]]:
    """Every organization's communications received since `since` that settled `failed`
    because the opt-out guard could not run (`UNGUARDED_ERROR_PREFIX`), oldest receipt
    first, after `after` (a keyset of receipt and id), at most `limit`, each with its
    organization: what the cutoff sweep's guard retry reads, through
    `ix_comm_unguarded_recent`. A system read across organizations (the caller is in
    system scope); each one is retried in its organization's scope, under its own row
    lock."""
    unguarded = Communication.objects.filter(
        status=CommunicationStatus.FAILED,
        error__startswith=UNGUARDED_ERROR_PREFIX,
        created_at__gte=since,
    )
    if after is not None:
        at, pk = after
        unguarded = unguarded.filter(Q(created_at__gt=at) | Q(created_at=at, pk__gt=pk))
    return list(
        unguarded.order_by("created_at", "pk").values_list("created_at", "pk", "org_id")[:limit]
    )


def first_received(
    org: Organization | uuid.UUID,
    customer_ids: Sequence[uuid.UUID],
    campaign_id: uuid.UUID,
    *,
    start: datetime,
    end: datetime,
    end_inclusive: bool,
) -> datetime | None:
    """When the first of the merge group's communications for the campaign whose event
    time is in the window was received (`created_at`), whatever its status: what a
    waiting window's cutoff counts from (slice 4.8). None when it holds none."""
    in_window = Q(event_time__gte=start) & (
        Q(event_time__lte=end) if end_inclusive else Q(event_time__lt=end)
    )
    first: datetime | None = (
        Communication.objects.for_org(org)
        .filter(in_window, customer_id__in=list(customer_ids), campaign_id=campaign_id)
        .aggregate(first=Min("created_at"))["first"]
    )
    return first


def windows_reached(
    org: Organization | uuid.UUID, customer_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, set[str]]:
    """The windows, by windowed campaign, that hold a scored communication of these
    customers: a month by its event time and, for an opt-out, by its receipt
    (`created_at`); a rolling campaign's one series. What a merge fuses again
    (ADR-0035): only the merged-away customers' evidence is new to the survivor's
    windows. Bounded by the months they were heard in, not by their communications."""
    scored = Communication.objects.for_org(org).filter(
        customer_id__in=list(customer_ids), status=CommunicationStatus.SCORED
    )
    reached: dict[uuid.UUID, set[str]] = {}
    rolling = scored.filter(campaign__window_policy=ROLLING_30D)
    for campaign_id in rolling.values_list("campaign_id", flat=True).distinct():
        reached.setdefault(campaign_id, set()).add(ROLLING_30D)
    monthly = scored.filter(campaign__window_policy=MONTHLY)
    months = monthly.annotate(month=TruncMonth("event_time", tzinfo=UTC)).values_list(
        "campaign_id", "month"
    )
    receipts = (
        monthly.filter(assessments__opt_out_detected=True)
        .annotate(month=TruncMonth("created_at", tzinfo=UTC))
        .values_list("campaign_id", "month")
    )
    for campaign_id, month in {*months.distinct(), *receipts.distinct()}:
        reached.setdefault(campaign_id, set()).add(monthly_window(month).id)
    return reached


def window_assessments(
    org: Organization | uuid.UUID,
    customer_ids: Sequence[uuid.UUID],
    campaign_id: uuid.UUID,
    *,
    start: datetime,
    end: datetime,
    end_inclusive: bool,
    per_channel: int,
    receipt_until: datetime | None,
    including: uuid.UUID | None,
) -> list[WindowCandidate]:
    """A window's candidates (ADR-0035), chosen in SQL so a window's reads and inputs
    stay bounded however many communications it holds: of the merge group's scored
    communications for the campaign whose event time is in the window (`including` too),
    each channel's newest `per_channel` with a usable score (a signal, and a guard's or
    an active model version's: ADR-0030), or its newest one when it has none; and the
    window's newest opt-out (its witness), in the window by its event
    time or by its receipt (`created_at` from the window's start, before
    `receipt_until` when given: a month's end; a rolling window holds every later
    receipt). Each the latest assessment of its communication, with the communication.
    Read under the effective customer's lock, which every writer of the pair's decisions
    takes, so the set cannot change before the version that reads it commits."""
    latest = Assessment.objects.filter(communication=OuterRef("pk")).order_by("-created_at", "-id")
    scored = (
        _pair_communications(org, customer_ids, campaign_id, including)
        .annotate(
            assessment_id=Subquery(latest.values("pk")[:1]),
            no_signal=Subquery(latest.values("insufficient_signal")[:1]),
            opted_out=Subquery(latest.values("opt_out_detected")[:1]),
            guard=Subquery(latest.values("guard")[:1]),
            model_status=Subquery(latest.values("model_version__status")[:1]),
        )
        .annotate(
            # The SQL twin of `domain.fusion.usable`, its specification.
            unusable=Case(
                When(
                    Q(no_signal=True) | (Q(guard="") & ~Q(model_status=ModelStatus.ACTIVE)),
                    then=True,
                ),
                default=False,
                output_field=BooleanField(),
            )
        )
    )
    in_window = held_by_event(start, end, end_inclusive=end_inclusive)
    ranked = (
        scored.filter(in_window, assessment_id__isnull=False)
        .annotate(
            rank=Window(
                RowNumber(),
                partition_by=[F("channel")],
                order_by=[
                    F("unusable").asc(),
                    F("event_time").desc(),
                    F("created_at").desc(),
                    F("id").desc(),
                ],
            )
        )
        .filter(Q(rank=1) | Q(rank__lte=per_channel, unusable=False))
        .values_list("assessment_id", flat=True)
    )
    received = held_by_receipt(start, receipt_until)
    witness = (
        scored.filter(in_window | received, opted_out=True, assessment_id__isnull=False)
        .order_by("-event_time", "-created_at", "-id")
        .values_list("assessment_id", "event_time")[:1]
    )
    chosen = set(ranked)
    by_receipt: set[uuid.UUID] = set()
    for assessment_id, event_time in witness:
        chosen.add(assessment_id)
        within = start <= event_time and (event_time <= end if end_inclusive else event_time < end)
        if not within:
            by_receipt.add(assessment_id)
    found = (
        Assessment.objects.for_org(org)
        .filter(pk__in=chosen)
        .select_related("communication", "model_version")
        .defer("evidence_structure", "communication__text", "communication__evidence_text")
        .order_by("pk")
    )
    return [WindowCandidate(a, a.pk in by_receipt) for a in found]


# ---- retention (ADR-0024) ----------------------------------------------------------


def expired_communications(org: Organization, *, before: datetime) -> QuerySet[Communication]:
    """Rows received before `before` whose text retention has not removed yet."""
    return Communication.objects.for_org(org).filter(
        created_at__lt=before, text_purged_at__isnull=True
    )


def parked_communications(org: Organization) -> QuerySet[Communication]:
    """Rows whose raw object a purge parked for deletion and has not deleted yet."""
    return Communication.objects.for_org(org).exclude(raw_object_pending_delete="")


def organizations_with_parked_objects() -> list[uuid.UUID]:
    return list(
        Communication.objects.exclude(raw_object_pending_delete="")
        .values_list("org_id", flat=True)
        .distinct()
    )


# ---- batches (ADR-0025) ---------------------------------------------------------------


def batches_of(
    org: Organization, *, status: str | None = None, source: str | None = None
) -> QuerySet[Batch]:
    qs = Batch.objects.for_org(org)
    if status:
        qs = qs.filter(status=status)
    if source:
        qs = qs.filter(source=source)
    return qs


def batch_or_404(org: Organization, batch_id: uuid.UUID) -> Batch:
    batch = Batch.objects.for_org(org).filter(pk=batch_id).first()
    if batch is None:
        raise NotFoundError("Batch not found")
    return batch


def records_of(batch: Batch, *, outcome: str | None = None) -> QuerySet[BatchRecord]:
    """A batch's records in file order (staging gives them time-ordered ids)."""
    qs = BatchRecord.objects.for_org(batch.org_id).filter(batch=batch)
    if outcome:
        qs = qs.filter(outcome=outcome)
    return qs


def record_for_ingest(record_id: uuid.UUID) -> BatchRecord | None:
    """A record with everything its job reads: the batch, the organization, and who
    the batch acts for."""
    return (
        BatchRecord.objects.select_related(
            "batch", "batch__org", "batch__created_by", "batch__api_key__org"
        )
        .filter(pk=record_id)
        .first()
    )


def has_pending_work(batch_id: uuid.UUID) -> bool:
    """A record still to ingest, or a communication it created still to score: two
    probes of partial indexes (`ix_batchrecord_pending`, `ix_comm_batch_pending`)."""
    return (
        BatchRecord.objects.filter(batch_id=batch_id, outcome=RecordOutcome.PENDING).exists()
        or Communication.objects.filter(
            batch_id=batch_id, status=CommunicationStatus.PENDING
        ).exists()
    )


@dataclass(frozen=True, slots=True)
class BatchProgress:
    """A batch's records by outcome and its communications by scoring status."""

    records: dict[str, int] = field(default_factory=dict)
    scoring: dict[str, int] = field(default_factory=dict)

    def record_counts(self) -> dict[str, int]:
        return {outcome: self.records.get(outcome, 0) for outcome in RecordOutcome.values}

    def scoring_counts(self) -> dict[str, int]:
        return {status: self.scoring.get(status, 0) for status in CommunicationStatus.values}


def progress_of(batch_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, BatchProgress]:
    """The progress of each batch, in two grouped queries for any number of batches."""
    records: dict[uuid.UUID, dict[str, int]] = {pk: {} for pk in batch_ids}
    scoring: dict[uuid.UUID, dict[str, int]] = {pk: {} for pk in batch_ids}
    for by_outcome in (
        BatchRecord.objects.filter(batch_id__in=batch_ids)
        .values("batch_id", "outcome")
        .annotate(n=Count("id"))
        .order_by()
    ):
        records[by_outcome["batch_id"]][by_outcome["outcome"]] = by_outcome["n"]
    for by_status in (
        Communication.objects.filter(batch_id__in=batch_ids)
        .values("batch_id", "status")
        .annotate(n=Count("id"))
        .order_by()
    ):
        scoring[by_status["batch_id"]][by_status["status"]] = by_status["n"]
    return {pk: BatchProgress(records=records[pk], scoring=scoring[pk]) for pk in batch_ids}


def last_activity(batch: Batch) -> datetime | None:
    """When the last of the batch's records or communications became final."""
    record_at = BatchRecord.objects.filter(batch=batch).aggregate(at=Max("finished_at"))["at"]
    scored_at = Communication.objects.filter(batch=batch).aggregate(at=Max("updated_at"))["at"]
    moments = [moment for moment in (record_at, scored_at) if moment is not None]
    return max(moments) if moments else None


def batch_id_of(communication_id: uuid.UUID) -> uuid.UUID | None:
    return (
        Communication.objects.filter(pk=communication_id).values_list("batch_id", flat=True).first()
    )


def expired_staged_records(org: Organization, *, before: datetime) -> QuerySet[BatchRecord]:
    """Staged records past the window that still hold text or a member's name."""
    return (
        BatchRecord.objects.for_org(org)
        .filter(created_at__lt=before)
        .filter(Q(payload__isnull=False) | ~Q(member=""))
    )


def named_batches(org: Organization, *, before: datetime) -> QuerySet[Batch]:
    return Batch.objects.for_org(org).filter(created_at__lt=before).exclude(source_name="")


def _unattended[M: Model](queryset: QuerySet[M], prefix: str) -> list[uuid.UUID]:
    """The ids of the rows no job is waiting for or running: a job's key is
    `<prefix><row id>`, its queueing lock while it waits and its lock while it runs, and
    each has a partial unique index for its status, so the two probes are index
    lookups."""
    keyed = queryset.annotate(job_key=Concat(Value(prefix), Cast("pk", TextField())))
    waiting = ProcrastinateJob.objects.filter(status="todo", queueing_lock=OuterRef("job_key"))
    running = ProcrastinateJob.objects.filter(status="doing", lock=OuterRef("job_key"))
    return list(keyed.filter(~Exists(waiting), ~Exists(running)).values_list("pk", flat=True))


def orphaned_records(batch_id: uuid.UUID, *, key_prefix: str) -> list[uuid.UUID]:
    """A batch's pending records whose job is gone: a final failure that could not be
    written, a job removed by hand."""
    pending = BatchRecord.objects.filter(batch_id=batch_id, outcome=RecordOutcome.PENDING)
    return _unattended(pending, key_prefix)


def orphaned_scoring(batch_id: uuid.UUID, *, key_prefix: str) -> list[uuid.UUID]:
    """A batch's communications waiting for scoring with no scoring job."""
    pending = Communication.objects.filter(batch_id=batch_id, status=CommunicationStatus.PENDING)
    return _unattended(pending, key_prefix)


def failed_scoring(
    *, org: Organization | None = None, since: datetime | None = None
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Communications outside batches whose scoring failed and whose text is still
    there, by organization, oldest first: what an operator may score again (ADR-0026;
    a batch's are retried with the batch)."""
    failed = Communication.objects.filter(
        status=CommunicationStatus.FAILED, text__isnull=False, batch__isnull=True
    )
    if org is not None:
        failed = failed.for_org(org)
    if since is not None:
        failed = failed.filter(updated_at__gte=since)
    grouped: dict[uuid.UUID, list[uuid.UUID]] = {}
    for org_id, pk in failed.order_by("org_id", "created_at").values_list("org_id", "pk"):
        grouped.setdefault(org_id, []).append(pk)
    return grouped


def batches_with_failed_scoring(
    *, org: Organization | None = None, since: datetime | None = None
) -> int:
    """How many batches hold a communication whose scoring failed and whose text is still
    there: what `retry_failed_scoring` leaves to `batches_retry`."""
    failed = Communication.objects.filter(
        status=CommunicationStatus.FAILED, text__isnull=False, batch__isnull=False
    )
    if org is not None:
        failed = failed.for_org(org)
    if since is not None:
        failed = failed.filter(updated_at__gte=since)
    return failed.values("batch_id").distinct().count()


def processing_batches() -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Every organization's processing batches, each with its organization: the batch
    sweep's selection, read in system scope."""
    return list(Batch.objects.filter(status=BatchStatus.PROCESSING).values_list("pk", "org_id"))


def stale_open_batches(*, before: datetime) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Every organization's batches left open since before `before`, each with its
    organization: the sweep's second selection, read in system scope."""
    return list(
        Batch.objects.filter(status=BatchStatus.OPEN, created_at__lt=before).values_list(
            "pk", "org_id"
        )
    )


# ---- whose a job's entity is (ADR-0039) --------------------------------------------------
# The one read a job makes in system scope: the organization of the entity it is for, so
# its body can run in that organization's scope (`core.task_scope.per_entity`).


def organization_of_communication(communication_id: uuid.UUID) -> uuid.UUID | None:
    return (
        Communication.objects.filter(pk=communication_id).values_list("org_id", flat=True).first()
    )


def organization_of_batch_record(record_id: uuid.UUID) -> uuid.UUID | None:
    return BatchRecord.objects.filter(pk=record_id).values_list("org_id", flat=True).first()


def pending_record_ids(batch: Batch) -> list[uuid.UUID]:
    return list(
        BatchRecord.objects.filter(batch=batch, outcome=RecordOutcome.PENDING)
        .order_by("position")
        .values_list("pk", flat=True)
    )


# ---- the inbox manifest (ADR-0027) ------------------------------------------------------------

VERSION_CHUNK = 5_000  # key hashes per query


def seen_file_versions(
    org: Organization, versions: Sequence[tuple[str, str]]
) -> set[tuple[str, str]]:
    """Which of these file versions (key hash, etag) the inbox manifest already holds."""
    return _file_versions(IngestedFile.objects.for_org(org), versions)


def first_seen(
    org: Organization, versions: Sequence[tuple[str, str]]
) -> dict[tuple[str, str], datetime]:
    """When discovery first saw each of these versions it holds: what retention ages an
    inbox file by."""
    wanted = set(versions)
    hashes = sorted({key for key, _ in wanted})
    found: dict[tuple[str, str], datetime] = {}
    for start in range(0, len(hashes), VERSION_CHUNK):
        rows = IngestedFile.objects.for_org(org).filter(
            key_sha256__in=hashes[start : start + VERSION_CHUNK]
        )
        for key, etag, created in rows.values_list("key_sha256", "etag", "created_at"):
            if (str(key), str(etag)) in wanted:
                found[(str(key), str(etag))] = created
    return found


def _file_versions(
    rows: QuerySet[IngestedFile], versions: Sequence[tuple[str, str]]
) -> set[tuple[str, str]]:
    wanted = set(versions)
    hashes = sorted({key for key, _ in wanted})
    found: set[tuple[str, str]] = set()
    for start in range(0, len(hashes), VERSION_CHUNK):
        chunk = hashes[start : start + VERSION_CHUNK]
        found.update(
            (str(key), str(etag))
            for key, etag in rows.filter(key_sha256__in=chunk).values_list("key_sha256", "etag")
        )
    return found & wanted


def named_files(org: Organization, *, before: datetime) -> QuerySet[IngestedFile]:
    """Manifest rows first seen before `before` that still hold a name: retention's."""
    return IngestedFile.objects.for_org(org).filter(created_at__lt=before).exclude(name="")


def inbox_files(org: Organization) -> QuerySet[IngestedFile]:
    """The files discovery saw (`inbox_files_list` pages them newest first)."""
    return IngestedFile.objects.for_org(org)


# ---- LLM calls (ADR-0036): a module of this package, its names bound here -------------------
from intentguard.communications.selectors import llm as _llm  # noqa: E402

calls_today = _llm.calls_today
cap_used_today = _llm.cap_used_today
reserved_today = _llm.reserved_today
calls_today_by_credential = _llm.calls_today_by_credential
customer_id_of = _llm.customer_id_of
remote_scored_ids = _llm.remote_scored_ids
utc_day_start = _llm.utc_day_start

# ---- shadow scoring (ADR-0032): a module of this package, its names bound here ----------------
from intentguard.communications.selectors import shadow as _shadow  # noqa: E402

shadow_assessments_of = _shadow.shadow_assessments_of
communication_for_shadow = _shadow.communication_for_shadow
primary_assessment = _shadow.primary_assessment
scored_assessments = _shadow.scored_assessments
shadow_pairs = _shadow.shadow_pairs
MODEL_JUDGED = _shadow.MODEL_JUDGED
shadow_score_used = _shadow.shadow_score_used
shadowed_styles = _shadow.shadowed_styles

# ---- backfills (slice 4.11): a module of this package, its names bound here -----------------
from intentguard.communications.selectors import backfills as _backfills  # noqa: E402

backfill_by_id = _backfills.backfill_by_id
organization_of_backfill = _backfills.organization_of_backfill
backfill_or_404 = _backfills.backfill_or_404
backfill_candidates = _backfills.candidates
backfills_of_model = _backfills.backfills_of_model
running_backfill = _backfills.running_backfill
unsettled_batches = _backfills.unsettled_batches
communications_by_id = _backfills.communications_by_id
communications_for_estimate = _backfills.communications_for_estimate
shadowed_among = _backfills.shadowed_among
waiting_shadow_jobs_among = _backfills.waiting_shadow_jobs_among
