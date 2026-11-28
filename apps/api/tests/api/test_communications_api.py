import threading
import time
import uuid
from typing import TYPE_CHECKING

import pytest
from django.core.cache import caches
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings

from intentguard.accounts.models import User
from intentguard.api.v1 import api
from intentguard.catalog.models import Campaign, CampaignStatus, Product
from intentguard.catalog.services import create_product, update_campaign
from intentguard.communications import services
from intentguard.communications.models import Communication
from intentguard.communications.services import ingestion
from intentguard.core.objects import get_object
from intentguard.customers.services import resolve_customer
from intentguard.decisions.services import process_communication
from intentguard.domain.email_text import MAX_EML_BYTES
from intentguard.modelregistry.services import sync_registry
from intentguard.orgs.models import Membership
from intentguard.orgs.services import create_organization, issue_api_key
from intentguard.reviews.services import record_review
from support.emails import GMAIL_OWN, GMAIL_REPLY, OUTLOOK_OWN, OUTLOOK_REPLY, SENDER, eml

if TYPE_CHECKING:
    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db
JSON = "application/json"
TEXT = (
    "Customer Name: Asha\nDate of Call: 2026-10-17\n---\n"
    "Agent: Hello Asha, this is about our gold card offer.\n"
    "Customer: Yes, send me the details please."
)


def _owner() -> Membership:
    return Membership.objects.get(user__email="owner@example.com")


def _body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "text": TEXT,
        "product_code": "gold-card",
        "customer": {"phone": "+91 98765 43210", "full_name": "Asha"},
        "date_of_call": "2026-10-17",
    }
    body.update(overrides)
    return body


def test_extract_preview(owner_client: Client, product: Product) -> None:
    upload = SimpleUploadedFile("call.txt", TEXT.encode(), content_type="text/plain")
    res = owner_client.post("/api/v1/communications/extract", {"file": upload})
    assert res.status_code == 200, res.json()
    data = res.json()["data"]
    assert data["fields"]["customer_name"] == {"value": "Asha", "found": True}
    assert data["fields"]["date_of_call"]["value"] == "2026-10-17"
    assert "customer_phone" in data["missing"]
    assert data["scope"] == "customer" and data["customer_turns"] == 1
    bad = owner_client.post(
        "/api/v1/communications/extract", {"file": SimpleUploadedFile("call.pdf", b"x")}
    )
    assert bad.status_code == 422
    assert Communication.objects.count() == 0


def test_create_queues_scoring_and_exposes_the_result(
    owner_client: Client, product: Product
) -> None:
    res = owner_client.post("/api/v1/communications", _body(), content_type=JSON)
    assert res.status_code == 202, res.json()
    detail = res.json()["data"]
    comm = detail["communication"]
    assert comm["status"] == "pending" and comm["source"] == "ui"
    assert detail["assessment"] is None and detail["decision"] is None
    assert comm["customer"]["mid"] == "MID-000001" and comm["text"].startswith("Customer Name")
    assert comm["campaign"]["product_id"] == str(product.pk)
    # A date of call alone: midnight UTC of that day, flagged so no time is invented.
    assert comm["event_time"] == "2026-10-17T00:00:00Z" and comm["event_date_only"] is True

    dup = owner_client.post("/api/v1/communications", _body(), content_type=JSON)
    assert dup.status_code == 200 and dup.json()["data"]["communication"]["id"] == comm["id"]

    process_communication(uuid.UUID(comm["id"]))  # the worker's job, run inline
    got = owner_client.get(f"/api/v1/communications/{comm['id']}").json()["data"]
    assert got["communication"]["status"] == "scored"
    assert got["communication"]["event_date_only"] is True
    assessment = got["assessment"]
    assert assessment["label"] == "INTERESTED" and assessment["model_version"]["name"] == "baseline"
    assert (
        assessment["evidence"]["schema_version"] == 2 and assessment["scored_scope"] == "customer"
    )
    decision = got["decision"]
    assert decision["engine_resolution"] == "Interested" and decision["version"] == 1
    assert decision["inputs"][0]["assessment_id"] == assessment["id"]
    # Provenance (ADR-0018): the engine wrote it, nobody authored it, it supersedes nothing.
    assert decision["source"] == "engine" and decision["author_display"] == "Engine"
    assert decision["supersedes_id"] is None and decision["policy_version"] == 1

    listing = owner_client.get("/api/v1/communications?status=scored").json()["data"]
    assert [i["id"] for i in listing["items"]] == [comm["id"]]
    assert "text" not in listing["items"][0] and listing["next_cursor"] is None
    assert listing["items"][0]["event_date_only"] is True
    assert owner_client.get("/api/v1/communications?customer=MID-000001").json()["data"]["items"]
    assert owner_client.get("/api/v1/communications?status=failed").json()["data"]["items"] == []
    rows = owner_client.get(f"/api/v1/communications/{comm['id']}/assessments").json()["data"]
    assert [r["id"] for r in rows] == [assessment["id"]]
    decisions = owner_client.get("/api/v1/decisions?customer=MID-000001").json()["data"]
    assert decisions["items"][0]["id"] == decision["id"]
    assert owner_client.get(f"/api/v1/decisions/{decision['id']}").status_code == 200
    assert owner_client.get(f"/api/v1/decisions/{uuid.uuid4()}").status_code == 404
    assert owner_client.get(f"/api/v1/communications/{uuid.uuid4()}").status_code == 404


