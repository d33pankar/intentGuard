"""The batch endpoints (ADR-0025): JSON records and files in, progress and per-record
outcomes out."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from intentguard.accounts.models import User
from intentguard.catalog.models import Product
from intentguard.catalog.services import add_policy_version_for, create_campaign
from intentguard.communications import api as batch_api
from intentguard.communications.models import Batch, BatchRecord, Communication
from intentguard.communications.services import mark_record_failed
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import sync_registry
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import issue_api_key
from support.batches import INTERESTED, csv_bytes, drain, jsonl, record, zip_bytes

pytestmark = pytest.mark.django_db

JSON = "application/json"
HEADER = "Product ID: gold-card\n\n"


def _record(n: int, **overrides: object) -> dict[str, object]:
    """Record n as `CommunicationIn` JSON (the customer nested)."""
    flat = record(n)
    body: dict[str, object] = {
        "text": flat["text"],
        "product_code": "gold-card",
        "interaction_ref": flat["interaction_ref"],
        "customer": {"phone": flat["phone"]},
    }
    body.update(overrides)
    return body


def _data(response: Any, code: int) -> Any:
    assert response.status_code == code, response.content
    return response.json()["data"]


def _upload(client: Client, filename: str, content: bytes, **form: str) -> Any:
    return client.post(
        "/api/v1/batches/upload", {"file": SimpleUploadedFile(filename, content), **form}
    )


def test_json_records_then_finalize_then_progress(owner_client: Client, product: Product) -> None:
    created = _data(
        owner_client.post(
            "/api/v1/batches",
            {"name": "Monday", "records": [_record(1), _record(2)]},
            JSON,
        ),
        201,
    )
    assert created["status"] == "open" and created["source"] == "api"
    assert created["format"] == "json" and created["record_count"] == 2
    assert created["actor_display"] == "owner@example.com"
    batch_id = created["id"]
    more = _data(
        owner_client.post(f"/api/v1/batches/{batch_id}/records", {"records": [_record(3)]}, JSON),
        200,
    )
    assert more["record_count"] == 3
    finalized = _data(owner_client.post(f"/api/v1/batches/{batch_id}/finalize"), 200)
    assert finalized["status"] == "processing" and finalized["finalized_at"]
    progress = finalized["progress"]
    assert progress == {
        "records": {
            "pending": 3,
            "created": 0,
            "duplicate": 0,
            "rejected": 0,
            "identity_conflict": 0,
            "failed": 0,
            "cancelled": 0,
        },
        "scoring": {"pending": 0, "scored": 0, "failed": 0, "skipped": 0},
        "settled": 0,
        "total": 3,
    }

    drain(uuid.UUID(str(batch_id)))

    done = _data(owner_client.get(f"/api/v1/batches/{batch_id}"), 200)
    assert done["status"] == "completed" and done["completed_at"]
    assert done["progress"]["records"]["created"] == 3
    assert done["progress"]["scoring"]["scored"] == 3
    assert done["progress"]["settled"] == 3
    # The batch's communications, through the communications list.
    listed = _data(owner_client.get(f"/api/v1/communications?batch_id={batch_id}"), 200)
    items = listed["items"]
    assert len(items) == 3 and {c["batch_id"] for c in items} == {batch_id}
    assert {c["source"] for c in items} == {"batch"}


def test_create_and_finalize_in_one_call(owner_client: Client, product: Product) -> None:
    body = {"records": [_record(1)], "finalize": True, "defaults": {"model": "baseline"}}
    created = _data(owner_client.post("/api/v1/batches", body, JSON), 201)
    assert created["status"] == "processing" and created["defaults"] == {"model": "baseline"}


def test_records_list_in_file_order_with_outcomes(owner_client: Client, product: Product) -> None:
    data = jsonl([record(1)]) + b"not json\n" + jsonl([record(1), record(2, phone=None)])
    batch = _data(_upload(owner_client, "calls.jsonl", data), 202)
    drain(uuid.UUID(str(batch["id"])))
    url = f"/api/v1/batches/{batch['id']}/records"
    page = _data(owner_client.get(url, {"limit": 2}), 200)
    first, second = page["items"]
    assert (first["position"], first["line"], first["outcome"]) == (1, 1, "created")
    assert first["communication_id"] and first["errors"] == []
    assert (second["position"], second["outcome"]) == (2, "rejected")
    assert second["error"] == "Line 2 is not a JSON object" and second["communication_id"] is None
    rest = _data(owner_client.get(url, {"cursor": page["next_cursor"]}), 200)
    third, fourth = rest["items"]
    assert (
        third["outcome"] == "duplicate" and third["communication_id"] == first["communication_id"]
    )
    assert fourth["outcome"] == "rejected" and fourth["errors"] == [
        {"field": "phone", "message": "a valid phone number or email address is required"}
    ]
    rejected = _data(owner_client.get(url, {"outcome": "rejected"}), 200)
    assert [r["position"] for r in rejected["items"]] == [2, 4]


@pytest.mark.parametrize("kind", ["jsonl", "csv", "zip"])
def test_upload_each_format(owner_client: Client, product: Product, kind: str) -> None:
    files = {
        "jsonl": jsonl([record(1), record(2)]),
        "csv": csv_bytes([record(1), record(2)]),
        "zip": zip_bytes(
            {f"{n}.txt": f"Customer Phone: +91 98765 0000{n}\n{HEADER}{INTERESTED}" for n in (1, 2)}
        ),
    }
    batch = _data(_upload(owner_client, f"calls.{kind}", files[kind], name="Upload"), 202)
    assert batch["status"] == "processing" and batch["format"] == kind
    assert batch["source"] == "upload" and batch["source_name"] == f"calls.{kind}"
    assert batch["name"] == "Upload" and batch["record_count"] == 2
    drain(uuid.UUID(str(batch["id"])))
    assert Communication.objects.filter(batch_id=batch["id"]).count() == 2


def test_upload_defaults_come_from_the_form(owner_client: Client, product: Product) -> None:
    data = jsonl([record(1, product_code=None)])
    batch = _data(
        _upload(owner_client, "calls.jsonl", data, product_code="gold-card", model=""), 202
    )
    assert batch["defaults"] == {"product_code": "gold-card"}


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("calls.txt", b"text\nhello\n", "Upload a .jsonl, .csv or .zip file"),
        ("calls.csv", b"text,colour\na,b\n", "Unknown column(s): colour"),
        ("calls.zip", b"not a zip", "The file is not a valid zip archive"),
    ],
)
def test_an_unreadable_file_is_a_422_and_stores_nothing(
    owner_client: Client, product: Product, name: str, content: bytes, message: str
) -> None:
    response = _upload(owner_client, name, content)
    assert response.status_code == 422, response.content
    error = response.json()["error"]
    assert error["detail"] == message and error["fields"] == [{"field": "file", "message": message}]
    assert not Batch.objects.exists()


def test_a_file_over_the_limit_is_refused_before_it_is_read(
    owner_client: Client, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(batch_api, "MAX_FILE_BYTES", 10)
    response = _upload(owner_client, "calls.jsonl", jsonl([record(1)]))
    assert response.status_code == 422
    assert "exceeds" in response.json()["error"]["detail"]


def test_errors(owner_client: Client, product: Product) -> None:
    empty = _data(owner_client.post("/api/v1/batches", {}, JSON), 201)
    refused = owner_client.post(f"/api/v1/batches/{empty['id']}/finalize")
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "batch_empty"
    bad = owner_client.post("/api/v1/batches", {"records": [_record(1, channel="c" * 40)]}, JSON)
    assert bad.status_code == 422
    assert bad.json()["error"]["fields"] == [
        {"field": "records.0.channel", "message": "is longer than 16 characters"}
    ]
    no_records = owner_client.post(f"/api/v1/batches/{empty['id']}/records", {"records": []}, JSON)
    assert no_records.status_code == 422
    owner_client.post(f"/api/v1/batches/{empty['id']}/records", {"records": [_record(1)]}, JSON)
    owner_client.post(f"/api/v1/batches/{empty['id']}/finalize")
    closed = owner_client.post(
        f"/api/v1/batches/{empty['id']}/records", {"records": [_record(2)]}, JSON
    )
    assert closed.status_code == 409 and closed.json()["error"]["code"] == "batch_not_open"
    missing = owner_client.get(f"/api/v1/batches/{uuid.uuid4()}")
    assert missing.status_code == 404
    unknown_default = owner_client.post(
        "/api/v1/batches", {"defaults": {"product_code": "no-such"}}, JSON
    )
    assert unknown_default.status_code == 404


def test_a_json_body_of_several_mebibytes_is_accepted(
    owner_client: Client, product: Product
) -> None:
    """Django's 2.5 MiB body limit is raised to 10 MiB for batches of records."""
    long_text = INTERESTED + " " + "And the rest of the call. " * 1200  # ~31 KB each
    records = [_record(n, text=long_text + str(n)) for n in range(100)]
    response = owner_client.post("/api/v1/batches", {"records": records}, JSON)
    assert response.status_code == 201, response.content
    assert response.json()["data"]["record_count"] == 100


