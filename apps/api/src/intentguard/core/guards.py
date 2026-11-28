"""The guard set a communication is read with (ADR-0037).

`GUARD_SET` (settings) names the set a communication is **settled with at ingest**: ingest
writes its name on the communication (`communications_communication.guard_set`, once, as it
writes `requested_model_version`), and queues its scoring job by it. Every later reader (the
scoring job, a shadow job, the guard retry of a communication that failed unguarded, a
provider batch) reads that name with `guards_named`, never the setting of its own process: a
rollout in which the api and a worker disagree then decides every communication by one set,
and routing and deciding cannot disagree. Research runs name their set in their config
instead (`experiments.configs`), never here.
"""

from __future__ import annotations

from django.conf import settings

from intentguard.domain.guards import GuardSet, guard_set


def configured_guards() -> GuardSet:
    """The guard set a communication ingested now is settled with: `GUARD_SET` (validated at
    start-up; `v1` by default). Only ingest reads it."""
    return guard_set(settings.GUARD_SET)


def guards_named(name: str) -> GuardSet:
    """The guard set a communication was settled with (`Communication.guard_set`)."""
    return guard_set(name)
