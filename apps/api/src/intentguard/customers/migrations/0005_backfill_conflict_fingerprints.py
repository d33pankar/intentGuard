"""Fingerprints for the conflicts recorded before slice 2.4, so that a repeat of one
of them reuses it (ADR-0020).

The value is the one `domain.identity.conflict_fingerprint` computes, copied here so
that the migration means the same whatever the function later becomes: sha256 of the
organization, the normalized phone and email as submitted, and the sorted effective
candidate ids (a candidate merged since names its survivor). Where several open
conflicts record the same disagreement, only the newest is fingerprinted, so the
partial unique index of 0004 holds; the others stay open, unfingerprinted, until a
human resolves them. Idempotent: a conflict that has a fingerprint keeps it. The
reverse sets every fingerprint back to null.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from django.db import migrations

if TYPE_CHECKING:
    from django.apps.registry import Apps
    from django.db.backends.base.schema import BaseDatabaseSchemaEditor


def _fingerprint(org_id: object, phone: object, email: object, candidate_ids: list[object]) -> str:
    candidates = ",".join(sorted(str(candidate) for candidate in candidate_ids))
    raw = f"{org_id}|{phone or ''}|{email or ''}|{candidates}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def fingerprint_open_conflicts(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    IdentityConflict = apps.get_model("customers", "IdentityConflict")  # noqa: N806
    taken = set(
        IdentityConflict.objects.filter(status="open", fingerprint__isnull=False).values_list(
            "org_id", "fingerprint"
        )
    )
    unfingerprinted = (
        IdentityConflict.objects.filter(status="open", fingerprint__isnull=True)
        .prefetch_related("candidate_customers")
        .order_by("-created_at", "-id")  # the newest of a repeated disagreement wins
    )
    for conflict in unfingerprinted.iterator(chunk_size=500):
        submitted = conflict.submitted if isinstance(conflict.submitted, dict) else {}
        candidates = [
            customer.merged_into_id or customer.pk
            for customer in conflict.candidate_customers.all()
        ]
        fingerprint = _fingerprint(
            conflict.org_id, submitted.get("phone"), submitted.get("email"), candidates
        )
        if (conflict.org_id, fingerprint) in taken:
            continue
        taken.add((conflict.org_id, fingerprint))
        IdentityConflict.objects.filter(pk=conflict.pk).update(fingerprint=fingerprint)


def clear_fingerprints(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    IdentityConflict = apps.get_model("customers", "IdentityConflict")  # noqa: N806
    IdentityConflict.objects.update(fingerprint=None)


class Migration(migrations.Migration):
    dependencies = [("customers", "0004_conflict_fingerprint")]

    operations = [migrations.RunPython(fingerprint_open_conflicts, clear_fingerprints)]