def test_list_newest_first_with_filters(owner_client: Client, product: Product) -> None:
    first = _data(owner_client.post("/api/v1/batches", {}, JSON), 201)
    second = _data(_upload(owner_client, "calls.jsonl", jsonl([record(1)])), 202)
    listed = _data(owner_client.get("/api/v1/batches"), 200)
    assert [b["id"] for b in listed["items"]] == [second["id"], first["id"]]
    uploads = _data(owner_client.get("/api/v1/batches", {"source": "upload"}), 200)
    assert [b["id"] for b in uploads["items"]] == [second["id"]]
    open_ones = _data(owner_client.get("/api/v1/batches", {"status": "open"}), 200)
    assert [b["id"] for b in open_ones["items"]] == [first["id"]]


def test_roles_and_keys(org: Organization, product: Product, analyst_client: Client) -> None:
    reviewer = User.objects.create_user(email="reviewer@example.com", password="x" * 12)
    Membership.objects.create(org=org, user=reviewer, role="reviewer")
    reviewer_client = Client()
    reviewer_client.force_login(reviewer)
    assert reviewer_client.post("/api/v1/batches", {}, JSON).status_code == 403
    assert reviewer_client.get("/api/v1/batches").status_code == 200  # every member reads
    assert _data(analyst_client.post("/api/v1/batches", {}, JSON), 201)["status"] == "open"

    read_only = issue_api_key(org=org, name="reader", scopes=["org.view"], created_by=None)
    key = Client(HTTP_AUTHORIZATION=f"Bearer {read_only.secret}")
    assert key.post("/api/v1/batches", {}, JSON).status_code == 403
    ingest_key = issue_api_key(org=org, name="crm", scopes=[], created_by=None)
    key = Client(HTTP_AUTHORIZATION=f"Bearer {ingest_key.secret}")
    created = _data(key.post("/api/v1/batches", {"records": [_record(1)]}, JSON), 201)
    assert created["actor_display"].startswith("crm (ig_")
    assert BatchRecord.objects.filter(batch_id=created["id"]).count() == 1


