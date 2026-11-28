"""The session's scope is the thread's before every statement (ADR-0039), whatever the
scopes, transactions, savepoints, rollbacks and releases around it.

Postgres undoes a `SET` made in a transaction or savepoint that rolls back, and nothing
tells Python. So the property is checked against the database itself: after each step of a
random program, a statement through Django reads the session's two settings, and they are
the thread's scope. The steps are not nested like `with` blocks on purpose: a scope may be
entered inside a transaction and left after it, which is where a rollback can leave the
session behind. The case the plan names (a scope entered inside a savepoint that then
rolls back, still entered) is an example of its own, not left to chance."""

from __future__ import annotations

import uuid
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Any

import pytest
from django.db import OperationalError, connection, transaction
from django.db.backends.base.base import BaseDatabaseWrapper
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from psycopg import sql

from intentguard.core import tenancy
from support import tenancy as scopes

if TYPE_CHECKING:
    from conftest import RenderedLogs

ALPHA = uuid.UUID("0192f0c0-0000-7000-8000-00000000000a")
BRAVO = uuid.UUID("0192f0c0-0000-7000-8000-00000000000b")
ENTER = ("alpha", "bravo", "auth", "system", "none")
STEPS = (*ENTER, "leave", "begin", "commit", "rollback", "release", "query")


def _scope(name: str) -> AbstractContextManager[None]:
    if name == "alpha":
        return tenancy.org_scope(ALPHA)
    if name == "bravo":
        return tenancy.org_scope(BRAVO)
    if name == "auth":
        return tenancy.auth_scope()
    if name == "system":
        return tenancy.system_scope("a random program's system scope")
    return tenancy.no_scope()


