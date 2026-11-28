import uuid
from typing import TYPE_CHECKING

import pytest
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.test import Client
from django.urls import path
from ninja import NinjaAPI
from ninja.errors import HttpError
from ninja.testing import TestClient

from intentguard.api.handlers import register_exception_handlers
from intentguard.core.errors import ConflictError, FieldError, InvalidInputError
from intentguard.customers.models import Customer, CustomerIdentifier
from intentguard.orgs.models import Organization

if TYPE_CHECKING:
    from conftest import RenderedLogs

# An identifier value: Postgres repeats it in a unique violation's DETAIL line, and
# it must reach neither the logs nor a response.
CANARY_PHONE = "+14155550142"
CANARY_DIGITS = CANARY_PHONE.removeprefix("+")
# A secret path parameter: the logs show it by its name.
CANARY_TOKEN = "canary-token-71c4e9a0b2d8"

api = NinjaAPI(urls_namespace="test-errors")
register_exception_handlers(api)


@api.get("/conflict", auth=None)
def conflict(request: HttpRequest) -> None:
    raise ConflictError("already exists")


@api.get("/invalid", auth=None)
def invalid(request: HttpRequest) -> None:
    raise InvalidInputError("bad", fields=[FieldError("email", "required")])


@api.get("/http", auth=None)
def http(request: HttpRequest) -> None:
    raise HttpError(418, "teapot")


@api.get("/boom", auth=None)
def boom(request: HttpRequest) -> None:
    raise RuntimeError("secret internals")


@api.get("/typed", auth=None)
def typed(request: HttpRequest, n: int) -> dict[str, int]:
    return {"n": n}


def give_the_canary_phone_again(customer_id: uuid.UUID) -> None:
    """A real unique violation: a second customer phone with the value of the first."""
    customer = Customer.objects.get(pk=customer_id)
    with transaction.atomic():
        CustomerIdentifier.objects.create(
            org=customer.org,
            customer=customer,
            kind="phone",
            value_normalized=CANARY_PHONE,
            value_raw=CANARY_PHONE,
            position=2,
        )


@api.post("/duplicate-phone", auth=None)
def duplicate_phone(request: HttpRequest, customer_id: uuid.UUID) -> None:
    give_the_canary_phone_again(customer_id)


@api.post("/links/{token}/duplicate-phone", auth=None)
def duplicate_phone_by_link(request: HttpRequest, token: str, customer_id: uuid.UUID) -> None:
    give_the_canary_phone_again(customer_id)


@api.post("/links/{token}/boom", auth=None)
def boom_by_link(request: HttpRequest, token: str) -> None:
    raise RuntimeError("the link store is down")


def plain_duplicate_phone(request: HttpRequest) -> HttpResponse:
    """A plain Django view (like the allauth and admin ones): its errors reach
    Django's handler, which logs them through `django.request` and django-structlog."""
    give_the_canary_phone_again(uuid.UUID(request.GET["customer_id"]))
    return HttpResponse()


# The same API behind the real middleware stack, which binds the request id.
urlpatterns = [
    path("test-errors/", api.urls),
    path("plain/duplicate-phone", plain_duplicate_phone),
]

client = TestClient(api)


@pytest.fixture
def canary_customer(org: Organization) -> Customer:
    customer = Customer.objects.create(org=org, mid="MID-CANARY")
    CustomerIdentifier.objects.create(
        org=org,
        customer=customer,
        kind="phone",
        value_normalized=CANARY_PHONE,
        value_raw=CANARY_PHONE,
        position=1,
    )
    return customer


def test_domain_error_maps_to_status_and_code() -> None:
    res = client.get("/conflict")
    assert res.status_code == 409
    assert res.json()["error"] == {
        "code": "conflict",
        "title": "Conflict",
        "detail": "already exists",
        "fields": [],
        "instance": None,
    }


def test_field_errors_are_listed() -> None:
    res = client.get("/invalid")
    assert res.status_code == 422
    assert res.json()["error"]["fields"] == [{"field": "email", "message": "required"}]


