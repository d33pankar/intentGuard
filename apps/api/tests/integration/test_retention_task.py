"""The purge as the worker runs it (ADR-0024): a nightly periodic task under one queueing
lock, and a deferred job that runs through the real worker."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from procrastinate.contrib.django import app

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.communications.models import Communication
from intentguard.communications.services import IngestRequest, ingest
from intentguard.orgs.models import Membership, Organization
from intentguard.worker import tasks
from support.worker import clear_queue, run_worker_once


def test_the_purge_is_a_nightly_task_under_one_lock() -> None:
    task = app.tasks["purge_expired_text"]
    assert task.queueing_lock == "purge_expired_text" and task.lock == "purge_expired_text"
    periodic = {
        key: entry.cron
        for key, entry in app.periodic_registry.periodic_tasks.items()
        if entry.task.name == "purge_expired_text"
    }
    assert periodic == {("purge_expired_text", ""): "30 3 * * *"}


@pytest.mark.django_db(transaction=True)
def test_a_deferred_purge_runs_through_the_worker(
    owner: Membership, org: Organization, product: Product
) -> None:
    clear_queue()
    org.retention_days = 1
    org.save(update_fields=["retention_days"])
    comm = ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: send me the details", product_code="gold-card", phone="+91 98765 46002"
        ),
    ).communication
    Communication.objects.filter(pk=comm.pk).update(created_at=timezone.now() - timedelta(days=2))
    clear_queue()  # the ingest queued a scoring job; only the purge runs here

    app.configure_task(name=tasks.purge_expired_text.name).defer(timestamp=0)
    run_worker_once()

    comm.refresh_from_db()
    assert comm.text is None and comm.text_purged_at is not None and comm.raw_object_key == ""
    [event] = AuditEvent.objects.filter(action="retention.purged")
    assert event.context["kind"] == "communications" and event.context["count"] == 1
    assert event.job_id  # bound from the worker's log context
