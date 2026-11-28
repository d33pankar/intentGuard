"""Communications (one transcript each), the append-only assessments models write
for them, and the batches that bring many communications in at once (ADR-0025).
Text is nullable: retention purges it and keeps the hash."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from intentguard.core.models import OrgScopedModel
from intentguard.domain.shadow import evidence_key
from intentguard.domain.signals import Evidence, join_evidence
from intentguard.orgs.models import DataOrigin


class Channel(models.TextChoices):
    CALL = "call", "Call"
    EMAIL = "email", "Email"
    CHAT = "chat", "Chat"
    FORM = "form", "Form"


class Source(models.TextChoices):
    UI = "ui", "Web app"
    API = "api", "API"
    BATCH = "batch", "Batch"


class CommunicationStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    SCORED = "scored", "Scored"
    FAILED = "failed", "Failed"
    SKIPPED = "skipped", "Skipped"


# The error a communication settles `failed` with when its scoring failed for good and the
# opt-out guard could not run either (slice 4.8): a fixed code before the plain error, so
# the cutoff sweep runs the guard again (`decisions.services.unscored.retry_guard`).
UNGUARDED_ERROR_PREFIX = "unguarded: "


class Communication(OrgScopedModel):
    customer = models.ForeignKey(
        "customers.Customer", on_delete=models.PROTECT, related_name="communications"
    )
    campaign = models.ForeignKey(
        "catalog.Campaign", on_delete=models.PROTECT, related_name="communications"
    )
    channel = models.CharField(max_length=16, choices=Channel.choices, default=Channel.CALL)
    interaction_ref = models.CharField(max_length=200, blank=True)
    idempotency_key = models.CharField(max_length=128)
    event_time = models.DateTimeField(db_index=True)
    # A date alone is stored as midnight UTC of that day; this says no time was given.
    event_date_only = models.BooleanField(
        default=False, help_text="The source gave a date of call without a time."
    )
    source = models.CharField(max_length=16, choices=Source.choices, default=Source.API)
    # null means purged by retention, which is different from an empty transcript.
    text = models.TextField(null=True, blank=True)  # noqa: DJ001
    text_sha256 = models.CharField(max_length=64)
    text_chars = models.PositiveIntegerField(default=0)
    raw_object_key = models.CharField(max_length=512, blank=True)
    raw_filename = models.CharField(max_length=255, blank=True)
    raw_content_type = models.CharField(max_length=100, blank=True)
    raw_size = models.PositiveIntegerField(default=0)
    # Retention and masking (ADR-0024). The evidence text of this communication's
    # assessments, keyed by assessment id ({"excerpt": ..., "quotes": [...]} each), and of
    # its shadow assessments under `shadow:<id>` (ADR-0032): the one mutable home of
    # quoted text, emptied by the purge together with `text`.
    evidence_text = models.JSONField(default=dict, blank=True)
    text_purged_at = models.DateTimeField(null=True, blank=True)
    # The raw object's key between the purge transaction and the delete that follows it.
    raw_object_pending_delete = models.CharField(max_length=512, blank=True)
    masked = models.BooleanField(default=False)  # stored with phones and emails masked
    # Whether a real customer or an invention wrote it: the organization's `data_origin`
    # when it was ingested, stamped once and never changed (ADR-0029). Labelled examples,
    # dataset versions and exports read this stamp, not the organization's flag.
    origin = models.CharField(max_length=16, choices=DataOrigin.choices, default=DataOrigin.REAL)
    # The batch whose record created this communication (ADR-0025); null for single uploads.
    batch = models.ForeignKey(
        "Batch", on_delete=models.PROTECT, null=True, blank=True, related_name="communications"
    )
    requested_model = models.CharField(max_length=64, blank=True)
    # The model version settled at ingest (ADR-0030): the request's, else the campaign's
    # current policy's, else the default. The worker scores with exactly this version,
    # or fails the job when it is no longer active. Null for communications ingested
    # before slice 4.2, which resolve `requested_model` by name.
    requested_model_version = models.ForeignKey(
        "modelregistry.ModelVersion",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    requested_prompt_style = models.CharField(max_length=32, blank=True)
    # The guard set this communication is read with (ADR-0037): settled at ingest from
    # `GUARD_SET` and written once, as `requested_model_version` is. The worker, a shadow job, a
    # retry and a provider batch use this name, never their own process's setting, so a rollout
    # with mixed settings decides each communication by the set that routed it. Rows from before
    # guard sets were read by `v1` (`ADD COLUMN ... DEFAULT 'v1'`).
    guard_set = models.CharField(max_length=16, default="v1", db_default="v1")
    metadata = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=16, choices=CommunicationStatus.choices, default=CommunicationStatus.PENDING
    )
    error = models.CharField(max_length=500, blank=True)
    scored_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["org", "idempotency_key"], name="uniq_communication_org_idempotency"
            ),
            models.UniqueConstraint(
                fields=["org", "channel", "interaction_ref"],
                condition=~models.Q(interaction_ref=""),
                name="uniq_communication_org_channel_ref",
            ),
            models.CheckConstraint(
                condition=models.Q(origin__in=DataOrigin.values), name="ck_communication_origin"
            ),
        ]
        indexes = [
            models.Index(fields=["org", "customer", "-created_at"]),
            models.Index(fields=["org", "campaign", "status"]),
            # The purge's two scans (ADR-0024): what is left to empty, oldest first, and
            # the raw objects parked for deletion. Both partial, so they stay small.
            models.Index(
                fields=["org", "created_at", "id"],
                name="ix_comm_unpurged_by_age",
                condition=models.Q(text_purged_at__isnull=True),
            ),
            models.Index(
                fields=["org"],
                name="ix_comm_parked_objects",
                condition=~models.Q(raw_object_pending_delete=""),
            ),
            # A batch is complete once none of its communications waits for scoring:
            # one probe of this index (ADR-0025).
            models.Index(
                fields=["batch"],
                name="ix_comm_batch_pending",
                condition=models.Q(status="pending", batch__isnull=False),
            ),
            # The cutoff sweep's backstop (slice 4.8): recent communications that will not
            # be scored, in keyset order. Partial, so it holds the failed and skipped only.
            models.Index(
                fields=["created_at", "id"],
                name="ix_comm_unscored_recent",
                condition=models.Q(status__in=["failed", "skipped"]),
            ),
            # The sweep's guard retry: failures whose opt-out guard could not run.
            models.Index(
                fields=["created_at", "id"],
                name="ix_comm_unguarded_recent",
                condition=models.Q(status="failed", error__startswith=UNGUARDED_ERROR_PREFIX),
            ),
        ]
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.channel} {self.pk}"

    @property
    def has_text(self) -> bool:
        return self.text is not None

    @property
    def has_raw(self) -> bool:
        return bool(self.raw_object_key)

    # The numbers a channel keeps in `metadata` (ADR-0034), read for their channel only
    # and only when they are whole numbers.
    @property
    def form_rating(self) -> int | None:
        return self._channel_number(Channel.FORM, "rating")

    @property
    def form_max_rating(self) -> int | None:
        return self._channel_number(Channel.FORM, "max_rating")

    @property
    def email_attachments(self) -> int | None:
        return self._channel_number(Channel.EMAIL, "attachments")

    @property
    def email_quoted_lines(self) -> int | None:
        return self._channel_number(Channel.EMAIL, "quoted_lines")

    def _channel_number(self, channel: str, key: str) -> int | None:
        if self.channel != channel or not isinstance(self.metadata, dict):
            return None
        values = self.metadata.get(channel)
        value = values.get(key) if isinstance(values, dict) else None
        return value if isinstance(value, int) and not isinstance(value, bool) else None


class Assessment(OrgScopedModel):
    """One model's output for one communication. Append-only (ADR-0008)."""

    communication = models.ForeignKey(
        Communication, on_delete=models.PROTECT, related_name="assessments"
    )
    model_version = models.ForeignKey(
        "modelregistry.ModelVersion", on_delete=models.PROTECT, related_name="+"
    )
    policy = models.ForeignKey("catalog.Policy", on_delete=models.PROTECT, related_name="+")
    prompt_style = models.CharField(max_length=32, blank=True)
    scored_scope = models.CharField(max_length=16)
    label = models.CharField(max_length=16)
    score = models.FloatField()
    calibrated_score = models.FloatField(null=True, blank=True)
    guard = models.CharField(max_length=16, blank=True)
    # The guard set that read the text (ADR-0037): `v1`, the English rules, or `v2`, which adds
    # the Hindi ones. A row from before guard sets was read by `v1` (`ADD COLUMN ... DEFAULT`,
    # never a backfill: the table is append-only).
    guard_set = models.CharField(max_length=16, default="v1", db_default="v1")
    insufficient_signal = models.BooleanField(default=False)
    opt_out_detected = models.BooleanField(default=False)
    # Schema 2 (ADR-0024): the structure only (verdict, guard, prompt, the cues' words,
    # speakers and strengths); the quotes and the excerpt live in
    # `Communication.evidence_text` under this assessment's id. Rows written before 2.8
    # (schema 1) still carry their quotes here. The column keeps its name.
    evidence_structure = models.JSONField(default=dict, blank=True, db_column="evidence")
    latency_ms = models.PositiveIntegerField(default=0)

    class Meta:
        indexes = [models.Index(fields=["org", "communication", "-created_at"])]
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.label} {self.score:.2f} ({self.model_version_id})"

    @property
    def evidence(self) -> Evidence:
        """The evidence as the API shows it: the structure joined with its text, or
        redacted (empty quotes and excerpt) once retention removed the text."""
        text = self.communication.evidence_text.get(str(self.pk))
        return join_evidence(self.evidence_structure, text)