def test_a_human_version_shows_its_author_and_what_it_superseded(
    owner_client: Client, owner: Membership, product: Product, user: User
) -> None:
    """What slice 2.3's review service will write, read back through every decision
    payload: the source, the author's email and the superseded version."""
    communication = services.ingest(
        actor=owner,
        request=services.IngestRequest(
            text="Customer: Yes, send me the details", product_code="gold-card", phone="9000000001"
        ),
    ).communication
    engine = process_communication(communication.pk).decision
    assert engine is not None
    human = record_review(
        actor=owner,
        kind="override",
        decision_id=engine.pk,
        verdict="not_interested",
        label=None,
        note="overridden after a call-back from the customer",
    ).resulting_decision
    assert human is not None

    got = owner_client.get(f"/api/v1/decisions/{human.pk}").json()["data"]
    assert (got["source"], got["author_display"], got["policy_version"]) == (
        "override",
        user.email,
        1,
    )
    assert got["supersedes_id"] == str(engine.pk)
    listed = owner_client.get("/api/v1/decisions?customer=MID-000001").json()["data"]["items"]
    assert [(d["version"], d["source"]) for d in listed] == [(2, "override"), (1, "engine")]
    (current,) = owner_client.get("/api/v1/dashboard/results").json()["data"]["items"]
    assert current["id"] == str(human.pk) and current["author_display"] == user.email
    assert current["source"] == "override" and current["supersedes_id"] == str(engine.pk)


@pytest.mark.django_db(transaction=True)
def test_wait_returns_the_scored_result_when_the_worker_is_quick(
    owner_client: Client, product: Product
) -> None:
    def worker() -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            pending = Communication.objects.filter(status="pending").first()
            if pending is not None:
                process_communication(pending.pk)
                return
            time.sleep(0.1)

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    res = owner_client.post("/api/v1/communications?wait=4", _body(), content_type=JSON)
    thread.join(timeout=6)
    assert res.status_code == 201, res.json()
    data = res.json()["data"]
    assert data["communication"]["status"] == "scored"
    assert data["decision"]["engine_resolution"] == "Interested"


@pytest.mark.parametrize("key", ["interaction_ref", "idempotency_key"])
def test_a_replay_into_a_paused_campaign_returns_200(
    owner_client: Client, owner: Membership, product: Product, key: str
) -> None:
    first = owner_client.post(
        "/api/v1/communications", _body(**{key: "call-77"}), content_type=JSON
    )
    assert first.status_code == 202, first.json()
    campaign = Campaign.objects.get(product=product, is_default=True)
    update_campaign(actor=owner, campaign=campaign, status=CampaignStatus.PAUSED)

    again = owner_client.post(
        "/api/v1/communications", _body(**{key: "call-77"}), content_type=JSON
    )
    assert again.status_code == 200, again.json()
    stored = first.json()["data"]["communication"]
    assert again.json()["data"]["communication"]["id"] == stored["id"]
    assert again.json()["data"]["communication"]["status"] == "pending"

    fresh = owner_client.post(
        "/api/v1/communications",
        _body(**{key: "call-78"}, text="Customer: Another call, send me the details."),
        content_type=JSON,
    )
    assert fresh.status_code == 422 and fresh.json()["error"]["code"] == "invalid_input"
    assert fresh.json()["error"]["detail"] == "Campaign 'Default' is paused"
    assert Communication.objects.count() == 1