def test_json_records_take_the_batch_channel_unless_they_name_one(
    owner_client: Client, product: Product
) -> None:
    body = {
        "defaults": {"channel": "email"},
        "records": [_record(1), _record(2, channel="chat")],
        "finalize": True,
    }
    batch = _data(owner_client.post("/api/v1/batches", body, JSON), 201)
    drain(uuid.UUID(str(batch["id"])))
    channels = dict(
        BatchRecord.objects.filter(batch_id=batch["id"]).values_list(
            "position", "communication__channel"
        )
    )
    assert channels == {1: "email", 2: "chat"}


@pytest.mark.parametrize(
    ("url", "body"),
    [
        ("/api/v1/batches", {"records": [_record(1, text="Customer: yes\x00")]}),
        ("/api/v1/batches", {"records": [_record(1, metadata={"note": "a\x00b"})]}),
        (
            "/api/v1/communications",
            {
                "text": "Customer: yes\x00",
                "product_code": "gold-card",
                "customer": {"phone": "+91 98765 43210"},
            },
        ),
        (
            "/api/v1/communications",
            {
                "text": "Customer: yes",
                "product_code": "gold-card",
                "customer": {"full_name": "A\x00"},
            },
        ),
    ],
)
def test_a_nul_is_a_422_not_a_500(
    owner_client: Client, product: Product, url: str, body: dict[str, Any]
) -> None:
    """Postgres keeps no NUL in text, varchar or jsonb; the single path refused it with a
    500 before this slice."""
    response = owner_client.post(url, body, JSON)
    assert response.status_code == 422, response.content
    assert "NUL" in response.content.decode()
    assert not Batch.objects.exists() and not Communication.objects.exists()


def test_refusals_never_repeat_a_misplaced_value(owner_client: Client, product: Product) -> None:
    """A name typed into the model or channel field is not echoed back or stored."""
    body = {
        "records": [
            _record(1, model="Priya Sharma"),
            _record(2, channel="Priya Sharma"),
        ],
        "finalize": True,
    }
    response = owner_client.post("/api/v1/batches", body, JSON)
    if response.status_code == 422:  # the channel is over the format's 16 characters
        assert "Priya" not in response.content.decode()
        body["records"] = [_record(1, model="Priya Sharma"), _record(2, channel="Priya")]
        response = owner_client.post("/api/v1/batches", body, JSON)
    batch = _data(response, 201)
    drain(uuid.UUID(str(batch["id"])))
    rows = list(BatchRecord.objects.filter(batch_id=batch["id"]).values("error", "errors"))
    assert [r["error"] for r in rows] == ["Unknown or inactive model", "Unknown channel"]
    assert "Priya" not in str(rows)
    single = owner_client.post(
        "/api/v1/communications",
        {
            "text": INTERESTED,
            "product_code": "gold-card",
            "model": "Priya Sharma",
            "customer": {"phone": "+91 98765 43210"},
        },
        JSON,
    )
    assert single.status_code == 422 and "Priya" not in single.content.decode()


