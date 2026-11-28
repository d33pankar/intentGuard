"""The secret box (ADR-0036): Fernet keys from `CREDENTIALS_KEYS`, the first sealing and
every one opening. A round trip; a rotation by a new first key; a wrong key and a
tampered token fail closed with a fixed message that repeats nothing."""

from __future__ import annotations

import pytest
from django.test import override_settings

from intentguard.core.secrets import (
    FernetBox,
    InvalidCredentialsKeyError,
    SecretUnreadableError,
    check_keys,
    key_id,
    new_key,
    secret_box,
)

SECRET = "sk-" + "test" + "-0123456789abcdefghij"  # put together: no line holds a key


def test_a_sealed_secret_opens_to_itself_and_names_its_key() -> None:
    key = new_key()
    box = FernetBox([key])

    sealed = box.seal(SECRET)

    assert SECRET not in sealed.token
    assert sealed.key_id == key_id(key) == box.current_key_id
    assert key not in sealed.key_id and len(sealed.key_id) == 12
    assert box.open(sealed.token) == SECRET


def test_two_seals_of_one_secret_differ() -> None:
    box = FernetBox([new_key()])

    assert box.seal(SECRET).token != box.seal(SECRET).token


def test_a_new_first_key_seals_and_the_old_one_still_opens() -> None:
    old, new = new_key(), new_key()
    sealed_before = FernetBox([old]).seal(SECRET)
    rotated = FernetBox([new, old])

    assert rotated.open(sealed_before.token) == SECRET
    resealed = rotated.reseal(sealed_before.token)
    assert resealed.key_id == key_id(new) != sealed_before.key_id
    assert FernetBox([new]).open(resealed.token) == SECRET  # the old key may go now


def test_a_wrong_key_fails_closed() -> None:
    sealed = FernetBox([new_key()]).seal(SECRET)

    with pytest.raises(SecretUnreadableError) as refused:
        FernetBox([new_key()]).open(sealed.token)

    assert SECRET not in str(refused.value) and sealed.token not in str(refused.value)
    assert refused.value.__cause__ is None and refused.value.__suppress_context__


@pytest.mark.parametrize("change", ["flip", "truncate", "garbage", "non_ascii"])
def test_a_tampered_token_fails_closed(change: str) -> None:
    box = FernetBox([new_key()])
    token = box.seal(SECRET).token
    tampered = {
        "flip": token[:-5] + ("A" if token[-5] != "A" else "B") + token[-4:],
        "truncate": token[:20],
        "garbage": "not-a-token",
        "non_ascii": token[:10] + "é" + token[11:],
    }[change]

    with pytest.raises(SecretUnreadableError):
        box.open(tampered)
    with pytest.raises(SecretUnreadableError):
        box.reseal(tampered)


def test_a_malformed_key_is_refused_by_its_position_alone() -> None:
    bad = "not-a-fernet-key-but-a-secret-looking-value"

    with pytest.raises(InvalidCredentialsKeyError) as refused:
        check_keys([new_key(), bad])

    assert "entry 2" in str(refused.value) and bad not in str(refused.value)


def test_no_keys_turns_the_feature_off() -> None:
    with override_settings(CREDENTIALS_KEYS=[]):
        assert secret_box() is None
    with override_settings(CREDENTIALS_KEYS=[new_key()]):
        assert secret_box() is not None


def test_nothing_is_derived_from_the_django_secret_key() -> None:
    """A box needs keys of its own: none configured, none made up."""
    with override_settings(CREDENTIALS_KEYS=[], SECRET_KEY="x" * 64):
        assert secret_box() is None
