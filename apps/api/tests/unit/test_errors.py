import pytest

from intentguard.core.errors import (
    ConflictError,
    DomainError,
    FieldError,
    InvalidInputError,
    NotFoundError,
)


@pytest.mark.parametrize(
    ("exc", "status", "code"),
    [
        (NotFoundError, 404, "not_found"),
        (ConflictError, 409, "conflict"),
        (InvalidInputError, 422, "invalid_input"),
    ],
)
def test_error_mapping(exc: type[DomainError], status: int, code: str) -> None:
    err = exc("why", fields=[FieldError("f", "m")])
    assert err.status == status
    assert err.code == code
    assert err.detail == "why"
    assert err.fields[0].field == "f"