@pytest.mark.parametrize(
    "body",
    [
        {"name": "Monday\x00"},
        {"defaults": {"product_code": "gold\x00card"}},
        {"defaults": {"model": "base\x00line"}},
    ],
)
def test_a_nul_in_a_batch_field_is_a_422(
    owner_client: Client, product: Product, body: dict[str, Any]
) -> None:
    response = owner_client.post("/api/v1/batches", body, JSON)
    assert response.status_code == 422, response.content
    assert not Batch.objects.exists()


def test_a_nul_in_an_upload_field_is_a_422(owner_client: Client, product: Product) -> None:
    response = _upload(owner_client, "calls.jsonl", jsonl([record(1)]), name="Mon\x00day")
    assert response.status_code == 422, response.content
    assert not Batch.objects.exists()


def test_filters_take_known_values_only(owner_client: Client, product: Product) -> None:
    for url in ("/api/v1/batches?status=nope", "/api/v1/batches?source=%00"):
        assert owner_client.get(url).status_code == 422, url
    batch = _data(owner_client.post("/api/v1/batches", {}, JSON), 201)
    records = owner_client.get(f"/api/v1/batches/{batch['id']}/records?outcome=%00")
    assert records.status_code == 422


def test_any_nul_the_database_refuses_is_a_422_not_a_500(
    owner_client: Client, product: Product
) -> None:
    """The backstop for input no schema checks: a query filter of another endpoint."""
    response = owner_client.get("/api/v1/communications?status=sc%00ored")
    assert response.status_code == 422, response.content
    assert response.json()["error"]["detail"] == "The request contains a NUL character"


def test_retry_over_the_api(owner_client: Client, owner: Membership, product: Product) -> None:
    body = {"records": [_record(1)], "finalize": True}
    batch = _data(owner_client.post("/api/v1/batches", body, JSON), 201)
    [row] = BatchRecord.objects.filter(batch_id=batch["id"])
    mark_record_failed(row.pk, "OperationalError", attempt=4)
    retried = _data(owner_client.post(f"/api/v1/batches/{batch['id']}/retry"), 200)
    assert (retried["records"], retried["scoring"]) == (1, 0)
    after = retried["batch"]
    assert after["status"] == "processing" and after["progress"]["records"]["pending"] == 1
    # Nothing left to retry: both counts 0, the batch as it is.
    BatchRecord.objects.filter(pk=row.pk).update(payload=None)
    mark_record_failed(row.pk, "OperationalError", attempt=4)
    again = _data(owner_client.post(f"/api/v1/batches/{batch['id']}/retry"), 200)
    assert (again["records"], again["scoring"]) == (0, 0)
    open_batch = _data(owner_client.post("/api/v1/batches", {}, JSON), 201)
    refused = owner_client.post(f"/api/v1/batches/{open_batch['id']}/retry")
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "batch_not_retryable"


# ---- a default prompt style the settled model cannot take is refused up front ----------


def _a_campaign_scored_by(owner: Membership, product: Product, model_name: str) -> str:
    """A new campaign of the product whose current policy names `model_name`."""
    sync_registry()
    campaign = create_campaign(actor=owner, product=product, name=f"By {model_name}")
    model = ModelVersion.objects.get(name=model_name, org__isnull=True)
    add_policy_version_for(actor=owner, campaign=campaign, model_version_id=model.pk)
    return str(campaign.pk)


@pytest.mark.parametrize(
    ("defaults", "status"),
    [
        ({"prompt_style": "mystic"}, 422),  # no active model takes it
        ({"prompt_style": "direct"}, 201),  # the zero-shot model takes it
        ({"model": "baseline", "prompt_style": "direct"}, 422),  # the named model takes none
        ({"model": "zeroshot", "prompt_style": "direct"}, 201),
        ({"product_code": "gold-card", "prompt_style": "direct"}, 422),  # the default: none
        ({"campaign_id": "zeroshot", "prompt_style": "direct"}, 201),  # its policy's model
        ({"campaign_id": "zeroshot", "prompt_style": "mystic"}, 422),
    ],
)
def test_a_default_prompt_style_is_checked_against_the_model_the_defaults_settle(
    owner: Membership,
    owner_client: Client,
    product: Product,
    defaults: dict[str, str],
    status: int,
) -> None:
    """What the defaults settle: the model they name, else their campaign's current
    policy's (the default when it names none), else, with no campaign, a style some
    active model the organization may use takes. A style none of those takes would
    reject every record, so the batch is refused before it is written."""
    if defaults.get("campaign_id") == "zeroshot":
        defaults = {**defaults, "campaign_id": _a_campaign_scored_by(owner, product, "zeroshot")}
    body = {"records": [_record(1)], "defaults": defaults}

    response = owner_client.post("/api/v1/batches", body, JSON)

    assert response.status_code == status, response.content
    assert Batch.objects.exists() == (status == 201)
    if status == 422:
        assert response.json()["error"]["code"] in {"invalid_input", "validation_error"}