def test_ninja_validation_error_uses_the_envelope() -> None:
    res = client.get("/typed?n=notanumber")
    assert res.status_code == 422
    body = res.json()
    assert body["success"] is False
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["fields"][0]["field"].endswith("n")


def test_http_error_keeps_status() -> None:
    res = client.get("/http")
    assert res.status_code == 418
    assert res.json()["error"]["title"] == "teapot"


def test_unhandled_error_never_leaks_internals() -> None:
    res = client.get("/boom")
    assert res.status_code == 500
    assert "secret" not in res.content.decode()
    assert res.json()["error"]["code"] == "internal_error"


def test_other_unhandled_errors_keep_their_traceback_in_the_log(
    rendered_logs: RenderedLogs,
) -> None:
    """Only database errors lose their message: for anything else the traceback,
    message included, is the main debugging aid (the response never carries it)."""
    client.get("/boom")
    logs = rendered_logs.text
    assert "unhandled_api_error" in logs
    assert "Traceback (most recent call last)" in logs
    assert "RuntimeError: secret internals" in logs


@pytest.mark.django_db
@pytest.mark.urls(__name__)
def test_database_errors_log_no_values(
    canary_customer: Customer, rendered_logs: RenderedLogs
) -> None:
    res = Client().post(
        f"/test-errors/duplicate-phone?customer_id={canary_customer.pk}",
        headers={"X-Request-ID": "req-db-error-7781"},
    )

    assert res.status_code == 500
    assert res.json()["error"]["code"] == "internal_error"
    assert CANARY_DIGITS not in res.content.decode()
    logs = rendered_logs.text
    assert CANARY_DIGITS not in logs
    # What the database said about the error is logged instead, with the request.
    assert "unhandled_api_error" in logs and "IntegrityError" in logs
    assert "23505" in logs and "uniq_identifier_org_kind_value" in logs
    assert "/test-errors/duplicate-phone" in logs and "req-db-error-7781" in logs
    # The frames stay: they show where the write failed.
    assert "give_the_canary_phone_again" in logs
    [event] = rendered_logs.named("unhandled_api_error")
    assert {key: event[key] for key in ("error_type", "sqlstate", "constraint")} == {
        "error_type": "IntegrityError",
        "sqlstate": "23505",
        "constraint": "uniq_identifier_org_kind_value",
    }
    assert "exc_info" not in event  # a traceback ends with the exception's message


@pytest.mark.django_db
@pytest.mark.urls(__name__)
@pytest.mark.parametrize(
    ("failure", "logged"),
    [
        pytest.param("duplicate-phone", "uniq_identifier_org_kind_value", id="database-error"),
        pytest.param("boom", "RuntimeError: the link store is down", id="other-error"),
    ],
)
def test_unhandled_errors_log_a_secret_path_parameter_by_its_name(
    canary_customer: Customer, rendered_logs: RenderedLogs, failure: str, logged: str
) -> None:
    """Both ways an unexpected error is logged name the path as the request log lines
    do (core/request_logging.py)."""
    res = Client().post(
        f"/test-errors/links/{CANARY_TOKEN}/{failure}?customer_id={canary_customer.pk}"
    )

    assert res.status_code == 500
    [event] = rendered_logs.named("unhandled_api_error")
    assert event["path"] == f"/test-errors/links/{{token}}/{failure}"
    assert logged in rendered_logs.text  # what each way logs besides the path
    assert CANARY_TOKEN not in rendered_logs.text
    assert CANARY_DIGITS not in rendered_logs.text


@pytest.mark.django_db
@pytest.mark.urls(__name__)
def test_database_errors_outside_the_api_log_no_values(
    canary_customer: Customer, rendered_logs: RenderedLogs
) -> None:
    res = Client(raise_request_exception=False).get(
        f"/plain/duplicate-phone?customer_id={canary_customer.pk}"
    )

    assert res.status_code == 500
    assert CANARY_DIGITS not in res.content.decode()
    logs = rendered_logs.text
    assert "request_failed" in logs and "Internal Server Error" in logs
    assert CANARY_DIGITS not in logs
    assert "23505" in logs and "uniq_identifier_org_kind_value" in logs
    assert "give_the_canary_phone_again" in logs
