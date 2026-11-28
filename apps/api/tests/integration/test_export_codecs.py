"""The decision and status exports parse back losslessly from CSV and JSONL (ADR-0023):
unicode names, commas and quotes, nulls, a name starting with `=`, and the awkward cells
the codec itself must survive (newlines, booleans, floats). Exports never carry an
identifier, transcript text or a review note."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Any

import pytest
from django.utils import timezone

from intentguard.catalog.models import Product
from intentguard.catalog.services import create_campaign
from intentguard.communications.services import IngestRequest, ingest
from intentguard.core.tabular import read_table, write_csv, write_jsonl
from intentguard.customers.models import Customer
from intentguard.customers.services import resolve_customer
from intentguard.decisions.models import Decision
from intentguard.decisions.services import process_communication
from intentguard.domain.cells import unguard
from intentguard.exports import selectors
from intentguard.exports.selectors import DECISION_COLUMNS, Export, ExportTooLargeError
from intentguard.orgs.models import Membership
from intentguard.reviews.services import record_review
from support import windows
from support.contacts import BASE_TIME, at, row, submit

pytestmark = pytest.mark.django_db

PHONES = {
    "asha": "+91 98765 42000",
    "bare": "+91 98765 42001",
    "survivor": "+91 98765 42002",
    "merged": "+91 98765 42003",
    "formula": "+91 98765 42004",
}
NAMES = {
    "asha": 'Āsha "Ash" Rao, née Ménon',
    "formula": '=HYPERLINK("https://example.invalid")',
}
CUSTOMER_EMAIL = "asha@example.com"
TRANSCRIPT = "Customer: Yes, send me the details."
NOTE = "private reviewer note"


def _score(owner: Membership, text: str, phone: str) -> Decision:
    comm = ingest(
        actor=owner, request=IngestRequest(text=text, product_code="gold-card", phone=phone)
    ).communication
    outcome = process_communication(comm.pk)
    assert outcome.decision is not None
    return outcome.decision


@pytest.fixture
def world(owner: Membership, product: Product) -> dict[str, Any]:
    """An engine decision, a reviewed one (two versions), a decision on a customer later
    merged, attempts for two customers, one named with a formula."""
    winback = create_campaign(actor=owner, product=product, name='Winback, "autumn"')
    resolve_customer(
        actor=owner, phone=PHONES["asha"], email=CUSTOMER_EMAIL, full_name=NAMES["asha"]
    )
    resolve_customer(actor=owner, phone=PHONES["formula"], full_name=NAMES["formula"])
    survivor = resolve_customer(actor=owner, phone=PHONES["survivor"], full_name="Sur").customer
    merged = resolve_customer(actor=owner, phone=PHONES["merged"]).customer
    engine = _score(owner, TRANSCRIPT, PHONES["asha"])
    reviewed = _score(owner, "Agent: Can you hear me? Customer: Yes.", PHONES["bare"])
    record_review(
        actor=owner,
        kind="decide",
        decision_id=reviewed.pk,
        verdict="interested",
        label="INTERESTED",
        note=NOTE,
    )
    on_merged = _score(owner, "Customer: No thanks, stop calling me.", PHONES["merged"])
    Customer.objects.filter(pk=merged.pk).update(merged_into=survivor, merged_at=timezone.now())
    submit(
        owner,
        [
            row("cx-1", phone=PHONES["formula"], outcome="connected", occurred_at=at(1)),
            row("cx-2", phone=PHONES["asha"], occurred_at=at(2), campaign_id=str(winback.pk)),
        ],
    )
    return {
        "engine": engine,
        "reviewed": reviewed,
        "on_merged": on_merged,
        "survivor": survivor,
        "merged": merged,
        "winback": winback,
    }


def at_dt(hours: float) -> datetime:
    instant: datetime = BASE_TIME + timedelta(hours=hours)
    return instant


def _parsed(export: Export, fmt: str) -> list[dict[str, Any]]:
    """The export written in `fmt` and read back: JSONL as JSON values, CSV as the text
    each cell holds, unguarded."""
    if fmt == "jsonl":
        text = write_jsonl(export.columns, export.rows).decode("utf-8")
        return [json.loads(line) for line in text.split("\n") if line]
    read = read_table(
        filename="export.csv", data=write_csv(export.columns, export.rows), columns=export.columns
    )
    return [{k: unguard(v) for k, v in r.values.items()} for r in read]


def _as_text(values: dict[str, Any]) -> dict[str, str]:
    """What a CSV cell holds for each value."""
    text = {}
    for key, value in values.items():
        if value is None:
            text[key] = ""
        elif isinstance(value, bool):
            text[key] = "true" if value else "false"
        else:
            text[key] = str(value)
    return text


def _assert_parses_back(export: Export, fmt: str) -> None:
    parsed = _parsed(export, fmt)
    assert [list(r) for r in parsed] == [list(export.columns)] * len(export.rows)
    expected = export.rows if fmt == "jsonl" else [_as_text(r) for r in export.rows]
    assert parsed == expected


@pytest.mark.parametrize("fmt", ["csv", "jsonl"])
def test_the_decisions_export_parses_back(
    owner: Membership, world: dict[str, Any], fmt: str
) -> None:
    export = selectors.decisions(owner.org)

    _assert_parses_back(export, fmt)

    by_id = {r["decision_id"]: r for r in export.rows}
    assert len(by_id) == 4  # engine, reviewed v1 and v2, the merged customer's
    engine = by_id[str(world["engine"].pk)]
    assert (engine["version"], engine["source"], engine["status"]) == (1, "engine", "DECIDED")
    assert engine["resolution"] == world["engine"].engine_resolution == "Interested"
    assert engine["communication_id"] and str(engine["decided_at"]).endswith("Z")
    assert isinstance(engine["aggregate_score"], float) and engine["to_stop"] is False
    assert engine["mid"] == engine["decided_mid"] and engine["campaign_name"] == "Default"
    versions = [r for r in export.rows if r["decided_mid"] == world["reviewed"].customer.mid]
    assert [v["version"] for v in versions] == [1, 2]  # oldest first
    human = versions[1]
    assert human["source"] == "review" and human["author"] == owner.user.email
    assert human["communication_id"] == versions[0]["communication_id"]
    on_merged = by_id[str(world["on_merged"].pk)]
    assert (on_merged["mid"], on_merged["decided_mid"]) == (
        world["survivor"].mid,
        world["merged"].mid,
    )
    assert on_merged["resolution"] == world["on_merged"].engine_resolution
    assert on_merged["to_stop"] is True


def test_current_only_keeps_the_newest_version_of_each_pair(
    owner: Membership, world: dict[str, Any]
) -> None:
    export = selectors.decisions(owner.org, current_only=True)

    assert len(export.rows) == 3
    by_decided = {r["decided_mid"]: r for r in export.rows}
    assert by_decided[world["reviewed"].customer.mid]["version"] == 2
    assert by_decided[world["merged"].mid]["mid"] == world["survivor"].mid
    _assert_parses_back(export, "csv")
    _assert_parses_back(export, "jsonl")


@pytest.mark.parametrize("fmt", ["csv", "jsonl"])
def test_the_status_export_parses_back(owner: Membership, world: dict[str, Any], fmt: str) -> None:
    export = selectors.customer_status(owner.org)

    _assert_parses_back(export, fmt)

    names = {r["full_name"] for r in export.rows}
    assert {NAMES["asha"], NAMES["formula"], "Sur"} <= names
    formula = next(r for r in export.rows if r["full_name"] == NAMES["formula"])
    assert (formula["status"], formula["attempts_successful"]) == ("contacted", 1)
    assert formula["first_contacted_at"] == "2026-10-30T10:00:00Z"
    merged_pair = next(r for r in export.rows if r["mid"] == world["survivor"].mid)
    assert (merged_pair["status"], merged_pair["decision_version"]) == ("not_interested", 1)
    assert not any(r["mid"] == world["merged"].mid for r in export.rows)
    raw = write_csv(export.columns, export.rows).decode("utf-8")
    assert "\"'=HYPERLINK" in raw  # guarded, quoted by the CSV writer for its own quotes


def test_the_contact_attempts_export_is_the_import_format(
    owner: Membership, world: dict[str, Any]
) -> None:
    export = selectors.contact_attempts(owner.org)

    assert [r["event_id"] for r in export.rows] == ["cx-1", "cx-2"]
    first = export.rows[0]
    assert (first["phone"], first["email"], first["full_name"]) == ("", "", "")
    assert first["occurred_at"] == "2026-10-30T10:00:00Z" and first["duration_seconds"] is None
    assert export.rows[1]["campaign_id"] == str(world["winback"].pk)
    _assert_parses_back(export, "csv")
    _assert_parses_back(export, "jsonl")


def test_exports_carry_no_identifier_transcript_or_note(
    owner: Membership, world: dict[str, Any]
) -> None:
    exports = (
        selectors.decisions(owner.org),
        selectors.customer_status(owner.org),
        selectors.contact_attempts(owner.org),
    )
    rendered = "".join(
        write_csv(e.columns, e.rows).decode("utf-8")
        + write_jsonl(e.columns, e.rows).decode("utf-8")
        for e in exports
    )
    for phone in PHONES.values():
        assert phone not in rendered and phone.replace(" ", "") not in rendered
    assert CUSTOMER_EMAIL not in rendered  # `author` is the reviewer's email, by design
    assert TRANSCRIPT not in rendered and "send me" not in rendered
    assert NOTE not in rendered


def _events(export: Export) -> list[object]:
    return [r["event_id"] for r in export.rows]


def _ids(export: Export) -> list[object]:
    return [r["decision_id"] for r in export.rows]


def test_filters_narrow_the_rows(
    owner: Membership, product: Product, world: dict[str, Any]
) -> None:
    """`from` is inclusive and `to` exclusive, on `occurred_at` for attempts and
    `decided_at` for decisions; the status filters are the list's."""
    winback, engine = world["winback"], world["engine"]
    attempts, decisions, status = (
        selectors.contact_attempts,
        selectors.decisions,
        selectors.customer_status,
    )
    assert _events(attempts(owner.org, campaign_id=winback.pk)) == ["cx-2"]
    assert _events(attempts(owner.org, since=at_dt(1))) == ["cx-1", "cx-2"]  # cx-1 is at 10:00
    assert _events(attempts(owner.org, since=at_dt(1.5))) == ["cx-2"]
    assert _events(attempts(owner.org, until=at_dt(1))) == []
    assert _events(attempts(owner.org, until=at_dt(2))) == ["cx-1"]
    assert decisions(owner.org, campaign_id=winback.pk).rows == []
    assert str(engine.pk) in _ids(decisions(owner.org, since=engine.created_at))
    assert str(engine.pk) not in _ids(decisions(owner.org, until=engine.created_at))
    assert len(decisions(owner.org, since=timezone.now()).rows) == 0
    assert len(decisions(owner.org, until=timezone.now()).rows) == 4
    assert [r["campaign_name"] for r in status(owner.org, campaign_id=winback.pk).rows] == [
        winback.name
    ]
    assert {r["status"] for r in status(owner.org, status="contacted").rows} == {"contacted"}
    assert len(status(owner.org, product_id=product.pk).rows) == len(status(owner.org).rows) > 0
    assert status(owner.org, product_id=uuid.uuid4()).rows == []