class ShadowAssessment(OrgScopedModel):
    """Another model version's output for a communication the active model already
    scored (ADR-0032). Append-only. No decision reads it: `decisions_decisioninput`
    points at `communications_assessment` only, and every reader of assessments reads
    that table alone. `primary` is the assessment it shadows; `policy` the band that made
    its label, the policy version that decision read."""

    communication = models.ForeignKey(
        Communication, on_delete=models.PROTECT, related_name="shadow_assessments"
    )
    model_version = models.ForeignKey(
        "modelregistry.ModelVersion", on_delete=models.PROTECT, related_name="+"
    )
    policy = models.ForeignKey("catalog.Policy", on_delete=models.PROTECT, related_name="+")
    primary = models.ForeignKey(Assessment, on_delete=models.PROTECT, related_name="shadows")
    prompt_style = models.CharField(max_length=32, blank=True)
    scored_scope = models.CharField(max_length=16)
    label = models.CharField(max_length=16)
    score = models.FloatField()
    calibrated_score = models.FloatField(null=True, blank=True)
    # The score the band read (ADR-0031): `calibrated` only when the policy reads
    # calibrated scores and the shadowed version has a calibration for the style.
    score_kind = models.CharField(max_length=16, default="raw")
    # A calibrated policy met a version with no calibration for the style: the label is
    # the raw score's, and a decision would have gone to review.
    calibration_missing = models.BooleanField(default=False)
    guard = models.CharField(max_length=16, blank=True)
    guard_set = models.CharField(max_length=16, default="v1", db_default="v1")  # as above
    insufficient_signal = models.BooleanField(default=False)
    opt_out_detected = models.BooleanField(default=False)
    # The structure only; the quotes and the excerpt live in the communication's
    # `evidence_text` under `shadow:<id>` (`domain.shadow.evidence_key`), purged with it.
    evidence_structure = models.JSONField(default=dict, blank=True, db_column="evidence")
    latency_ms = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["communication", "model_version", "prompt_style"],
                name="uniq_shadowassessment_model_style",
            ),
            models.CheckConstraint(
                condition=models.Q(label__in=["INTERESTED", "UNCERTAIN", "DISENGAGED"]),
                name="ck_shadowassessment_label",
            ),
            models.CheckConstraint(
                condition=models.Q(score_kind__in=["raw", "calibrated"]),
                name="ck_shadowassessment_score_kind",
            ),
        ]
        indexes = [
            models.Index(
                fields=["org", "model_version", "-created_at"], name="ix_shadow_org_model_created"
            )
        ]
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"shadow {self.label} {self.score:.2f} ({self.model_version_id})"

    @property
    def score_used(self) -> float:
        """The score the label was read from."""
        if self.score_kind == "calibrated" and self.calibrated_score is not None:
            return self.calibrated_score
        return self.score

    @property
    def evidence(self) -> Evidence:
        """The structure joined with its text, or redacted once retention removed it."""
        text = self.communication.evidence_text.get(evidence_key(self.pk))
        return join_evidence(self.evidence_structure, text)


