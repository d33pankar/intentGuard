"""First-run setup: one superuser with a verified email owning one organization, and
optionally a reviewer in it. Idempotent."""

from __future__ import annotations

from typing import Any

from django.core.management.base import CommandError, CommandParser

from intentguard.core.command_scope import ScopedCommand
from intentguard.orgs.services import bootstrap


class Command(ScopedCommand):
    help = "Create (or reuse) a superuser and an organization they own, and a reviewer"
    tenancy_scope = "system"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--email", required=True)
        parser.add_argument("--password", required=True)
        parser.add_argument("--org-name", required=True)
        parser.add_argument("--org-slug", required=True)
        parser.add_argument("--reviewer-email", help="a reviewer member to create or reuse")
        parser.add_argument("--reviewer-password")

    def handle(self, *args: Any, **options: Any) -> None:
        reviewer_email, reviewer_password = options["reviewer_email"], options["reviewer_password"]
        if bool(reviewer_email) != bool(reviewer_password):
            raise CommandError("--reviewer-email and --reviewer-password go together")
        user, org = bootstrap(
            email=options["email"],
            password=options["password"],
            org_name=options["org_name"],
            org_slug=options["org_slug"],
            reviewer_email=reviewer_email,
            reviewer_password=reviewer_password,
        )
        reviewer = f"; reviewer {reviewer_email}" if reviewer_email else ""
        self.stdout.write(self.style.SUCCESS(f"ready: {user.email} owns {org.slug}{reviewer}"))