def test_more_rows_than_the_cap_is_refused(
    owner: Membership, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(selectors, "MAX_ROWS", 1)
    with pytest.raises(ExportTooLargeError) as refused:
        selectors.contact_attempts(owner.org)
    assert refused.value.code == "export_too_large" and refused.value.status == 422
    assert "more than 1 rows" in str(refused.value)
    assert len(selectors.contact_attempts(owner.org, campaign_id=world["winback"].pk).rows) == 1


@pytest.mark.parametrize("fmt", ["csv", "jsonl"])
def test_the_codec_round_trips_awkward_cells_in_the_export_columns(fmt: str) -> None:
    """Newlines, commas, quotes, a leading formula character, nulls, booleans and floats."""
    rows: list[dict[str, object]] = [
        dict.fromkeys(DECISION_COLUMNS)
        | {
            "decision_id": "d-1",
            "reason": 'line one\nline "two", three',
            "author": "=cmd|' /C calc'!A0",
            "to_stop": True,
            "aggregate_score": 0.123456789,
            "version": 1,
        },
        dict.fromkeys(DECISION_COLUMNS) | {"decision_id": "d-2", "to_stop": False, "version": 2},
    ]
    export = Export("decisions", DECISION_COLUMNS, rows)

    _assert_parses_back(export, fmt)


def test_the_status_export_drops_names_while_masking_is_on(
    owner: Membership, world: dict[str, Any]
) -> None:
    """The column stays (the format is fixed); its cells are empty (ADR-0024)."""
    owner.org.mask_pii = True
    owner.org.save(update_fields=["mask_pii"])

    export = selectors.customer_status(owner.org)

    assert "full_name" in export.columns and export.rows
    assert {r["full_name"] for r in export.rows} == {""}
    assert {r["mid"] for r in export.rows} >= {world["survivor"].mid}


def test_a_windowed_version_exports_its_bounds_last_and_its_newest_input(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-0035: `window_start` and `window_end` are the last columns (null in window
    `default`), and a fused version names the communication whose scoring wrote it."""
    windows.script_scores(monkeypatch)
    campaign = windows.windowed_campaign(owner, product)
    windows.decide(owner, campaign, score=0.8, at=windows.day(11, 5))
    email = windows.decide(owner, campaign, channel="email", score=0.6, at=windows.day(11, 3))

    export = selectors.decisions(owner.org, campaign_id=campaign.pk)
    current = selectors.decisions(owner.org, campaign_id=campaign.pk, current_only=True)

    assert DECISION_COLUMNS[-2:] == ("window_start", "window_end")
    assert [(r["version"], r["window_id"]) for r in export.rows] == [(1, "2026-11"), (2, "2026-11")]
    fused = export.rows[1]
    assert (fused["window_start"], fused["window_end"]) == (
        "2026-11-01T00:00:00Z",
        "2026-12-01T00:00:00Z",
    )
    assert fused["communication_id"] == str(email.pk)
    [row_] = current.rows
    assert row_["decision_id"] == fused["decision_id"] and row_["window_end"] == fused["window_end"]
    _assert_parses_back(export, "csv")
    default = selectors.decisions(owner.org, campaign_id=None)
    assert all(
        r["window_start"] is None and r["window_end"] is None
        for r in default.rows
        if r["window_id"] == "default"
    )
