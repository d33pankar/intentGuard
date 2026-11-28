"""API-key requests are not CSRF-checked; a request carrying the session cookie always is.

Every client here but the `test-client` comparison cases enforces CSRF
(`enforce_csrf_checks=True`), as browsers and servers meet it. Django's default test
client skips the check, and that hid how Ninja's own SessionAuth refused every API-key
write: it checks CSRF before it reads its cookie and raises a 403, and Ninja's auth loop
stops at the first auth class that raises, so `api_key_auth` never ran for a cookie-less
integrator. `core.auth.SessionAuth` steps aside when the request carries no session
cookie, and checks CSRF exactly as before when it does, whatever else the request
carries. Every write that accepts a key is sent over WSGI (`Client`) and over ASGI
(`AsyncClient`), the interface the deployed API serves (uvicorn).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from functools import partial
from http.cookies import SimpleCookie
from typing import TYPE_CHECKING

import pytest
from asgiref.sync import async_to_sync
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import AsyncClient, Client, override_settings

from intentguard.api.v1 import api
from intentguard.catalog.models import Product
from intentguard.communications.models import Batch, BatchRecord, Communication, Source
from intentguard.communications.services import mark_record_failed
from intentguard.contacts.models import ContactAttempt
from intentguard.contacts.services import COLUMNS
from intentguard.core.tabular import write_csv
from intentguard.orgs.auth import api_key_auth
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import issue_api_key, revoke_api_key

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedASGIResponse, _MonkeyPatchedWSGIResponse

    type Response = _MonkeyPatchedWSGIResponse | _MonkeyPatchedASGIResponse

pytestmark = pytest.mark.django_db

JSON = "application/json"
TEXT = (
    "Customer Name: Asha\nDate of Call: 2026-10-17\n---\n"
    "Agent: Hello Asha, this is about our gold card offer.\n"
    "Customer: Yes, send me the details please."
)
BODY = {
    "text": TEXT,
    "product_code": "gold-card",
    "customer": {"phone": "+91 98765 43210", "full_name": "Asha"},
    "date_of_call": "2026-10-17",
}
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
PRODUCTION_SESSION_COOKIE = "__Host-ig_session"  # config/settings/prod.py over https

type Problem = tuple[int, str, str]
CSRF_REFUSED: Problem = (403, "http_error", "CSRF check Failed")
UNAUTHORIZED: Problem = (401, "unauthorized", "Authentication required")


def bearer(secret: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {secret}"}


def problem(res: Response) -> Problem:
    """A refusal's status and problem code and title, after checking the envelope."""
    body = res.json()
    assert body["success"] is False and body["data"] is None, body
    return res.status_code, body["error"]["code"], body["error"]["title"]


def transcript() -> SimpleUploadedFile:
    return SimpleUploadedFile("call.txt", TEXT.encode(), content_type="text/plain")


class AsgiClient:
    """AsyncClient(enforce_csrf_checks=True) with a `post` that waits for its response,
    so the senders below drive it as they drive Client. The deployed API serves ASGI
    requests (uvicorn), which read cookies and headers from the scope. The senders put
    the key on each request: AsyncClient(headers=...) stores WSGI-style names, which
    reach ASGI as `http-authorization`."""

    def __init__(self) -> None:
        self._client = AsyncClient(enforce_csrf_checks=True)
        self.post = async_to_sync(self._client.post)

    @property
    def cookies(self) -> SimpleCookie:
        return self._client.cookies


type Integration = Client | AsgiClient

# The clients an integrator's request is sent with, each new: no cookies, no CSRF token.
CLIENTS: dict[str, Callable[[], Integration]] = {
    "test-client": Client,  # Django's default skips the CSRF check: the comparison
    "wsgi": partial(Client, enforce_csrf_checks=True),
    "asgi": AsgiClient,
}


# ---- every write that accepts an API key: how an integrator sends it, what comes back --


def create(client: Integration, headers: dict[str, str]) -> Response:
    return client.post("/api/v1/communications", BODY, content_type=JSON, headers=headers)