@pytest.mark.parametrize("operation_id", ["communications_create", "communications_upload"])
def test_the_submit_operations_document_what_a_replay_returns(operation_id: str) -> None:
    """Integrators learn the replay rule from the OpenAPI description (and the generated
    client's doc comments); the replay tests here hold the behaviour it states."""
    schema = api.get_openapi_schema(path_prefix="/api/v1")
    [description] = [
        operation["description"]
        for operations in schema["paths"].values()
        for operation in operations.values()
        if operation.get("operationId") == operation_id
    ]
    for stated in ("`idempotency_key`", "`interaction_ref`", "same transcript", "paused"):
        assert stated in description, stated
    assert "returns the stored record" in description


def test_a_concurrent_duplicate_returns_200(
    owner_client: Client, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = owner_client.post("/api/v1/communications", _body(), content_type=JSON)
    assert first.status_code == 202, first.json()
    # The duplicate's lookups miss, as when the first commits right after them.
    monkeypatch.setattr(ingestion, "_existing", lambda *args, **kwargs: None)

    dup = owner_client.post("/api/v1/communications", _body(), content_type=JSON)
    assert dup.status_code == 200, dup.json()
    assert dup.json()["data"]["communication"]["id"] == first.json()["data"]["communication"]["id"]
    assert Communication.objects.count() == 1


def test_upload_multipart(owner_client: Client, product: Product) -> None:
    upload = SimpleUploadedFile("call.txt", TEXT.encode(), content_type="text/plain")
    res = owner_client.post(
        "/api/v1/communications/upload",
        {
            "file": upload,
            "product_code": "gold-card",
            "phone": "+91 98765 43210",
            "full_name": "Asha",
            "date_of_call": "2026-10-17",
            "campaign_id": "",  # blanks mean absent
            "email": "",
        },
    )
    assert res.status_code == 202, res.json()
    comm = res.json()["data"]["communication"]
    assert comm["has_raw"] and comm["text_chars"] == len(TEXT)
    assert comm["event_time"] == "2026-10-17T00:00:00Z" and comm["event_date_only"] is True
    assert Communication.objects.get(pk=comm["id"]).raw_filename == "call.txt"


def test_an_explicit_event_time_is_not_date_only(owner_client: Client, product: Product) -> None:
    res = owner_client.post(
        "/api/v1/communications",
        _body(event_time="2026-10-17T09:45:00+05:30"),  # wins over the date_of_call
        content_type=JSON,
    )
    assert res.status_code == 202, res.json()
    comm = res.json()["data"]["communication"]
    assert comm["event_time"] == "2026-10-17T04:15:00Z" and comm["event_date_only"] is False
    got = owner_client.get(f"/api/v1/communications/{comm['id']}").json()["data"]
    assert got["communication"]["event_date_only"] is False
    listing = owner_client.get("/api/v1/communications").json()["data"]["items"]
    assert [(i["id"], i["event_date_only"]) for i in listing] == [(comm["id"], False)]


def test_validation_and_conflict_errors(owner_client: Client, product: Product) -> None:
    header_only = _body(text="Customer Name: Asha\nDate of Call: 2026-10-17\n")
    res = owner_client.post("/api/v1/communications", header_only, content_type=JSON)
    assert res.status_code == 422 and res.json()["error"]["code"] == "invalid_input"
    res = owner_client.post(
        "/api/v1/communications", _body(customer={"full_name": "Nobody"}), content_type=JSON
    )
    assert res.status_code == 422
    assert res.json()["error"]["fields"][0]["field"] == "phone"
    res = owner_client.post("/api/v1/communications", _body(model="oracle"), content_type=JSON)
    assert res.status_code == 422
    res = owner_client.post(
        "/api/v1/communications", _body(product_code="missing"), content_type=JSON
    )
    assert res.status_code == 404
    owner = Membership.objects.get(user__email="owner@example.com")
    resolve_customer(actor=owner, phone="1111111111")
    resolve_customer(actor=owner, email="b@example.com")
    res = owner_client.post(
        "/api/v1/communications",
        _body(customer={"phone": "1111111111", "email": "b@example.com"}),
        content_type=JSON,
    )
    assert res.status_code == 409 and res.json()["error"]["code"] == "identity_conflict"
    assert Communication.objects.count() == 0


def test_permissions_and_api_keys(
    owner_client: Client, owner: Membership, client: Client, product: Product
) -> None:
    from intentguard.accounts.models import User
    from intentguard.orgs.models import Role

    reviewer = User.objects.create_user(email="rev@example.com", password="x" * 12)
    Membership.objects.create(org=owner.org, user=reviewer, role=Role.REVIEWER)
    reviewer_client = Client()
    reviewer_client.force_login(reviewer)
    assert reviewer_client.get("/api/v1/communications").status_code == 200
    res = reviewer_client.post("/api/v1/communications", _body(), content_type=JSON)
    assert res.status_code == 403
    assert res.json()["error"]["detail"] == "Requires communications.ingest"

    issued = issue_api_key(org=owner.org, name="integration", scopes=[], created_by=owner.user)
    # An integrator sends no cookies and no CSRF token; these clients check CSRF as the
    # server does (the default test client skips it).
    key_client = Client(enforce_csrf_checks=True, HTTP_AUTHORIZATION=f"Bearer {issued.secret}")
    res = key_client.post("/api/v1/communications", _body(), content_type=JSON)
    assert res.status_code == 202, res.json()
    assert res.json()["data"]["communication"]["source"] == "api"
    assert key_client.get("/api/v1/communications").status_code == 200
    # Model versions are session only (ADR-0030): an integrator names a model by name.
    assert key_client.get("/api/v1/models").status_code == 401
    narrow = issue_api_key(
        org=owner.org, name="read-only", scopes=["org.view"], created_by=owner.user
    )
    narrow_client = Client(enforce_csrf_checks=True, HTTP_AUTHORIZATION=f"Bearer {narrow.secret}")
    res = narrow_client.post(
        "/api/v1/communications", _body(text="Customer: another call"), content_type=JSON
    )
    assert res.status_code == 403
    assert res.json()["error"]["detail"] == "Requires communications.ingest"  # not CSRF


def test_models_list(owner_client: Client) -> None:
    sync_registry()  # the data migration seeds this; transactional tests may have flushed it
    rows = owner_client.get("/api/v1/models").json()["data"]
    assert [r["name"] for r in rows] == ["baseline", "zeroshot"]
    assert rows[0]["is_default"] and rows[0]["prompt_styles"] == []
    assert rows[1]["prompt_styles"] == ["direct", "literal", "role"]


# ---- email and feedback channels (ADR-0034) -------------------------------------------------


def _eml_upload(data: bytes, name: str = "reply.eml") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, data, content_type="message/rfc822")


