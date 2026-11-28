"""Read the organizations' inboxes now, as the hourly run does (ADR-0027).

    manage.py discover_inbox [--org SLUG]

Each enabled inbox is read in this process, not queued: its new files become batches,
whose records the workers then ingest. An organization whose inbox is off is refused.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import CommandError, CommandParser

from intentguard.communications.services import discover
from intentguard.core.command_scope import ScopedCommand
from intentguard.core.tenancy import org_scope
from intentguard.orgs import selectors as org_selectors


class Command(ScopedCommand):
    help = "Read the organizations' inboxes now and create batches of their new files"
    tenancy_scope = "system"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--org", dest="slug", default="", help="one organization's slug")

    def handle(self, *args: Any, **options: Any) -> None:
        only = None
        if options["slug"]:
            only = org_selectors.organization_by_slug(options["slug"])
            if only is None:
                raise CommandError(f"No organization with slug {options['slug']!r}")
            if not only.inbox_enabled:
                raise CommandError(f"The inbox of {only.slug!r} is off")
        for org in list(org_selectors.inbox_organizations(only=only)):
            with org_scope(org.pk):  # selected across organizations, read in each one's scope
                report = discover(org.pk)
            self.stdout.write(
                f"{org.slug}: {report.batches} batches from {report.ingested + report.failed} "
                f"files ({report.failed} unreadable), {report.skipped} skipped, "
                f"{report.seen} seen before, {report.waiting} waiting"
            )
