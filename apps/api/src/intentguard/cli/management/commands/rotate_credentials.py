"""Seal every LLM provider credential again with today's first key (ADR-0036).

    manage.py rotate_credentials --new-key   print a fresh Fernet key, write nothing
    manage.py rotate_credentials             reseal every credential under the first key

A key rotates in three steps: put a new key first in `CREDENTIALS_KEYS` (the old ones
after it, so they still open what they sealed) and restart the API and the workers;
run this command; then remove the old key and restart again. Each credential is resealed
in its own short transaction under its row lock; one sealed under the first key already
is left as it is, so the command may run again after a failure. No secret is printed: a
token no configured key opens stops the run with a fixed message.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import CommandError, CommandParser

from intentguard.core.command_scope import ScopedCommand
from intentguard.core.errors import DomainError
from intentguard.core.secrets import SecretUnreadableError, new_key
from intentguard.orgs.services import rotate_credentials


class Command(ScopedCommand):
    help = "Reseal every LLM provider credential with the first of CREDENTIALS_KEYS"
    tenancy_scope = "system"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--new-key",
            action="store_true",
            help="print a fresh Fernet key to put first in CREDENTIALS_KEYS, and stop",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        if options["new_key"]:
            self.stdout.write(new_key())
            return
        try:
            resealed = rotate_credentials()
        except SecretUnreadableError as exc:
            raise CommandError(
                f"{exc}: keep the key that sealed it in CREDENTIALS_KEYS until it is resealed"
            ) from None
        except DomainError as exc:
            raise CommandError(str(exc)) from None
        self.stdout.write(f"{resealed} credential(s) resealed with the first key")
