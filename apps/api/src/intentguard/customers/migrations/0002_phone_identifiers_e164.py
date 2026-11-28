"""Phone identifiers move from digit strings to E.164, read with each organization's default region."""

from __future__ import annotations

import re
from typing import Any

import phonenumbers
from django.db import migrations


def _e164(digits: str, region: str) -> str | None:
    try:
        parsed = phonenumbers.parse(digits, region)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_possible_number(parsed):
        return None
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


def forwards(apps: Any, schema_editor: Any) -> None:
    Identifier = apps.get_model("customers", "CustomerIdentifier")
    Organization = apps.get_model("orgs", "Organization")
    regions = dict(Organization.objects.values_list("pk", "default_region"))
    seen: set[tuple[Any, str]] = set()
    problems: list[str] = []
    for row in Identifier.objects.filter(kind="phone").order_by("created_at", "id"):
        if row.value_normalized.startswith("+"):
            seen.add((row.org_id, row.value_normalized))
            continue
        normalized = _e164(row.value_normalized, regions[row.org_id])
        if normalized is None or (row.org_id, normalized) in seen:
            problems.append(f"{row.pk}: {row.value_normalized!r} -> {normalized!r}")
            continue
        seen.add((row.org_id, normalized))
        row.value_normalized = normalized
        row.save(update_fields=["value_normalized"])
    if problems:
        msg = "phone identifiers that cannot move to E.164 (invalid or colliding); fix by hand: "
        raise RuntimeError(msg + "; ".join(problems))


def backwards(apps: Any, schema_editor: Any) -> None:
    Identifier = apps.get_model("customers", "CustomerIdentifier")
    for row in Identifier.objects.filter(kind="phone"):
        row.value_normalized = re.sub(r"\D", "", row.value_normalized)
        row.save(update_fields=["value_normalized"])


class Migration(migrations.Migration):
    dependencies = [
        ("customers", "0001_initial"),
        ("orgs", "0004_organization_default_region"),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