def upload(client: Integration, headers: dict[str, str]) -> Response:
    form = {
        "file": transcript(),
        "product_code": "gold-card",
        "phone": "+91 98765 43210",
        "full_name": "Asha",
        "date_of_call": "2026-10-17",
    }
    return client.post("/api/v1/communications/upload", form, headers=headers)


def extract(client: Integration, headers: dict[str, str]) -> Response:
    return client.post("/api/v1/communications/extract", {"file": transcript()}, headers=headers)


def created(res: Response) -> None:
    assert res.status_code == 202, res.json()
    comm = res.json()["data"]["communication"]
    assert (comm["source"], comm["status"]) == ("api", "pending")
    assert comm["customer"]["mid"] == "MID-000001" and comm["text"] == TEXT
    assert Communication.objects.get(pk=comm["id"]).source == Source.API


def uploaded(res: Response) -> None:
    assert res.status_code == 202, res.json()
    comm = res.json()["data"]["communication"]
    assert (comm["source"], comm["status"]) == ("api", "pending")
    assert comm["has_raw"] and comm["text_chars"] == len(TEXT)
    assert Communication.objects.get(pk=comm["id"]).raw_filename == "call.txt"


def extracted(res: Response) -> None:
    assert res.status_code == 200, res.json()
    data = res.json()["data"]
    assert data["fields"]["customer_name"] == {"value": "Asha", "found": True}
    assert data["fields"]["date_of_call"]["value"] == "2026-10-17"
    assert data["scope"] == "customer" and data["customer_turns"] == 1
    assert not Communication.objects.exists()  # a preview stores nothing


ATTEMPT_FIELDS = {
    "event_id": "key-1",
    "occurred_at": "2026-10-30T09:00:00+00:00",
    "channel": "call",
    "outcome": "connected",
    "product_code": "gold-card",
}
ATTEMPT_CUSTOMER = {"phone": "+91 98765 43210", "full_name": "Asha"}


def attempts_create(client: Integration, headers: dict[str, str]) -> Response:
    body = {"attempts": [{**ATTEMPT_FIELDS, "customer": ATTEMPT_CUSTOMER}]}
    return client.post("/api/v1/contact-attempts", body, content_type=JSON, headers=headers)


def attempts_import(client: Integration, headers: dict[str, str]) -> Response:
    rows = [{**ATTEMPT_FIELDS, **ATTEMPT_CUSTOMER}]
    upload = SimpleUploadedFile("attempts.csv", write_csv(COLUMNS, rows), content_type="text/csv")
    return client.post("/api/v1/contact-attempts/import", {"file": upload}, headers=headers)


def attempts_recorded(res: Response) -> None:
    assert res.status_code == 200, res.json()
    data = res.json()["data"]
    assert (data["created"], data["results"]) == (1, []) or data["results"][0][
        "status"
    ] == "created"
    assert ContactAttempt.objects.get(event_id="key-1").customer.mid == "MID-000001"


BATCH_RECORD = {
    "text": TEXT,
    "product_code": "gold-card",
    "customer": {"phone": "+91 98765 43210"},
}


def batches_create(client: Integration, headers: dict[str, str]) -> Response:
    body = {"records": [BATCH_RECORD], "finalize": True}
    return client.post("/api/v1/batches", body, content_type=JSON, headers=headers)


def batches_upload(client: Integration, headers: dict[str, str]) -> Response:
    line = json.dumps({"text": TEXT, "product_code": "gold-card", "phone": "+91 98765 43210"})
    upload = SimpleUploadedFile("calls.jsonl", (line + "\n").encode())
    return client.post("/api/v1/batches/upload", {"file": upload}, headers=headers)


def _open_batch_id(client: Integration, headers: dict[str, str]) -> str:
    """An open batch made with the same credentials; a made-up id when they are refused
    (the write is then refused before the id is looked at)."""
    created = client.post("/api/v1/batches", {}, content_type=JSON, headers=headers)
    if created.status_code != 201:
        return str(uuid.uuid4())
    return str(created.json()["data"]["id"])


def batches_records_add(client: Integration, headers: dict[str, str]) -> Response:
    url = f"/api/v1/batches/{_open_batch_id(client, headers)}/records"
    return client.post(url, {"records": [BATCH_RECORD]}, content_type=JSON, headers=headers)