def _read_through_django() -> tuple[str, str]:
    """The session's settings as a statement of the code under test meets them: layer 4
    has run by the time the statement does."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT COALESCE(current_setting('app.org_id', true), ''),"
            " COALESCE(current_setting('app.scope', true), '')"
        )
        row = cursor.fetchone()
    return (str(row[0]), str(row[1]))


def _hooks() -> list[tuple[set[str], Any, bool]]:
    """The transaction's commit hooks as Django keeps them: the savepoints each was
    registered under, the hook, and whether it is robust."""
    hooks: list[tuple[set[str], Any, bool]] = connection.run_on_commit  # type: ignore[assignment]
    return list(hooks)


def _in_step() -> None:
    wanted = tenancy.current_scope().settings
    assert _read_through_django() == wanted
    assert scopes.session_scope() == wanted  # and it was not a one-statement repair


def _run(program: list[str]) -> None:
    entered: list[AbstractContextManager[None]] = []
    blocks: list[Any] = []
    try:
        with tenancy.no_scope():
            for step in program:
                if step in ENTER:
                    scope = _scope(step)
                    scope.__enter__()
                    entered.append(scope)
                elif step == "leave" and entered:
                    entered.pop().__exit__(None, None, None)
                elif step == "begin" and len(blocks) < 4:
                    block = transaction.atomic()
                    block.__enter__()
                    blocks.append(block)
                elif step in ("commit", "rollback") and blocks:
                    if step == "rollback":
                        transaction.set_rollback(True)
                    blocks.pop().__exit__(None, None, None)
                elif step == "release" and not blocks:
                    connection.close()  # handed back to the pool mid-work
                _in_step()
            while blocks:
                blocks.pop().__exit__(None, None, None)
                _in_step()
            while entered:
                entered.pop().__exit__(None, None, None)
                _in_step()
            assert tenancy.current_scope() == tenancy.NO_SCOPE
    finally:
        while blocks:
            transaction.set_rollback(True)
            blocks.pop().__exit__(None, None, None)
        while entered:
            entered.pop().__exit__(None, None, None)
    assert tenancy.out_of_step == []


@pytest.mark.django_db(transaction=True)
@settings(
    max_examples=150,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(st.lists(st.sampled_from(STEPS), min_size=1, max_size=24))
# The plan's named case: entered inside a savepoint that rolls back, still entered.
@example(["begin", "begin", "alpha", "rollback", "query", "commit", "leave"])
# The same for a whole transaction, and for a scope left only after the next one began.
@example(["begin", "alpha", "rollback", "query", "begin", "query", "commit", "leave"])
@example(["system", "begin", "alpha", "rollback", "begin", "query", "rollback", "leave", "leave"])
# A release keeps the SET; the rollback of the transaction around it does not.
@example(["begin", "begin", "bravo", "commit", "query", "rollback", "query", "leave"])
# Left inside a transaction that rolls back: the session returns to the scope left.
@example(["alpha", "begin", "leave", "rollback", "query"])
# The connection handed back while a scope is entered, and taken again.
@example(["alpha", "release", "query", "auth", "release", "leave", "leave"])
def test_after_every_step_the_sessions_scope_is_the_threads(program: list[str]) -> None:
    _run(program)


@pytest.mark.django_db(transaction=True)
def test_a_scope_entered_in_a_savepoint_that_rolls_back_is_applied_again() -> None:
    """Spike item 4 by name. The record of what was applied holds a witness in the
    transaction's commit hooks; the savepoint's rollback drops it, so the record is
    unknown and the very next statement applies the scope first."""
    with tenancy.no_scope(), transaction.atomic():
        savepoint = transaction.atomic()
        savepoint.__enter__()
        with tenancy.org_scope(ALPHA):
            assert _read_through_django() == (str(ALPHA), "org")
            [(under, witness, _)] = _hooks()
            assert len(under) == 1  # applied under the savepoint
            transaction.set_rollback(True)
            savepoint.__exit__(None, None, None)  # Postgres undoes the SET with it
            # The witness went with the savepoint, and the scope was applied again, in the
            # transaction around it, before the statement that followed (the `RELEASE`).
            [(under, again, _)] = _hooks()
            assert again is not witness and under == set()
            assert _read_through_django() == (str(ALPHA), "org")
            assert scopes.session_scope() == (str(ALPHA), "org")
        assert _read_through_django() == ("", "")


# A rollback Django's transaction API did not make: no hook of Django's saw it, so only the
# statement's text tells layer 4 that a `SET` may be gone.
BY_HAND: dict[str, str | sql.Composed] = {
    "a comment before it": "/* a note */ ROLLBACK TO SAVEPOINT by_hand",
    "a statement before it": "SELECT 1; ROLLBACK TO SAVEPOINT by_hand",
    "in lower case, on a second line": "\n  rollback to savepoint by_hand",
    "composed, not text": sql.SQL("ROLLBACK TO SAVEPOINT {}").format(sql.Identifier("by_hand")),
}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("form", BY_HAND)
def test_a_rollback_django_did_not_make_is_met_by_its_text(form: str) -> None:
    """A savepoint made by hand, an organization's scope entered after it, and a rollback to
    it that does not start with the word. Postgres undoes the `SET`, the witness stands (the
    savepoint is not one of Django's), and the record would be trusted: the next unfiltered
    query would run in the scope the transaction began in."""
    with tenancy.no_scope(), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SAVEPOINT by_hand")
        with tenancy.org_scope(ALPHA):
            assert _read_through_django() == (str(ALPHA), "org")
            with connection.cursor() as cursor:
                cursor.execute(BY_HAND[form])
            assert scopes.session_scope() == ("", "")  # the SET went with the savepoint
            assert _read_through_django() == (str(ALPHA), "org")  # and was applied again
            assert scopes.session_scope() == (str(ALPHA), "org")
        assert _read_through_django() == ("", "")


@pytest.mark.django_db(transaction=True)
def test_an_abort_of_a_transaction_begun_by_hand_is_met_by_its_text() -> None:
    """In autocommit, as Django believes: `BEGIN` by hand, a scope entered, then `ABORT`.
    The scope was recorded as applied for good, and the abort took it."""
    with tenancy.no_scope():
        with connection.cursor() as cursor:
            cursor.execute("BEGIN")
        with tenancy.org_scope(ALPHA):
            assert _read_through_django() == (str(ALPHA), "org")
            with connection.cursor() as cursor:
                cursor.execute("ABORT")
            assert scopes.session_scope() == ("", "")
            assert _read_through_django() == (str(ALPHA), "org")
            assert scopes.session_scope() == (str(ALPHA), "org")
        assert _read_through_django() == ("", "")


@pytest.mark.parametrize(
    ("statement", "may_undo"),
    [
        ("ROLLBACK", True),
        ("ROLLBACK TO SAVEPOINT s1", True),
        ("-- why\nRollback To Savepoint s1", True),
        ("SELECT 1; abort", True),
        ("ABORT;", True),
        (sql.SQL("SELECT 1"), True),  # not text: it cannot be read
        (b"SELECT 1", True),
        ("SELECT 1", False),
        ("RELEASE SAVEPOINT s1", False),
        # The word, not its letters: a column that holds them is no rollback.
        ('SELECT "aborted_at", "rollbacks" FROM t', False),
        ("", False),
    ],
)
def test_what_layer_4_takes_for_a_rollback(statement: object, may_undo: bool) -> None:
    assert tenancy._may_undo(statement) is may_undo


@pytest.mark.django_db(transaction=True)
def test_the_scope_statements_are_not_queries_of_the_code_under_test(
    django_assert_num_queries: Any,
) -> None:
    """Entering and leaving a scope, a checkout and a repair send statements, through the
    driver's own cursor: a query count sees only the code's own."""
    connection.close()
    with django_assert_num_queries(2), tenancy.org_scope(ALPHA):
        _read_through_django()
        with tenancy.system_scope("a nested scope in a query count"):
            _read_through_django()


@pytest.mark.django_db(transaction=True)
def test_an_organizations_scope_needs_an_id_and_a_system_scope_a_reason() -> None:
    with pytest.raises(TypeError):
        tenancy.org_scope(None)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        tenancy.org_scope(str(ALPHA))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="reason"):
        tenancy.system_scope(" ")
    assert tenancy.current_scope().kind == tenancy.SYSTEM  # the test's own, untouched


@pytest.mark.django_db(transaction=True)
def test_leaving_a_scope_in_a_failed_transaction_does_not_hide_the_failure() -> None:
    """A statement fails inside a scope inside a transaction: the transaction takes no
    statement until it rolls back, so leaving the scope sends none, the error that reaches
    the caller is the statement's, and the next statement after the rollback is in step."""
    from django.db import DatabaseError

    with tenancy.no_scope():
        with (
            pytest.raises(DatabaseError),
            transaction.atomic(),
            tenancy.org_scope(ALPHA),
            connection.cursor() as cursor,
        ):
            cursor.execute("SELECT 1 / 0")
        assert _read_through_django() == ("", "")
        assert scopes.session_scope() == ("", "")


# ---- a scope statement that fails ----------------------------------------------------------------


def _failing_apply(monkeypatch: pytest.MonkeyPatch) -> list[tenancy.Scope]:
    """`_apply` made to fail, once, for each scope put in the list it returns."""
    real = tenancy._apply
    fail_for: list[tenancy.Scope] = []

    def apply(wrapper: BaseDatabaseWrapper, scope: tenancy.Scope) -> None:
        if scope in fail_for:
            fail_for.remove(scope)
            raise OperationalError("the server closed the connection: a row's values")
        real(wrapper, scope)

    monkeypatch.setattr(tenancy, "_apply", apply)
    return fail_for


@pytest.mark.django_db(transaction=True)
def test_a_scope_that_cannot_be_applied_is_not_entered(monkeypatch: pytest.MonkeyPatch) -> None:
    """Entering: the error reaches the caller, the block does not run, and the thread is in
    the scope it was in before, as its session is by the next statement."""
    ran: list[bool] = []
    with tenancy.no_scope():
        connection.ensure_connection()
        fail_for = _failing_apply(monkeypatch)
        fail_for.append(tenancy.Scope(kind=tenancy.ORG, org_id=ALPHA))
        with pytest.raises(OperationalError), tenancy.org_scope(ALPHA):
            ran.append(True)
        assert ran == [] and fail_for == []
        assert tenancy.current_scope() == tenancy.NO_SCOPE
        assert _read_through_django() == ("", "")
        assert scopes.session_scope() == ("", "")


@pytest.mark.django_db(transaction=True)
def test_a_scope_that_cannot_be_restored_is_logged_and_applied_before_the_next_statement(
    monkeypatch: pytest.MonkeyPatch, rendered_logs: RenderedLogs
) -> None:
    """Leaving: a database error there never hides the block's own outcome. It is logged by
    its type, the session's record is unknown, and layer 4 gives the session the thread's
    scope before the next statement runs (not a known difference: nothing is out of step)."""
    with tenancy.no_scope():
        connection.ensure_connection()
        fail_for = _failing_apply(monkeypatch)
        with tenancy.org_scope(ALPHA):
            assert _read_through_django() == (str(ALPHA), "org")
            fail_for.append(tenancy.NO_SCOPE)  # the scope to go back to
        assert fail_for == []
        [left] = rendered_logs.named("tenancy_scope_not_restored")
        assert left["error_type"] == "OperationalError"
        assert "a row's values" not in rendered_logs.text
        assert tenancy.current_scope() == tenancy.NO_SCOPE
        assert scopes.session_scope() == (str(ALPHA), "org")  # the session was left behind
        assert _read_through_django() == ("", "")  # and caught up before the statement
        assert scopes.session_scope() == ("", "")
    assert tenancy.out_of_step == []


@pytest.mark.django_db(transaction=True)
def test_a_requests_scope_is_entered_only_inside_a_boundary() -> None:
    """Outside `request_boundary` nothing would leave it: none is entered, the answer is
    False, and neither the thread nor its session changes."""
    with tenancy.no_scope():
        assert tenancy.enter_request_org(ALPHA) is False
        assert tenancy.current_scope() == tenancy.NO_SCOPE
        assert _read_through_django() == ("", "")
        with tenancy.request_boundary():
            assert tenancy.enter_request_org(ALPHA) is True
            assert scopes.in_org(tenancy.current_scope(), ALPHA)
            assert _read_through_django() == (str(ALPHA), "org")
        assert tenancy.current_scope() == tenancy.NO_SCOPE
        assert _read_through_django() == ("", "")
    with pytest.raises(TypeError):
        tenancy.enter_request_org(str(ALPHA))  # type: ignore[arg-type]
