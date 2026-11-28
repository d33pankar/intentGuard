"""A provider's batch interface played in memory (ADR-0036, slice 4.11): what was submitted
(one `list[BatchRequest]` per batch), what the provider says of it (`state`), the results it
returns (in the order the test gives them, which is any), and what it was asked to cancel. No
request leaves the test process, no SDK is involved: `communications.services.llm.BATCH_CLIENT`
is pointed at `FakeBatches`, the way `TRANSPORT` is pointed at a mocked HTTP transport."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import cast

from procrastinate import JobContext

from intentguard.catalog.models import Product
from intentguard.communications.models import Backfill, ShadowAssessment
from intentguard.communications.services import LLM_QUEUE
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Membership, ProviderCredential
from intentguard.scoring.llm import batch as batches
from intentguard.scoring.llm import errors
from intentguard.scoring.llm.exchange import INVALID_OUTPUT, OK, REFUSED, Exchange
from intentguard.scoring.llm.prompt import data_block
from intentguard.scoring.llm.schema import LlmAnswer
from intentguard.worker import tasks
from support.backfills import Past, begin, scored_past
from support.llm import ANTHROPIC_HOST, consent, credential, llm_model

REFUSED_TEXT = "Agent: Shall I send the details? Customer: No thanks, I am not interested."
SUBMIT = "submit_provider_batch"

ANSWER = LlmAnswer(
    label="INTERESTED",
    p_interested=0.8,
    p_uncertain=0.1,
    p_disengaged=0.1,
    rationale="The customer asked for the details.",
    quotes=["send me the details"],
)


def answered(key: str | uuid.UUID, answer: LlmAnswer = ANSWER) -> batches.BatchItem:
    """A request that succeeded with `answer`."""
    exchange = Exchange(OK, 200, 50, 20, answer=answer)
    return batches.BatchItem(str(key), batches.SUCCEEDED, exchange)


def declined(key: str | uuid.UUID) -> batches.BatchItem:
    """A request the model declined to answer."""
    return batches.BatchItem(
        str(key), batches.SUCCEEDED, Exchange(REFUSED, 200, 50, 0, retryable=False)
    )


def broken(key: str | uuid.UUID) -> batches.BatchItem:
    """A request whose answer broke the schema."""
    return batches.BatchItem(str(key), batches.SUCCEEDED, Exchange(INVALID_OUTPUT, 200, 50, 20))


def ended_as(key: str | uuid.UUID, result: str) -> batches.BatchItem:
    """A request that ended `errored`, `canceled` or `expired`."""
    return batches.BatchItem(str(key), result)


def transcript_of(request: batches.BatchRequest) -> str:
    """The data block a batch request carries: the text that left, masked and cut."""
    user = request.messages[1]["content"]
    boundary = user.split("<<<TRANSCRIPT ", 1)[1].split(">>>", 1)[0]
    return data_block(user, boundary)


@dataclass
class FakeBatches:
    """The provider: `submit` keeps what it is sent and names a batch; `status` says
    `state`; `results` gives `items` (a callable gets the submitted requests, so a test
    can answer what it was asked); `cancel` is noted. A test sets `fail_with` to make
    the next call raise that error."""

    state: str = batches.IN_PROGRESS
    items: (
        Sequence[batches.BatchItem]
        | Callable[[list[batches.BatchRequest]], list[batches.BatchItem]]
    ) = ()
    submitted: list[list[batches.BatchRequest]] = field(default_factory=list)
    cancelled: list[str] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    expected: list[int | None] = field(default_factory=list)  # the `expected` of each read
    credentials: list[ProviderCredential] = field(default_factory=list)
    fail_with: errors.LlmCallError | None = None
    lose_answer: errors.LlmCallError | None = None  # the next `submit` takes the batch, then fails
    on_results: Callable[[], object] | None = None  # a test's hook: something happens just before
    on_client: Callable[[], object] | None = None  # ... just as the client is made, once
    on_submit: Callable[[], object] | None = None  # ... just before the upload, once

    def __call__(self, credential: ProviderCredential) -> FakeBatches:
        """The factory `llm.BATCH_CLIENT` is: this fake serves every credential."""
        self.credentials.append(credential)
        if self.on_client is not None:
            hook, self.on_client = self.on_client, None
            hook()
        return self

    def _maybe_fail(self, call: str) -> None:
        self.calls.append(call)
        if self.fail_with is not None:
            raised, self.fail_with = self.fail_with, None
            raise raised

    def submit(self, requests: Sequence[batches.BatchRequest]) -> str:
        if self.on_submit is not None:
            hook, self.on_submit = self.on_submit, None
            hook()
        self._maybe_fail("submit")
        self.submitted.append(list(requests))
        if self.lose_answer is not None:
            lost, self.lose_answer = self.lose_answer, None
            raise lost
        return f"batch-{len(self.submitted)}"

    def status(self, batch_id: str, *, expected: int | None = None) -> batches.BatchStatus:
        self._maybe_fail("status")
        self.expected.append(expected)
        return batches.BatchStatus(self.state)

    def results(self, batch_id: str, *, expected: int | None = None) -> list[batches.BatchItem]:
        self._maybe_fail("results")
        self.expected.append(expected)
        if self.on_results is not None:
            self.on_results()
        if callable(self.items):
            return self.items(self.submitted[-1])
        return list(self.items)

    def cancel(self, batch_id: str) -> None:
        self._maybe_fail("cancel")
        self.cancelled.append(batch_id)

    @property
    def keys(self) -> list[str]:
        """The keys of everything submitted, in the order sent."""
        return [request.key for batch in self.submitted for request in batch]

    def sent_text(self) -> str:
        """Everything the provider was sent, as one string."""
        return json.dumps([[(r.key, list(r.messages)) for r in batch] for batch in self.submitted])


# ---- the flow, as a worker runs it -----------------------------------------------------------


def vendor(owner: Membership, provider: str = "anthropic", *, cap: int = 200) -> ModelVersion:
    """A vendor model version with its consent and a credential of `cap` calls a day."""
    consent(owner, ANTHROPIC_HOST)
    return llm_model(owner, credential(owner, provider=provider, cap=cap))


def job_context(attempts: int = 0, queue: str = LLM_QUEUE) -> JobContext:
    return cast(
        "JobContext", SimpleNamespace(job=SimpleNamespace(id=1, attempts=attempts, queue=queue))
    )


def run_submit(backfill: Backfill, *, attempts: int = 0) -> None:
    """The `submit_provider_batch` job's run, as the worker makes it."""
    tasks.submit_backfill_batch(job_context(attempts), str(backfill.pk))


def run_poll() -> None:
    """One tick of the periodic `poll_provider_batches` job."""
    tasks.poll_backfill_batches(job_context(), 0)


def batch(
    owner: Membership, product: Product, texts: list[str], **fields: object
) -> tuple[Backfill, Past, ModelVersion]:
    """A provider-batch backfill of `texts`, started, with its submission job still waiting."""
    model = vendor(owner)
    past = scored_past(owner, product, texts)
    return begin(owner, model, past, mode="provider_batch", **fields), past, model


def submitted(
    owner: Membership, product: Product, texts: list[str], fake: FakeBatches
) -> tuple[Backfill, Past, ModelVersion]:
    """The same, submitted: the provider holds `batch-1`."""
    backfill, past, model = batch(owner, product, texts)
    run_submit(backfill)
    backfill.refresh_from_db()
    assert backfill.provider_batch_id == "batch-1" and fake.submitted
    return backfill, past, model


def shadow_rows(model: ModelVersion) -> dict[uuid.UUID, ShadowAssessment]:
    return {
        row.communication_id: row for row in ShadowAssessment.objects.filter(model_version=model)
    }
