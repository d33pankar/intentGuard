"""Credentials and consent rows as the database keeps them (ADR-0036): a key rotation
reseals every credential (`manage.py rotate_credentials`), a credential's endpoint and
model never change and its revocation is final (`trg_providercredential_pinned`), and
consents and calls are append-only."""

from __future__ import annotations

from io import StringIO

import pytest
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.utils import timezone

from intentguard.communications.models import LlmCall
from intentguard.core.secrets import FernetBox, key_id, new_key
from intentguard.orgs.models import EgressConsent, Membership, ProviderCredential
from intentguard.orgs.services import revoke_credential, secret_prefix
from support.llm import SECRET, consent, credential

pytestmark = pytest.mark.django_db


@pytest.mark.usefixtures("llm_enabled")
def test_a_rotation_reseals_every_credential_with_the_new_first_key(owner: Membership) -> None:
    old, new = new_key(), new_key()
    with override_settings(CREDENTIALS_KEYS=[old]):
        first = credential(owner, label="one")
        credential(owner, label="two", secret="")  # no secret: nothing to reseal
    assert first.key_id == key_id(old)

    out = StringIO()
    with override_settings(CREDENTIALS_KEYS=[new, old]):
        call_command("rotate_credentials", stdout=out)
        call_command("rotate_credentials", stdout=StringIO())  # again: nothing to do

    assert "1 credential(s) resealed" in out.getvalue() and SECRET not in out.getvalue()
    rotated = ProviderCredential.objects.get(pk=first.pk)
    assert rotated.key_id == key_id(new) and rotated.ciphertext != first.ciphertext
    assert FernetBox([new]).open(rotated.ciphertext) == SECRET


@pytest.mark.usefixtures("llm_enabled")
def test_a_rotation_without_the_old_key_stops_with_a_fixed_message(owner: Membership) -> None:
    with override_settings(CREDENTIALS_KEYS=[new_key()]):
        credential(owner)

    with override_settings(CREDENTIALS_KEYS=[new_key()]), pytest.raises(Exception) as stopped:
        call_command("rotate_credentials", stdout=StringIO())

    assert "keep the key that sealed it" in str(stopped.value) and SECRET not in str(stopped.value)


def test_the_new_key_option_prints_a_fernet_key_and_writes_nothing() -> None:
    out = StringIO()

    call_command("rotate_credentials", "--new-key", stdout=out)

    FernetBox([out.getvalue().strip()])  # a valid key


@pytest.mark.parametrize(
    ("field", "value"),
    [("base_url", "https://elsewhere.example:443/v1"), ("host", "x:1"), ("model", "other")],
)
@pytest.mark.usefixtures("llm_enabled")
def test_an_endpoint_and_a_model_never_change(owner: Membership, field: str, value: str) -> None:
    chosen = credential(owner)

    with pytest.raises(IntegrityError, match="never change"), transaction.atomic():
        ProviderCredential.objects.filter(pk=chosen.pk).update(**{field: value})


@pytest.mark.usefixtures("llm_enabled")
def test_a_revocation_is_final_and_no_credential_is_deleted(owner: Membership) -> None:
    chosen = credential(owner)
    revoke_credential(actor=owner, credential_id=chosen.pk)

    with pytest.raises(IntegrityError, match="final"), transaction.atomic():
        ProviderCredential.objects.filter(pk=chosen.pk).update(
            status="active", revoked_at=None, ciphertext="", key_id=""
        )
    with pytest.raises(IntegrityError, match="kept"), transaction.atomic():
        ProviderCredential.objects.filter(pk=chosen.pk).delete()
    ProviderCredential.objects.filter(pk=chosen.pk).update(last_used_at=timezone.now())


@pytest.mark.usefixtures("llm_enabled")
def test_consents_and_calls_are_append_only(owner: Membership) -> None:
    chosen = credential(owner)
    consent(owner)
    LlmCall.objects.create(
        org=owner.org, credential=chosen, purpose="test", outcome="ok", latency_ms=1
    )

    for rows in (EgressConsent.objects.all(), LlmCall.objects.all()):
        with pytest.raises(IntegrityError, match="append-only"), transaction.atomic():
            rows.update(updated_at=timezone.now())
        with pytest.raises(IntegrityError, match="append-only"), transaction.atomic():
            rows.delete()


@pytest.mark.parametrize(
    ("secret", "prefix"), [("", ""), ("sk-1", "s"), ("sk-abcdefgh", "sk"), ("x" * 64, "x" * 8)]
)
def test_a_prefix_is_at_most_eight_characters_and_a_quarter_of_the_secret(
    secret: str, prefix: str
) -> None:
    assert secret_prefix(secret) == prefix