def batches_finalize(client: Integration, headers: dict[str, str]) -> Response:
    batch_id = _open_batch_id(client, headers)
    if Batch.objects.filter(pk=batch_id).exists():
        add = f"/api/v1/batches/{batch_id}/records"
        client.post(add, {"records": [BATCH_RECORD]}, content_type=JSON, headers=headers)
    return client.post(f"/api/v1/batches/{batch_id}/finalize", headers=headers)


def batches_cancel(client: Integration, headers: dict[str, str]) -> Response:
    batch_id = _open_batch_id(client, headers)
    if Batch.objects.filter(pk=batch_id).exists():
        add = f"/api/v1/batches/{batch_id}/records"
        client.post(add, {"records": [BATCH_RECORD]}, content_type=JSON, headers=headers)
    return client.post(f"/api/v1/batches/{batch_id}/cancel", headers=headers)


def batches_retry(client: Integration, headers: dict[str, str]) -> Response:
    created = client.post(
        "/api/v1/batches",
        {"records": [BATCH_RECORD], "finalize": True},
        content_type=JSON,
        headers=headers,
    )
    made = created.status_code == 201
    batch_id = str(created.json()["data"]["id"]) if made else str(uuid.uuid4())
    record = BatchRecord.objects.filter(batch_id=batch_id).first()
    if record is not None:
        mark_record_failed(record.pk, "OperationalError", attempt=4)
    return client.post(f"/api/v1/batches/{batch_id}/retry", headers=headers)


def batch_retried(res: Response) -> None:
    assert res.status_code == 200, res.json()
    data = res.json()["data"]
    assert data["records"] == 1
    batch = Batch.objects.get(pk=data["batch"]["id"])
    assert batch.status == "processing"
    assert BatchRecord.objects.get(batch=batch).outcome == "pending"


def batch_cancelled(res: Response) -> None:
    assert res.status_code == 200, res.json()
    batch = Batch.objects.get(pk=res.json()["data"]["id"])
    assert batch.status == "cancelled"
    assert BatchRecord.objects.get(batch=batch).outcome == "cancelled"


def batch_accepted(res: Response) -> None:
    assert res.status_code in (200, 201, 202), res.json()
    batch = Batch.objects.get(pk=res.json()["data"]["id"])
    assert batch.api_key_id is not None and batch.created_by_id is None
    assert BatchRecord.objects.filter(batch=batch).count() == 1


type Send = Callable[[Integration, dict[str, str]], Response]
type Check = Callable[[Response], None]

# test_every_write_that_accepts_api_keys_is_listed keeps this table complete.
KEY_WRITES: dict[str, tuple[Send, Check]] = {
    "communications_create": (create, created),
    "communications_upload": (upload, uploaded),
    "communications_extract": (extract, extracted),
    "contact_attempts_create": (attempts_create, attempts_recorded),
    "contact_attempts_import": (attempts_import, attempts_recorded),
    "batches_create": (batches_create, batch_accepted),
    "batches_upload": (batches_upload, batch_accepted),
    "batches_records_add": (batches_records_add, batch_accepted),
    "batches_finalize": (batches_finalize, batch_accepted),
    "batches_cancel": (batches_cancel, batch_cancelled),
    "batches_retry": (batches_retry, batch_retried),
}


# ---- an integrator: a key, no cookies, no CSRF token -----------------------------------


@pytest.mark.parametrize("via", list(CLIENTS))
@pytest.mark.parametrize("operation_id", sorted(KEY_WRITES))
def test_an_api_key_write_needs_no_csrf_token(
    org: Organization, product: Product, operation_id: str, via: str
) -> None:
    """The strict clients, over WSGI and ASGI, get what Django's default test client gets."""
    issued = issue_api_key(org=org, name="integration", scopes=[], created_by=None)
    send, check = KEY_WRITES[operation_id]
    integration = CLIENTS[via]()
    assert not integration.cookies

    check(send(integration, bearer(issued.secret)))


