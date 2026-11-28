"""Reading which constraint a database error violated (core/db.py).

Services catch unique-constraint races by constraint name instead of returning
500, and error logs carry the SQLSTATE and constraint instead of the driver's
message, whose DETAIL line repeats the conflicting values.
"""

import pytest
from django.db import DataError, IntegrityError, connection, transaction
from django.db.transaction import TransactionManagementError

from intentguard.core.db import (
    database_error_fields,
    database_error_summary,
    is_database_error,
    sqlstate,
    violated_constraint,
)
from intentguard.customers.models import Customer
from intentguard.orgs.models import Organization

pytestmark = pytest.mark.django_db


def test_a_unique_violation_names_its_constraint_and_sqlstate(org: Organization) -> None:
    Customer.objects.create(org=org, mid="MID-RACE-1")
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        Customer.objects.create(org=org, mid="MID-RACE-1")

    assert violated_constraint(caught.value) == "uniq_customer_org_mid"
    assert sqlstate(caught.value) == "23505"


def test_the_constraint_is_found_through_wrapping_exceptions(org: Organization) -> None:
    Customer.objects.create(org=org, mid="MID-RACE-2")
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        Customer.objects.create(org=org, mid="MID-RACE-2")

    wrapped = RuntimeError("raised by application code")
    wrapped.__cause__ = caught.value
    assert violated_constraint(wrapped) == "uniq_customer_org_mid"


def test_an_error_without_a_constraint_has_only_a_sqlstate() -> None:
    with pytest.raises(DataError) as caught, transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SELECT 1 / 0")

    assert violated_constraint(caught.value) is None
    assert sqlstate(caught.value) == "22012"


def test_errors_that_never_reached_the_database_have_neither() -> None:
    error = ValueError("not a database error")
    assert violated_constraint(error) is None
    assert sqlstate(error) is None


def test_a_database_error_raised_while_handling_another_has_neither(org: Organization) -> None:
    """Only explicit chaining (`raise ... from`, as Django raises driver errors) says
    which driver error an exception is. An error raised while handling another one
    merely has it as its context, and must not be labelled with its SQLSTATE."""
    Customer.objects.create(org=org, mid="MID-RACE-3")
    with pytest.raises(TransactionManagementError) as caught:
        try:
            with transaction.atomic():
                Customer.objects.create(org=org, mid="MID-RACE-3")
        except IntegrityError:
            raise TransactionManagementError("could not roll back")  # noqa: B904

    assert isinstance(caught.value.__context__, IntegrityError)
    assert caught.value.__cause__ is None
    assert violated_constraint(caught.value) is None
    assert sqlstate(caught.value) is None
    assert sqlstate(caught.value.__context__) == "23505"


def test_database_error_fields_say_what_the_database_said(org: Organization) -> None:
    Customer.objects.create(org=org, mid="MID-RACE-4")
    with pytest.raises(IntegrityError) as unique, transaction.atomic():
        Customer.objects.create(org=org, mid="MID-RACE-4")
    with pytest.raises(DataError) as division, transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SELECT 1 / 0")
    never_sent = TransactionManagementError("not inside an atomic block")

    assert database_error_fields(unique.value) == {
        "error_type": "IntegrityError",
        "sqlstate": "23505",
        "constraint": "uniq_customer_org_mid",
    }
    assert database_error_fields(division.value) == {
        "error_type": "DataError",
        "sqlstate": "22012",
        "constraint": None,
    }
    assert database_error_fields(never_sent) == {
        "error_type": "TransactionManagementError",
        "sqlstate": None,
        "constraint": None,
    }
    assert (
        database_error_summary(unique.value) == "SQLSTATE 23505, constraint uniq_customer_org_mid"
    )
    assert database_error_summary(division.value) == "SQLSTATE 22012"
    assert database_error_summary(never_sent) == ""


def test_database_errors_are_django_and_driver_errors(org: Organization) -> None:
    Customer.objects.create(org=org, mid="MID-RACE-5")
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        Customer.objects.create(org=org, mid="MID-RACE-5")

    assert is_database_error(caught.value)
    assert is_database_error(caught.value.__cause__ or ValueError())  # psycopg's own error
    assert is_database_error(TransactionManagementError("never sent"))
    assert not is_database_error(RuntimeError("raised from a database error"))