FORM_BODY: dict[str, object] = {
    "product_code": "gold-card",
    "customer": {"phone": "+91 98765 40100"},
    "form": {
        "rating": 2,
        "max_rating": 5,
        "answers": [
            {"question": "How was our offer?", "answer": "Not for me. Please stop calling me."},
            {"question": "Anything else?", "answer": ""},
        ],
        "comment": "",
    },
}


def test_an_eml_upload_is_an_email_from_its_sender(
    owner_client: Client, product: Product, rendered_logs: RenderedLogs
) -> None:
    data = eml(GMAIL_REPLY, attachments=[("offer.pdf", b"%PDF-1.7")])
    res = owner_client.post(
        "/api/v1/communications/upload", {"file": _eml_upload(data), "product_code": "gold-card"}
    )
    assert res.status_code == 202, res.json()
    comm = res.json()["data"]["communication"]
    assert (comm["channel"], comm["text"], comm["email_attachments"]) == ("email", GMAIL_OWN, 1)
    assert comm["email_quoted_lines"] == 3
    assert comm["form_rating"] is None and comm["event_time"] == "2026-11-17T04:45:00Z"
    stored = Communication.objects.get(pk=comm["id"])
    assert get_object(stored.raw_object_key) == GMAIL_OWN.encode()
    assert resolve_customer(actor=_owner(), email=SENDER).customer.mid == comm["customer"]["mid"]

    again = owner_client.post(
        "/api/v1/communications/upload",
        {"file": _eml_upload(eml(GMAIL_REPLY, cte="base64")), "product_code": "gold-card"},
    )
    assert again.status_code == 200 and again.json()["data"]["communication"]["id"] == comm["id"]
    lines = rendered_logs.lines
    assert lines and not any(SENDER in line or "send me the details" in line for line in lines)


