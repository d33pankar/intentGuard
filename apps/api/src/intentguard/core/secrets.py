"""Secrets sealed at rest (ADR-0036): an organization's LLM provider key.

`SecretBox` is the protocol: `seal` gives the token to store and the id of the key that
sealed it, `open` gives the text back, `reseal` seals a stored token again with today's
first key. `FernetBox` implements it with `cryptography`'s `MultiFernet` over the keys
in `CREDENTIALS_KEYS` (Fernet: AES-128-CBC with an HMAC-SHA256 tag, a timestamp in the
token). The first key seals and every key opens, so a key rotates by putting a new one
first; `manage.py rotate_credentials` then reseals every credential, and the old key is
removed once none uses it. Phase 5 puts a managed key service behind the same protocol.

Without keys the feature is off (`secret_box` returns None): nothing is ever derived
from `DJANGO_SECRET_KEY`, so a leaked session-signing key opens no credential.

What leaves this module never carries a secret: a key id is a short hash of the key
under a label of its own, and every failure is an exception with a fixed message (a
wrong key and a tampered token fail closed alike, `SecretUnreadableError`).
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings

KEY_ID_CHARS = 12
_KEY_ID_LABEL = b"intentguard.credentials-key:"


class SecretUnreadableError(Exception):
    """A stored token no configured key opens: a wrong key, or a token changed since it
    was sealed. Fixed message, so nothing about the token or the keys is repeated."""

    def __init__(self) -> None:
        super().__init__("The stored secret could not be opened with the configured keys")


class InvalidCredentialsKeyError(ValueError):
    """A `CREDENTIALS_KEYS` entry that is not a Fernet key (32 url-safe base64 bytes)."""

    def __init__(self, position: int) -> None:
        super().__init__(
            f"CREDENTIALS_KEYS entry {position} is not a Fernet key "
            "(generate one with `manage.py rotate_credentials --new-key`)"
        )


@dataclass(frozen=True, slots=True)
class Sealed:
    key_id: str  # which key sealed it: a hash, never the key
    token: str


class SecretBox(Protocol):
    def seal(self, text: str) -> Sealed:
        """`text` sealed with the current key."""
        ...

    def open(self, token: str) -> str:
        """The text `token` seals, or `SecretUnreadableError`."""
        ...

    def reseal(self, token: str) -> Sealed:
        """`token` sealed again with the current key, or `SecretUnreadableError`."""
        ...

    @property
    def current_key_id(self) -> str:
        """The id of the key that seals now."""
        ...


def key_id(key: str) -> str:
    """A key's id: the first characters of the SHA-256 of the key under a label."""
    return hashlib.sha256(_KEY_ID_LABEL + key.encode("ascii")).hexdigest()[:KEY_ID_CHARS]


def check_keys(keys: Sequence[str]) -> list[str]:
    """The keys, each a valid Fernet key, or `InvalidCredentialsKeyError` naming its
    position alone (the error never repeats a key)."""
    checked = []
    for position, raw in enumerate(keys, start=1):
        key = raw.strip()
        try:
            Fernet(key.encode("ascii"))
        except ValueError, UnicodeEncodeError:
            raise InvalidCredentialsKeyError(position) from None
        checked.append(key)
    return checked


def new_key() -> str:
    """A fresh Fernet key, for an operator rotating keys."""
    return Fernet.generate_key().decode("ascii")


class FernetBox:
    """`SecretBox` over Fernet keys: the first seals, every one opens."""

    def __init__(self, keys: Sequence[str]) -> None:
        checked = check_keys(keys)
        if not checked:
            msg = "a FernetBox needs at least one key"
            raise ValueError(msg)
        self._fernet = MultiFernet([Fernet(key.encode("ascii")) for key in checked])
        self._current = key_id(checked[0])

    @property
    def current_key_id(self) -> str:
        return self._current

    def seal(self, text: str) -> Sealed:
        token = self._fernet.encrypt(text.encode("utf-8")).decode("ascii")
        return Sealed(key_id=self._current, token=token)

    def open(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except InvalidToken, UnicodeError, ValueError:
            raise SecretUnreadableError from None

    def reseal(self, token: str) -> Sealed:
        try:
            rotated = self._fernet.rotate(token.encode("ascii")).decode("ascii")
        except InvalidToken, UnicodeError, ValueError:
            raise SecretUnreadableError from None
        return Sealed(key_id=self._current, token=rotated)


def secret_box() -> SecretBox | None:
    """The configured box, or None when `CREDENTIALS_KEYS` is empty: the feature is off."""
    keys: list[str] = list(getattr(settings, "CREDENTIALS_KEYS", []))
    return FernetBox(keys) if keys else None