# ---- batches (ADR-0025) ---------------------------------------------------------------


class BatchSource(models.TextChoices):
    API = "api", "API"
    UPLOAD = "upload", "Upload"
    DISCOVERY = "discovery", "Inbox"


class BatchFormat(models.TextChoices):
    JSON = "json", "JSON records"
    JSONL = "jsonl", "JSON Lines file"
    CSV = "csv", "CSV file"
    ZIP = "zip", "Zip of .txt files"
    TXT = "txt", "Text files"


class BatchStatus(models.TextChoices):
    OPEN = "open", "Open"  # takes records (the JSON flow), not yet finalized
    PROCESSING = "processing", "Processing"
    COMPLETED = "completed", "Completed"
    CANCELLED = "cancelled", "Cancelled"
    EXPIRED = "expired", "Expired"  # left open past the limit, never finalized
    FAILED = "failed", "Failed"  # its file could not be read at all


TERMINAL_BATCH_STATUSES = (
    BatchStatus.COMPLETED,
    BatchStatus.CANCELLED,
    BatchStatus.EXPIRED,
    BatchStatus.FAILED,
)


class RecordOutcome(models.TextChoices):
    PENDING = "pending", "Pending"
    CREATED = "created", "Created"
    DUPLICATE = "duplicate", "Duplicate"
    REJECTED = "rejected", "Rejected"
    IDENTITY_CONFLICT = "identity_conflict", "Identity conflict"
    FAILED = "failed", "Failed"
    CANCELLED = "cancelled", "Cancelled"


