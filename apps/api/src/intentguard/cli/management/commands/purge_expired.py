"""Run the retention purge by hand (ADR-0024; `docs/runbooks/retention.md`).

    manage.py purge_expired [--dry-run] [--org SLUG]

The same code the nightly worker job runs: idempotent and cumulative, so running it
twice, or after missed nights, is safe.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import CommandError, CommandParser

from intentguard.communications.services import purge_expired
from intentguard.core.command_scope import ScopedCommand
from intentguard.orgs.models import Organization


class Command(ScopedCommand):
    help = "Purge transcript text, evidence text and raw objects past the retention window"
    tenancy_scope = "system"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--dry-run", action="store_true", help="count, write nothing")
        parser.add_argument("--org", dest="slug", default="", help="one organization's slug")

    def handle(self, *args: Any, **options: Any) -> None:
        only = None
        if options["slug"]:
            try:
                only = Organization.objects.get(slug=options["slug"])
            except Organization.DoesNotExist as exc:
                raise CommandError(f"No organization with slug {options['slug']!r}") from exc
        # An organization without a window still gets its parked raw objects deleted.
        report = purge_expired(only=only, dry_run=options["dry_run"])
        verb = "would purge" if options["dry_run"] else "purged"
        self.stdout.write(
            f"{verb} {report.communications} communications and redacted "
            f"{report.conflicts} resolved identity conflicts and "
            f"{report.batch_records} staged batch records; raw objects deleted: "
            f"{report.objects_deleted}, still pending: {report.objects_pending}; "
            f"inbox files deleted: {report.inbox_files}, names emptied: {report.file_names}"
        )
