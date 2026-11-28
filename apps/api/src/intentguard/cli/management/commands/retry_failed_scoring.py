"""Score again the communications whose scoring failed (ADR-0026; docs/runbooks/jobs.md).

    manage.py retry_failed_scoring [--org SLUG] [--since HOURS] [--dry-run]

Run it after fixing what made scoring fail (a model that would not load, a database
outage). A communication whose text retention already removed is left as it is, and a
batch's communications are retried with their batch (`batches_retry`), which keeps its
counts right: the command says how many batches hold some.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.core.management.base import CommandError, CommandParser
from django.utils import timezone

from intentguard.communications import selectors
from intentguard.communications.services import retry_failed_scoring
from intentguard.core.command_scope import ScopedCommand
from intentguard.orgs.models import Organization


class Command(ScopedCommand):
    help = "Queue scoring again for communications whose scoring failed"
    tenancy_scope = "system"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--org", dest="slug", default="", help="one organization's slug")
        parser.add_argument(
            "--since", type=float, default=None, help="only failures of the last N hours"
        )
        parser.add_argument("--dry-run", action="store_true", help="count, write nothing")

    def handle(self, *args: Any, **options: Any) -> None:
        org = None
        if options["slug"]:
            try:
                org = Organization.objects.get(slug=options["slug"])
            except Organization.DoesNotExist as exc:
                raise CommandError(f"No organization with slug {options['slug']!r}") from exc
        since = None
        if options["since"] is not None:
            since = timezone.now() - timedelta(hours=options["since"])
        counts = retry_failed_scoring(org=org, since=since, dry_run=options["dry_run"])
        verb = "would queue" if options["dry_run"] else "queued"
        self.stdout.write(
            f"{verb} scoring for {sum(counts.values())} communications "
            f"in {len(counts)} organizations"
        )
        batches = selectors.batches_with_failed_scoring(org=org, since=since)
        if batches:
            self.stdout.write(
                f"{batches} batches hold failed communications: retry each with batches_retry"
            )
