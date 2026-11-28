"""No lock is held while an LLM call is in flight (ADR-0036), proved on two connections.

A scoring job's provider call is held open (its mocked provider waits), and meanwhile,
on another connection, the version is demoted: the demotion takes the version's fair
queue exclusive and its row `FOR NO KEY UPDATE`, under a lock timeout, and commits at
once, because no other connection (the job's among them) is in a transaction or holds a
lock.
Released, the job finds the version no longer active under its turn
(`hold_active`): the answer is discarded and the job fails `ModelVersionInactiveError`,
writing no assessment and no decision. The call row stays: the call was made."""

from __future__ import annotations

import threading
from collections.abc import Iterator

import httpx
import pytest
from django.db import connection, transaction

from intentguard.catalog.models import Product
from intentguard.communications.models import Assessment, LlmCall
from intentguard.communications.services import IngestRequest, ingest, remote_calls
from intentguard.decisions.models import Decision
from intentguard.decisions.services import process_communication
from intentguard.modelregistry.models import ModelStatus, ModelVersion
from intentguard.modelregistry.services import ModelVersionInactiveError, demote
from intentguard.orgs.models import Membership
from support.llm import Provider, answering, consent, credential, llm_model
from support.models import promoted

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("llm_enabled", "clean_queue"),
]
WAIT = 10.0
# Every other backend of the test database: its state, whether it holds a transaction id,
# and the locks it holds. The job's connection is one of them.
OTHERS = """
SELECT a.pid, a.state, a.backend_xid IS NOT NULL,
       (SELECT count(*) FROM pg_locks l WHERE l.pid = a.pid AND l.granted
          AND l.locktype IN ('advisory', 'tuple', 'transactionid'))
FROM pg_stat_activity a
WHERE a.datname = current_database() AND a.pid <> pg_backend_pid()
  AND a.backend_type = 'client backend'
"""


class HeldCall:
    """A provider that holds each request until released. It runs on the call's event
    loop, where the database is off limits, so the connections are read from the test's."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.entered.set()
        assert self.release.wait(WAIT), "the test never released the call"
        return answering(request)


@pytest.fixture
def held(provider: Provider) -> Iterator[HeldCall]:
    call = HeldCall()
    provider.handler = call
    yield call
    call.release.set()


def test_a_slow_call_never_blocks_a_demotion(
    owner: Membership, product: Product, held: HeldCall
) -> None:
    consent(owner)
    model = promoted(owner, llm_model(owner, credential(owner)))
    communication = ingest(
        actor=owner,
        request=IngestRequest(
            text="Agent: Shall I send it? Customer: Yes, send me the details.",
            product_code="gold-card",
            phone="+91 98765 40011",
            model="acme-llm",
        ),
    ).communication
    outcome: list[BaseException | object] = []

    def job() -> None:
        try:
            with remote_calls(allowed=True):  # a thread has no permit of the test's: its own
                outcome.append(process_communication(communication.pk))
        except BaseException as exc:
            outcome.append(exc)
        finally:
            connection.close()

    worker = threading.Thread(target=job, daemon=True)
    worker.start()
    assert held.entered.wait(WAIT), "the job never called its provider"

    # Every other connection, the job's among them, while its call is in flight: none in
    # a transaction, none holding an advisory, row or transaction lock.
    with connection.cursor() as cursor:
        cursor.execute(OTHERS)
        others = cursor.fetchall()
    assert others, "the job's connection is open"
    assert all(state != "idle in transaction" and not xid for _, state, xid, _ in others)
    assert all(locks == 0 for *_, locks in others)

    # The demotion takes the version's turn exclusive and its row, and must not wait.
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout = '2s'")
        demote(actor=owner, model_version_id=model.pk, reason="Taken back while it called.")
    assert ModelVersion.objects.get(pk=model.pk).status == ModelStatus.CANDIDATE

    held.release.set()
    worker.join(WAIT)
    assert not worker.is_alive()

    (result,) = outcome
    assert isinstance(result, ModelVersionInactiveError)
    assert not Assessment.objects.filter(communication=communication).exists()
    assert not Decision.objects.filter(scored_communication_id=communication.pk).exists()
    (row,) = LlmCall.objects.all()
    assert row.outcome == "ok" and row.communication_id == communication.pk