# Outcomes a retry may run again: the record keeps its payload until then (or until the
# retention window). Every other final outcome has given its text up.
RETRYABLE_OUTCOMES = (RecordOutcome.FAILED, RecordOutcome.IDENTITY_CONFLICT)
SETTLED_OUTCOMES = (
    RecordOutcome.CREATED,
    RecordOutcome.DUPLICATE,
    RecordOutcome.REJECTED,
    RecordOutcome.CANCELLED,
)


def _in(field: str, choices: type[models.TextChoices]) -> models.Q:
    return models.Q(**{f"{field}__in": choices.values})


class Batch(OrgScopedModel):
    """Communications submitted together: JSON records, a file, or an inbox pickup.

    Records are staged in `BatchRecord` and ingested one job each through the same
    service as a single upload; the batch is complete when every record is final and
    none of the communications it created waits for scoring."""

    source = models.CharField(max_length=16, choices=BatchSource.choices)
    format = models.CharField(max_length=8, choices=BatchFormat.choices)
    status = models.CharField(max_length=16, choices=BatchStatus.choices, default=BatchStatus.OPEN)
    name = models.CharField(max_length=200, blank=True)  # the caller's label
    # The uploaded or discovered file's name: masked under `mask_pii`, emptied by retention.
    source_name = models.CharField(max_length=255, blank=True)
    # channel, product_code, product_id, campaign_id, model, prompt_style for records
    # that leave them out; checked when the batch is created.
    defaults = models.JSONField(default=dict, blank=True)
    record_count = models.PositiveIntegerField(default=0)
    error = models.CharField(max_length=500, blank=True)  # why a file could not be read
    # Who the batch's jobs act for (rebuilt when each job runs), and how to name them.
    created_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    api_key = models.ForeignKey(
        "orgs.ApiKey", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    actor_display = models.CharField(max_length=200, blank=True)
    finalized_at = models.DateTimeField(null=True, blank=True)
    # When the last record or communication became final, not when that was noticed.
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=_in("source", BatchSource), name="ck_batch_source_vocabulary"
            ),
            models.CheckConstraint(
                condition=_in("format", BatchFormat), name="ck_batch_format_vocabulary"
            ),
            models.CheckConstraint(
                condition=_in("status", BatchStatus), name="ck_batch_status_vocabulary"
            ),
        ]
        indexes = [
            models.Index(fields=["org", "-created_at"], name="ix_batch_org_created"),
            models.Index(fields=["org", "status"], name="ix_batch_org_status"),
        ]
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"batch {self.pk} ({self.status})"

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_BATCH_STATUSES


