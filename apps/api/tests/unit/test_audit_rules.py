"""The audit trail's vocabulary (ADR-0016): actions, actors and change sets.

Framework-free, like the rest of `domain`. A change set never carries the value of a
personal-data field, only that it changed: audit rows cannot be redacted later.
"""

from __future__ import annotations

import json
import re
import uuid

import pytest
from hypothesis import given
from hypothesis import strategies as st

from intentguard.domain.audit import ActorKind, AuditAction, AuditActor, changes_between

CANARY = "zz-canary-"
FIELD_NAMES = st.sampled_from(["full_name", "address", "phone", "email", "name", "status"])
VALUES = st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=20))


def test_action_names_are_unique_and_dotted() -> None:
    names = [action.value for action in AuditAction]
    assert len(names) == len(set(names))
    for name in names:
        assert re.fullmatch(r"[a-z_]+\.[a-z_]+", name), name


@given(
    pii_fields=st.sets(FIELD_NAMES, min_size=1),
    before=st.dictionaries(FIELD_NAMES, VALUES),
    after_suffix=st.text(min_size=1, max_size=10),
)
def test_a_personal_data_field_never_shows_its_values(
    pii_fields: set[str], before: dict[str, object], after_suffix: str
) -> None:
    """Whatever the values, a PII field's old and new values stay out of the change set;
    it only says the field changed."""
    old = {field: f"{CANARY}old-{field}" for field in pii_fields} | before
    new = {field: f"{CANARY}new-{field}-{after_suffix}" for field in pii_fields}

    changes = changes_between(old, new, pii=pii_fields)

    assert CANARY not in json.dumps(changes)
    for field in pii_fields:
        if old.get(field) != new[field]:
            assert changes[field] == {"changed": True}


def test_a_changed_field_shows_its_values_and_an_unchanged_one_is_left_out() -> None:
    before = {"name": "Gold", "status": "active", "is_archived": False}
    after = {"name": "Gold Plus", "status": "active", "is_archived": True}

    assert changes_between(before, after) == {
        "is_archived": {"before": False, "after": True},
        "name": {"before": "Gold", "after": "Gold Plus"},
    }


def test_a_field_only_one_side_has_counts_as_changed() -> None:
    assert changes_between({}, {"retention_days": 30}) == {
        "retention_days": {"before": None, "after": 30}
    }
    assert changes_between({"full_name": "Asha"}, {}, pii={"full_name"}) == {
        "full_name": {"changed": True}
    }


def test_nothing_changed_is_an_empty_change_set() -> None:
    assert changes_between({"name": "Gold"}, {"name": "Gold"}) == {}


def test_each_actor_kind_has_its_shape_and_display() -> None:
    user_id, key_id = uuid.uuid7(), uuid.uuid7()

    member = AuditActor(
        kind=ActorKind.MEMBER, user_id=user_id, display="owner@example.com", role="owner"
    )
    key = AuditActor(kind=ActorKind.API_KEY, api_key_id=key_id, display="crm (ig_1a2b3c4d)")
    system = AuditActor.system("bootstrap")

    assert (member.user_id, member.api_key_id, member.display) == (
        user_id,
        None,
        "owner@example.com",
    )
    assert (key.user_id, key.api_key_id, key.role) == (None, key_id, "")
    assert (system.kind, system.user_id, system.api_key_id, system.display) == (
        ActorKind.SYSTEM,
        None,
        None,
        "bootstrap",
    )


@pytest.mark.parametrize(
    ("kind", "user_id", "api_key_id"),
    [
        (ActorKind.MEMBER, None, None),
        (ActorKind.MEMBER, uuid.uuid7(), uuid.uuid7()),
        (ActorKind.API_KEY, None, None),
        (ActorKind.API_KEY, uuid.uuid7(), uuid.uuid7()),
        (ActorKind.SYSTEM, uuid.uuid7(), None),
        (ActorKind.SYSTEM, None, uuid.uuid7()),
    ],
)
def test_an_actor_of_the_wrong_shape_is_refused(
    kind: ActorKind, user_id: uuid.UUID | None, api_key_id: uuid.UUID | None
) -> None:
    """The shape the database's check enforces (`ck_auditevent_actor_shape`): a member
    names a user, an API key names a key, the system names neither."""
    with pytest.raises(ValueError, match="actor"):
        AuditActor(kind=kind, user_id=user_id, api_key_id=api_key_id, display="x")