@pytest.mark.parametrize("via", ["wsgi", "asgi"])
@pytest.mark.parametrize("credential", ["none", "unknown", "revoked"])
@pytest.mark.parametrize("operation_id", sorted(KEY_WRITES))
def test_a_refused_key_gets_401_not_a_csrf_refusal(
    org: Organization, product: Product, operation_id: str, credential: str, via: str
) -> None:
    """Without the session cookie nothing but the key can authenticate the request, so
    a missing, unknown or revoked key is refused as unauthenticated."""
    revoked = issue_api_key(org=org, name="old", scopes=[], created_by=None)
    revoke_api_key(revoked.api_key)
    headers = {
        "none": {},
        "unknown": bearer("ig_00000000_not-a-key"),
        "revoked": bearer(revoked.secret),
    }[credential]
    send, _ = KEY_WRITES[operation_id]

    assert problem(send(CLIENTS[via](), headers)) == UNAUTHORIZED
    assert not Communication.objects.exists() and not ContactAttempt.objects.exists()


# ---- the session cookie: CSRF is checked whatever else the request carries --------------


@pytest.mark.parametrize("signed_in", [True, False], ids=["member-session", "stale-cookie"])
def test_a_session_cookie_is_csrf_checked_even_beside_a_valid_key(
    owner: Membership, product: Product, signed_in: bool
) -> None:
    """A cross-site forgery carries the victim's session cookie, so its presence, not
    its validity, decides. With the token the session acts when it is valid
    (`orgs.context.current_actor` prefers the member), the key otherwise."""
    issued = issue_api_key(org=owner.org, name="integration", scopes=[], created_by=None)
    browser = Client(enforce_csrf_checks=True)
    if signed_in:
        browser.force_login(owner.user)
    else:
        browser.cookies[settings.SESSION_COOKIE_NAME] = "no-such-session"

    assert problem(create(browser, bearer(issued.secret))) == CSRF_REFUSED
    assert not Communication.objects.exists()

    token = browser.get("/api/v1/csrf").json()["data"]["csrf_token"]
    accepted = create(browser, {**bearer(issued.secret), "X-CSRFToken": token})
    assert accepted.status_code == 202, accepted.json()
    source = accepted.json()["data"]["communication"]["source"]
    assert source == ("ui" if signed_in else "api")


def test_the_session_cookie_name_is_read_per_request(owner: Membership, product: Product) -> None:
    """The check reads SESSION_COOKIE_NAME per request, so it follows the setting even
    when it changes after import, as override_settings changes it here to production's
    `__Host-ig_session`. Ninja's SessionAuth.param_name keeps the name it read when
    ninja.security.session was imported, so a check against it would wave this session
    through unchecked. A production process imports that module under the production
    settings, so there param_name and SESSION_COOKIE_NAME are both `__Host-ig_session`
    (over https): the per-request read closes no production gap."""
    issued = issue_api_key(org=owner.org, name="integration", scopes=[], created_by=None)
    with override_settings(SESSION_COOKIE_NAME=PRODUCTION_SESSION_COOKIE):
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(owner.user)
        assert list(browser.cookies) == [PRODUCTION_SESSION_COOKIE]

        assert problem(create(browser, bearer(issued.secret))) == CSRF_REFUSED
        assert not Communication.objects.exists()
        created(create(Client(enforce_csrf_checks=True), bearer(issued.secret)))


# ---- completeness -----------------------------------------------------------------------


def test_every_write_that_accepts_api_keys_is_listed() -> None:
    """A new write that accepts API keys cannot ship without a strict-client test: it
    must join KEY_WRITES, which the tests above send over WSGI and ASGI without cookies
    or CSRF token."""
    operations = [
        operation
        for bound_router in api._get_bound_routers()  # what Ninja's OpenAPI walks
        for path_view in bound_router.path_operations.values()
        for operation in path_view.operations
    ]
    schema = api.get_openapi_schema(path_prefix="/api/v1")
    documented = {op["operationId"] for ops in schema["paths"].values() for op in ops.values()}
    assert {operation.operation_id for operation in operations} == documented  # saw them all

    key_writes = {
        operation.operation_id
        for operation in operations
        if WRITE_METHODS.intersection(operation.methods)
        and api_key_auth in operation.auth_callbacks
    }
    assert key_writes == set(KEY_WRITES)