class BatchRecord(OrgScopedModel):
    """One staged record of a batch and, once its job ran, its outcome.

    `payload` holds the record (its transcript included) until the outcome is final;
    a retryable outcome keeps it for a retry, until the retention window. Errors name
    fields and a code, never the values."""

    batch = models.ForeignKey(Batch, on_delete=models.PROTECT, related_name="records")
    position = models.PositiveIntegerField()  # 1-based order in the batch
    line = models.PositiveIntegerField(null=True, blank=True)  # where it started in its file
    # A zip member's name: masked under `mask_pii`, emptied by retention.
    member = models.CharField(max_length=255, blank=True)
    payload = models.JSONField(null=True, blank=True)
    outcome = models.CharField(
        max_length=20, choices=RecordOutcome.choices, default=RecordOutcome.PENDING
    )
    # The communication the record created, or the stored one a duplicate repeats.
    communication = models.ForeignKey(
        Communication,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="batch_records",
    )
    conflict = models.ForeignKey(
        "customers.IdentityConflict",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    error_code = models.CharField(max_length=40, blank=True)
    errors = models.JSONField(default=list, blank=True)  # [{"field": ..., "message": ...}]
    error = models.CharField(max_length=500, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["batch", "position"], name="uniq_batchrecord_batch_position"
            ),
            # One record creates a communication; the others that repeat it are duplicates.
            models.UniqueConstraint(
                fields=["communication"],
                condition=models.Q(outcome="created"),
                name="uniq_batchrecord_creator",
            ),
            models.CheckConstraint(
                condition=_in("outcome", RecordOutcome), name="ck_batchrecord_outcome_vocabulary"
            ),
            models.CheckConstraint(
                condition=models.Q(
                    outcome__in=[RecordOutcome.CREATED, RecordOutcome.DUPLICATE],
                    communication__isnull=False,
                )
                | (
                    ~models.Q(outcome__in=[RecordOutcome.CREATED, RecordOutcome.DUPLICATE])
                    & models.Q(communication__isnull=True)
                ),
                name="ck_batchrecord_communication_iff_ingested",
            ),
            models.CheckConstraint(
                condition=models.Q(outcome=RecordOutcome.IDENTITY_CONFLICT, conflict__isnull=False)
                | (
                    ~models.Q(outcome=RecordOutcome.IDENTITY_CONFLICT)
                    & models.Q(conflict__isnull=True)
                ),
                name="ck_batchrecord_conflict_iff_identity_conflict",
            ),
            # A settled record has given its text up (ADR-0025).
            models.CheckConstraint(
                condition=~models.Q(outcome__in=SETTLED_OUTCOMES) | models.Q(payload__isnull=True),
                name="ck_batchrecord_settled_without_payload",
            ),
        ]
        indexes = [
            # Completion probes this; ingestion empties it.
            models.Index(
                fields=["batch"],
                name="ix_batchrecord_pending",
                condition=models.Q(outcome="pending"),
            ),
            models.Index(fields=["batch", "outcome", "position"], name="ix_batchrecord_outcome"),
            # The retention purge's scan: what still holds text or a name, oldest first.
            models.Index(
                fields=["org", "created_at", "id"],
                name="ix_batchrecord_unpurged",
                condition=models.Q(payload__isnull=False) | ~models.Q(member=""),
            ),
        ]
        # Not "batch": ordering by a foreign key joins its table, and a locking query
        # would lock that row too. Records are read per batch.
        ordering = ["position"]

    def __str__(self) -> str:
        return f"record {self.position} of {self.batch_id} ({self.outcome})"


class IngestedFileStatus(models.TextChoices):
    INGESTED = "ingested", "Ingested"  # its batch was created
    FAILED = "failed", "Failed"  # it could not be read: its batch failed with the reason
    SKIPPED = "skipped", "Skipped"  # not a type discovery reads, or too large: no batch


