"""Two tasks only the tenancy tests' worker subprocess loads (`IG_TEST_TASK_MODULES`): what a
job sees of `communications_communication` with its scope declared, and with none.

`unscoped_probe` is the job that forgot its decorator, which `tests/unit/test_task_scopes.py`
forbids in `src/`: a worker's process holds no scope, so it must see no communication at all
(ADR-0039). `scoped_probe` is the same body under `per_entity`. Each writes what it saw to
the file its job names, since a job's result is not kept."""

from __future__ import annotations

import json
from pathlib import Path

from procrastinate.contrib.django import app

from intentguard.communications import selectors
from intentguard.communications.models import Communication
from intentguard.core import tenancy
from intentguard.core.task_scope import per_entity

SCOPED = "tests.scope_probe.scoped"
UNSCOPED = "tests.scope_probe.unscoped"
QUEUE = "default"


def _report(communication_id: str, out: str) -> None:
    scope = tenancy.current_scope()
    seen = sorted(str(pk) for pk in Communication.objects.values_list("pk", flat=True))
    Path(out).write_text(
        json.dumps(
            {
                "kind": scope.kind,
                "org_id": None if scope.org_id is None else str(scope.org_id),
                "seen": seen,
                "found": communication_id in seen,
            }
        )
    )


@app.task(name=SCOPED, queue=QUEUE)
@per_entity(selectors.organization_of_communication, "communication_id")
def scoped_probe(communication_id: str, out: str) -> None:
    _report(communication_id, out)


@app.task(name=UNSCOPED, queue=QUEUE)
def unscoped_probe(communication_id: str, out: str) -> None:
    _report(communication_id, out)