def test_an_eml_upload_is_refused_on_another_channel_or_unreadable(
    owner_client: Client, product: Product
) -> None:
    url = "/api/v1/communications/upload"
    wrong = owner_client.post(
        url, {"file": _eml_upload(eml(GMAIL_REPLY)), "product_code": "gold-card", "channel": "call"}
    )
    assert wrong.status_code == 422 and wrong.json()["error"]["fields"][0]["field"] == "channel"
    quoted = owner_client.post(
        url, {"file": _eml_upload(eml("> only the quote")), "product_code": "gold-card"}
    )
    assert quoted.status_code == 422
    assert quoted.json()["error"]["detail"] == (
        "The email holds no words of the sender's own (only quoted text)"
    )
    huge = owner_client.post(
        url, {"file": _eml_upload(b"x" * (MAX_EML_BYTES + 1)), "product_code": "gold-card"}
    )
    assert huge.status_code == 422 and "1 MiB" in huge.json()["error"]["detail"]
    other = owner_client.post(url, {"file": SimpleUploadedFile("a.pdf", b"%PDF")})
    assert other.status_code == 422
    assert other.json()["error"]["detail"] == "Upload a .txt transcript or a .eml email"
    assert Communication.objects.count() == 0


@pytest.mark.parametrize("path", ["upload", "extract"])
def test_the_file_endpoints_check_the_permission_before_reading_the_file(
    org: object, product: Product, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A member who may not ingest never makes the server parse a file (ADR-0034)."""
    from intentguard.orgs.models import Role

    reviewer = User.objects.create_user(email="rev2@example.com", password="x" * 12)
    Membership.objects.create(org=product.org, user=reviewer, role=Role.REVIEWER)
    client = Client()
    client.force_login(reviewer)

    def never(**_: object) -> None:
        raise AssertionError("the file was read")

    monkeypatch.setattr(services, "read_email", never)
    monkeypatch.setattr(services, "read_transcript", never)
    for name in ("a.eml", "a.txt"):
        res = client.post(
            f"/api/v1/communications/{path}",
            {"file": SimpleUploadedFile(name, eml(GMAIL_REPLY)), "product_code": "gold-card"},
        )
        assert res.status_code == 403, (path, name)
        assert res.json()["error"]["detail"] == "Requires communications.ingest"


@override_settings(THROTTLE_RATES={"read": "2/min", "write": "2/min", "export": "2/min"})
def test_the_file_endpoints_are_throttled(owner_client: Client, product: Product) -> None:
    """They parse outsiders' emails: throttled as writes, before the file is read."""
    for path in ("extract", "upload"):
        caches["throttle"].clear()
        url = f"/api/v1/communications/{path}"
        for _ in range(2):
            owner_client.post(url, {"file": _eml_upload(eml("> q")), "product_code": "gold-card"})
        refused = owner_client.post(url, {"file": _eml_upload(eml(GMAIL_REPLY))})
        assert refused.status_code == 429, path
        assert refused.json()["error"]["code"] == "rate_limited"
    caches["throttle"].clear()


def test_extract_previews_an_email(
    owner_client: Client, product: Product, rendered_logs: RenderedLogs
) -> None:
    res = owner_client.post(
        "/api/v1/communications/extract", {"file": _eml_upload(eml(GMAIL_REPLY))}
    )
    assert res.status_code == 200, res.json()
    data = res.json()["data"]
    assert data["email"] == {
        "sender": SENDER,
        "sent_at": "2026-11-17T10:15:00+05:30",
        "reply_chars": len(GMAIL_OWN),
        "subject_scored": False,
        "attachments": 0,
        "quoted_lines": 3,
        "has_message_id": True,
    }
    assert data["fields"]["customer_email"] == {"value": SENDER, "found": True}
    assert data["fields"]["date_of_call"] == {"value": "2026-11-17", "found": True}
    assert data["fields"]["product_id"] == {"value": "gold-card", "found": True}  # the subject's
    assert "customer_email" not in data["missing"] and data["body_chars"] == len(GMAIL_OWN)
    txt = SimpleUploadedFile("call.txt", TEXT.encode(), content_type="text/plain")
    assert (
        owner_client.post("/api/v1/communications/extract", {"file": txt}).json()["data"]["email"]
        is None
    )
    assert Communication.objects.count() == 0
    lines = rendered_logs.lines  # the preview logs the request, never the message
    assert lines and not any(SENDER in line or "send me the details" in line for line in lines)


def test_a_form_is_submitted_in_place_of_text(owner_client: Client, product: Product) -> None:
    res = owner_client.post("/api/v1/communications", FORM_BODY, content_type=JSON)
    assert res.status_code == 202, res.json()
    comm = res.json()["data"]["communication"]
    assert comm["channel"] == "form"
    assert (comm["form_rating"], comm["form_max_rating"]) == (2, 5)
    assert comm["text"] == (
        "Agent: How was our offer?\nCustomer: Not for me. Please stop calling me."
    )
    process_communication(uuid.UUID(comm["id"]))
    got = owner_client.get(f"/api/v1/communications/{comm['id']}").json()["data"]
    assert got["assessment"]["scored_scope"] == "customer"
    assert got["assessment"]["opt_out_detected"] is True  # the customer's words decide
    listed = owner_client.get("/api/v1/communications?channel=form").json()["data"]["items"]
    assert [(i["id"], i["form_rating"]) for i in listed] == [(comm["id"], 2)]


@pytest.mark.parametrize(
    ("change", "fields"),
    [
        ({"text": "Customer: words"}, ["text", "form"]),
        ({"form": None}, ["text", "form"]),
        ({"channel": "call"}, ["channel"]),
        ({"metadata": {"note": "x"}}, ["metadata"]),
        ({"form": {"rating": 5, "max_rating": 5}}, ["form"]),
        ({"form": {"rating": 7, "max_rating": 5, "comment": "ok"}}, ["form.rating"]),
    ],
)
def test_a_form_is_refused_unless_it_comes_alone_with_words(
    owner_client: Client, product: Product, change: dict[str, object], fields: list[str]
) -> None:
    res = owner_client.post("/api/v1/communications", {**FORM_BODY, **change}, content_type=JSON)
    assert res.status_code == 422, res.json()
    assert [f["field"] for f in res.json()["error"]["fields"]] == fields
    assert Communication.objects.count() == 0


def test_pasted_email_text_keeps_the_reply(owner_client: Client, product: Product) -> None:
    body = _body(text=OUTLOOK_REPLY, channel="email", customer={"email": SENDER})
    res = owner_client.post("/api/v1/communications", body, content_type=JSON)
    assert res.status_code == 202, res.json()
    assert res.json()["data"]["communication"]["text"] == OUTLOOK_OWN


def test_the_list_filters_by_channel_within_the_organization(
    owner_client: Client, owner: Membership, product: Product
) -> None:
    owner_client.post("/api/v1/communications", _body(), content_type=JSON)
    owner_client.post("/api/v1/communications", FORM_BODY, content_type=JSON)
    outsider = User.objects.create_user(email="elsewhere@example.com", password="x" * 12)
    other_org = create_organization(name="Elsewhere", slug="elsewhere", owner=outsider)
    other_owner = Membership.objects.get(org=other_org, user=outsider)
    create_product(actor=other_owner, code="gold-card", name="Gold Card")
    services.ingest(
        actor=other_owner,
        request=services.IngestRequest(
            form=services.form_submission(rating=1, max_rating=5, answers=[], comment="No."),
            channel="form",
            product_code="gold-card",
            phone="+91 98765 40101",
        ),
    )

    def channels(query: str) -> list[str]:
        res = owner_client.get(f"/api/v1/communications{query}")
        assert res.status_code == 200, res.json()
        return [item["channel"] for item in res.json()["data"]["items"]]

    assert channels("?channel=form") == ["form"]  # the owner's form alone
    assert channels("?channel=call") == ["call"]
    assert channels("?channel=email") == []
    assert sorted(channels("")) == ["call", "form"]
    assert owner_client.get("/api/v1/communications?channel=fax").status_code == 422


def test_the_submit_operations_say_only_customer_words_are_communications() -> None:
    schema = api.get_openapi_schema(path_prefix="/api/v1")
    described = {
        operation["operationId"]: operation.get("description", "")
        for operations in schema["paths"].values()
        for operation in operations.values()
    }
    for operation_id in ("communications_create", "communications_upload"):
        assert "Only what the customer wrote is a communication" in described[operation_id]
        assert "contact attempt" in described[operation_id]
    assert "`.eml`" in described["communications_upload"]
    assert "`form`" in described["communications_create"]