class IngestedFile(OrgScopedModel):
    """The inbox manifest (ADR-0027): one row per version of a file discovery saw, a
    version being the file's key and its etag. The key is kept as a hash, so the row
    still answers "seen?" once retention has emptied its name. `created_at` is when
    the version was first seen."""

    key_sha256 = models.CharField(max_length=64)
    etag = models.CharField(max_length=200)
    # The file's name under the inbox: masked under `mask_pii`, emptied by retention.
    name = models.CharField(max_length=255, blank=True)
    size = models.PositiveBigIntegerField()
    modified_at = models.DateTimeField()
    status = models.CharField(max_length=16, choices=IngestedFileStatus.choices)
    reason = models.CharField(max_length=200, blank=True)  # why it failed or was skipped
    batch = models.ForeignKey(
        Batch, on_delete=models.PROTECT, null=True, blank=True, related_name="files"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["org", "key_sha256", "etag"], name="uniq_ingestedfile_version"
            ),
            models.CheckConstraint(
                condition=_in("status", IngestedFileStatus),
                name="ck_ingestedfile_status_vocabulary",
            ),
            # A file read (ingested, or failed while read) has its batch; a skipped one none.
            models.CheckConstraint(
                condition=models.Q(status=IngestedFileStatus.SKIPPED, batch__isnull=True)
                | (~models.Q(status=IngestedFileStatus.SKIPPED) & models.Q(batch__isnull=False)),
                name="ck_ingestedfile_batch_unless_skipped",
            ),
        ]
        indexes = [
            models.Index(fields=["org", "-created_at", "-id"], name="ix_ingestedfile_org_created"),
            # The retention purge's scan: the names left to empty, oldest first.
            models.Index(
                fields=["org", "created_at", "id"],
                name="ix_ingestedfile_named",
                condition=~models.Q(name=""),
            ),
        ]
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"inbox file {self.key_sha256[:12]} ({self.status})"


# ---- LLM calls (ADR-0036) ---------------------------------------------------------------


class LlmCallPurpose(models.TextChoices):
    SCORING = "scoring", "Scoring"  # the version that decides
    SHADOW = "shadow", "Shadow"  # a shadowed version (ADR-0032)
    BACKFILL = "backfill", "Backfill"  # a past period scored in bulk, a job each (4.11)
    # A past period submitted to a provider's batch interface: one row per request, written
    # in the transaction that records the submission (4.11).
    BACKFILL_BATCH = "backfill_batch", "Backfill (provider batch)"
    TEST = "test", "Test"  # the credential's test: one invented sentence


class LlmCallOutcome(models.TextChoices):
    OK = "ok", "Answered"
    INVALID_OUTPUT = "invalid_output", "Answer broke its schema"
    REFUSED = "refused", "Model declined"
    RATE_LIMITED = "rate_limited", "Rate limited"
    AUTH = "auth", "Credential refused"
    TIMEOUT = "timeout", "Timed out"
    ERROR = "error", "Provider error"


class LlmCall(OrgScopedModel):
    """One request to an LLM provider, whatever came of it (ADR-0036). Append-only
    (trigger). It holds no text and no key: the credential, the model version and the
    communication by id (both null for a credential's test), the purpose, the outcome,
    the status code, the token counts and the latency. A check that refused a call before
    it was made writes none. The day's cap counts these rows per credential and UTC day
    (`ix_llmcall_credential_created`)."""

    credential = models.ForeignKey(
        "orgs.ProviderCredential", on_delete=models.PROTECT, related_name="+"
    )
    model_version = models.ForeignKey(
        "modelregistry.ModelVersion",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    communication = models.ForeignKey(
        Communication, null=True, blank=True, on_delete=models.PROTECT, related_name="llm_calls"
    )
    purpose = models.CharField(max_length=16, choices=LlmCallPurpose.choices)
    outcome = models.CharField(max_length=16, choices=LlmCallOutcome.choices)
    status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    input_tokens = models.PositiveIntegerField(null=True, blank=True)
    output_tokens = models.PositiveIntegerField(null=True, blank=True)
    latency_ms = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=_in("purpose", LlmCallPurpose), name="ck_llmcall_purpose"
            ),
            models.CheckConstraint(
                condition=_in("outcome", LlmCallOutcome), name="ck_llmcall_outcome"
            ),
            # A test call scores nothing; every other names what it scored, and with what.
            models.CheckConstraint(
                condition=models.Q(
                    purpose=LlmCallPurpose.TEST,
                    communication__isnull=True,
                    model_version__isnull=True,
                )
                | (
                    ~models.Q(purpose=LlmCallPurpose.TEST)
                    & models.Q(communication__isnull=False, model_version__isnull=False)
                ),
                name="ck_llmcall_subject",
            ),
        ]
        indexes = [
            models.Index(fields=["credential", "created_at"], name="ix_llmcall_credential_created"),
            models.Index(fields=["org", "-created_at"], name="ix_llmcall_org_created"),
        ]
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"llm {self.purpose} {self.outcome} ({self.credential_id})"


# ---- Backfills (ADR-0036, slice 4.11) --------------------------------------------------


class BackfillMode(models.TextChoices):
    JOBS = "jobs", "One job per communication"
    PROVIDER_BATCH = "provider_batch", "The provider's batch interface"


class BackfillStatus(models.TextChoices):
    RUNNING = "running", "Running"
    COMPLETED = "completed", "Completed"
    CANCELLED = "cancelled", "Cancelled"
    FAILED = "failed", "Failed"


BACKFILL_LIMIT_MAX = 10_000


class Backfill(OrgScopedModel):
    """A model version scoring a campaign's past communications in bulk, as shadow
    assessments (`ShadowAssessment`) and nothing else: a backfill never writes an
    assessment that decides, nor a decision (ADR-0036, slice 4.11). Mutable: its progress
    counts and its status change as its jobs, or its provider batch, settle.

    The communications are the campaign's with an event time in [`range_from`,
    `range_to`) and text still present, the newest `limit` of them that the version has not
    decided itself and has no shadow row for, as of the moment it was started; `total` is
    how many that was. `done` and `failed` count what settled (`done + failed <= total`):
    jobs mode counts one by one with conditional UPDATEs, provider batch mode writes the
    absolute figures as it stores the batch's results. `completed_at` is when nothing is
    left to settle; a cancelled provider batch keeps it empty until the results of the
    requests the provider had already processed are stored."""

    model_version = models.ForeignKey(
        "modelregistry.ModelVersion", on_delete=models.PROTECT, related_name="+"
    )
    campaign = models.ForeignKey("catalog.Campaign", on_delete=models.PROTECT, related_name="+")
    # The style the model scores with: its own default when none was given, '' for a model
    # that takes none (as a shadow rule's, `modelregistry.services.check_prompt_style`).
    prompt_style = models.CharField(max_length=32, blank=True)
    range_from = models.DateTimeField()
    range_to = models.DateTimeField()
    limit = models.PositiveIntegerField()
    mode = models.CharField(max_length=16, choices=BackfillMode.choices)
    status = models.CharField(
        max_length=16, choices=BackfillStatus.choices, default=BackfillStatus.RUNNING
    )
    provider_batch_id = models.CharField(max_length=200, blank=True)
    # A submission in progress holds the row until this moment (a lease: a worker that died
    # between the claim and the provider's answer is retried after it).
    submitting_until = models.DateTimeField(null=True, blank=True)
    # Set, in the transaction that reserves the batch's requests against the day's cap, just
    # before the upload; cleared when the provider's answer shows it took nothing. A batch id
    # still empty with this set means an upload whose outcome is unknown: it is never sent
    # again (`provider_batch_submit_unknown`).
    upload_started_at = models.DateTimeField(null=True, blank=True)
    # The requests of the batch about to be, or being, uploaded, held against the credential's
    # daily cap (`selectors.cap_used_today` adds them to the day's calls) from `reserved_at`'s
    # UTC day. Held through a refused upload's retries, released when the backfill settles
    # without an upload (or is cancelled before one), turned into `backfill_batch` call rows
    # when the provider accepts the batch; left in place, counted for the day, when the upload's
    # outcome is unknown.
    reserved_requests = models.PositiveIntegerField(default=0)
    reserved_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    last_polled_at = models.DateTimeField(null=True, blank=True)
    total = models.PositiveIntegerField(default=0)
    done = models.PositiveIntegerField(default=0)
    failed = models.PositiveIntegerField(default=0)
    # A fixed code (never a provider's words) when the backfill, or the part of it that
    # could not settle, failed: `llm_consent_missing`, `provider_batch_expired`, ...
    error_code = models.CharField(max_length=40, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=_in("mode", BackfillMode), name="ck_backfill_mode"),
            models.CheckConstraint(
                condition=_in("status", BackfillStatus), name="ck_backfill_status"
            ),
            models.CheckConstraint(
                condition=models.Q(limit__gte=1, limit__lte=BACKFILL_LIMIT_MAX),
                name="ck_backfill_limit",
            ),
            models.CheckConstraint(
                condition=models.Q(range_from__lt=models.F("range_to")), name="ck_backfill_range"
            ),
            # What settled never exceeds what was started.
            models.CheckConstraint(
                condition=models.Q(done__lte=models.F("total") - models.F("failed")),
                name="ck_backfill_progress",
            ),
            # A provider batch belongs to a provider-batch backfill alone.
            models.CheckConstraint(
                condition=models.Q(mode=BackfillMode.PROVIDER_BATCH)
                | models.Q(provider_batch_id=""),
                name="ck_backfill_batch_mode",
            ),
            # A finished or failed backfill says when; a running one has not ended.
            models.CheckConstraint(
                condition=~models.Q(status__in=[BackfillStatus.COMPLETED, BackfillStatus.FAILED])
                | models.Q(completed_at__isnull=False),
                name="ck_backfill_completed_at",
            ),
            # A reservation says when it was made.
            models.CheckConstraint(
                condition=models.Q(reserved_requests=0) | models.Q(reserved_at__isnull=False),
                name="ck_backfill_reserved",
            ),
            # One backfill of a model and style on a campaign at a time: what is not
            # settled yet (running, or cancelled with a provider batch still to read) would
            # otherwise be sent twice.
            models.UniqueConstraint(
                fields=["org", "campaign", "model_version", "prompt_style"],
                condition=models.Q(completed_at__isnull=True),
                name="uniq_backfill_unsettled",
            ),
        ]
        indexes = [
            models.Index(
                fields=["org", "model_version", "-created_at"], name="ix_backfill_org_model"
            ),
            # The poller's scan: a provider batch backfill that has not settled.
            models.Index(
                fields=["created_at"],
                name="ix_backfill_unsettled_batch",
                condition=models.Q(mode=BackfillMode.PROVIDER_BATCH, completed_at__isnull=True),
            ),
            # The cap's read of what is held (`selectors.reserved_today`).
            models.Index(
                fields=["reserved_at"],
                name="ix_backfill_reserved",
                condition=models.Q(reserved_requests__gt=0),
            ),
        ]
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"backfill {self.pk} ({self.mode}, {self.status})"

    @property
    def is_settled(self) -> bool:
        return self.completed_at is not None

    @property
    def submitted(self) -> bool:
        """A provider batch was submitted (and its id recorded)."""
        return bool(self.provider_batch_id)


class BackfillItemStatus(models.TextChoices):
    PENDING = "pending", "Waiting"  # not scored, not sent
    SENT = "sent", "Sent"  # in a provider batch whose result is not stored yet
    DONE = "done", "Done"  # its shadow row is there
    FAILED = "failed", "Failed"
    SKIPPED = "skipped", "Left out"  # a live job (or a row, or a purge) covers it: nothing owed


OPEN_ITEM_STATUSES = (BackfillItemStatus.PENDING, BackfillItemStatus.SENT)


class BackfillItem(OrgScopedModel):
    """One communication of a backfill (ADR-0036, slice 4.11): written with the backfill, one
    per communication it covers, and moved out of `pending` (or `sent`) exactly once by a
    conditional UPDATE. The backfill's counts follow the moves, so a job that runs twice counts
    once, the backfill is over when no item is open, and a provider batch's result is stored only
    for an item it was sent for."""

    backfill = models.ForeignKey(Backfill, on_delete=models.PROTECT, related_name="items")
    communication = models.ForeignKey(Communication, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(
        max_length=16, choices=BackfillItemStatus.choices, default=BackfillItemStatus.PENDING
    )
    error_code = models.CharField(max_length=40, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["backfill", "communication"], name="uniq_backfillitem_communication"
            ),
            models.CheckConstraint(
                condition=_in("status", BackfillItemStatus), name="ck_backfillitem_status"
            ),
            # Only a failure has a code.
            models.CheckConstraint(
                condition=models.Q(status=BackfillItemStatus.FAILED) | models.Q(error_code=""),
                name="ck_backfillitem_code",
            ),
        ]
        indexes = [models.Index(fields=["backfill", "status"], name="ix_backfillitem_status")]
        ordering = ["created_at", "id"]

    def __str__(self) -> str:
        return f"item {self.communication_id} of {self.backfill_id} ({self.status})"
