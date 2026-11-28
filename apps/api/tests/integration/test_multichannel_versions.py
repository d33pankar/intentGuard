"""`multichannel` dataset versions cut from case annotation (slice 4.9, ADR-0029's
addendum): one item per text, carrying its case's key and label and its order; splits
by case, with one customer's cases together; each text's own label where a
communication-scoped example exists, blank (and counted) where none does; pins, leakage
and earlier versions over cases; the cases a cut leaves out; the dry run; a fused
decision's verdict of a period; and the export, in the spec's layout, which reads back
with the version's own checksums."""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

import pytest
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import create_campaign
from intentguard.communications.models import Communication
from intentguard.communications.services import purge_expired
from intentguard.core.errors import InvalidInputError
from intentguard.datasets.models import (
    AnnotationTask,
    Dataset,
    DatasetItem,
    DatasetVersion,
    LabeledExample,
)
from intentguard.datasets.services import (
    DatasetEmptyError,
    DatasetLeakageError,
    DatasetTooLargeError,
    TaskSelection,
    VersionRequest,
    case_versions,
    close_task,
    create_dataset,
    create_task,
    cut_version,
    export_files,
    preview_version,
    record_annotation,
)
from intentguard.decisions.services import process_communication
from intentguard.domain.cases import CASE_SPLIT_RULE
from intentguard.domain.splits import SplitPlan, plan_splits
from intentguard.orgs.models import Membership, Organization
from intentguard.reviews.services import record_review
from intentguard.scoring.baseline import CLEAR_CORPUS
from intentguard.scoring.dataset_files import (
    CASE_FIELDS,
    FileItem,
    canonical_manifest,
    content_sha256,
    content_sha256_of,
    manifest_sha256,
    read_folder,
)
from support.annotation import items_of, reviewer
from support.cases import Month, add, at, case_task, label, month, monthly, write
from support.research import make_checkout

pytestmark = pytest.mark.django_db

INT, U, D = "INTERESTED", "UNCERTAIN", "DISENGAGED"
CASE_LABELS = [INT, D, U, INT, D, U]
CALL_LABELS = [INT, D, U, INT, D, U]


@dataclass(frozen=True)
class Cases:
    owner: Membership
    second: Membership
    campaign: Campaign
    months: list[Month]
    task_id: uuid.UUID
    calls_task_id: uuid.UUID
    dataset: Dataset


def _labelled_case_task(
    owner: Membership, second: Membership, months: list[Month], labels: list[str], name: str
) -> AnnotationTask:
    task = case_task(owner, name)
    for of, value in zip(months, labels, strict=True):
        label(task, add(owner, task, of), [owner, second], [value, value])
    close_task(actor=owner, task_id=task.pk)
    return task


@pytest.fixture
def cases(owner: Membership, product: Product) -> Cases:
    """A synthetic organization's six customers' Octobers (a call, an email and a form
    each), a closed case task labelling the six cases alike, a closed task labelling the
    six calls on their own, and an empty multichannel dataset."""
    Organization.objects.filter(pk=owner.org_id).update(data_origin="synthetic")
    campaign = monthly(owner, product)
    months = [month(owner, campaign, n) for n in range(6)]
    second = reviewer(owner.org)
    task = _labelled_case_task(owner, second, months, CASE_LABELS, "October cases")
    calls_task = create_task(
        actor=owner,
        name="October calls",
        instructions="",
        label_rule="wts-label-rule-1",
        selection=TaskSelection(sample_size=6, campaign_id=campaign.pk, channel="call"),
    )
    by_call = {m.communications[0].pk: value for m, value in zip(months, CALL_LABELS, strict=True)}
    for reader in (owner, second):
        for item in items_of(calls_task):
            record_annotation(
                actor=reader,
                task_id=calls_task.pk,
                item_id=item.pk,
                label=by_call[item.communication_id],  # type: ignore[index]
            )
    close_task(actor=owner, task_id=calls_task.pk)
    dataset = create_dataset(actor=owner, name="acme-cases", task="multichannel")
    return Cases(owner, second, campaign, months, task.pk, calls_task.pk, dataset)


def _cut(world: Cases, *task_ids: object, seed: int = 3, **kw: object) -> DatasetVersion:
    return cut_version(
        actor=world.owner,
        dataset_id=world.dataset.pk,
        request=VersionRequest(task_ids=tuple(task_ids or (world.task_id,)), seed=seed, **kw),  # type: ignore[arg-type]
    )


def _by_case(version: DatasetVersion) -> dict[str, list[DatasetItem]]:
    found: dict[str, list[DatasetItem]] = defaultdict(list)
    for item in DatasetItem.objects.filter(version=version).order_by("case_key", "order"):
        found[item.case_key].append(item)
    return found


def test_a_multichannel_version_holds_each_cases_texts_split_by_case(cases: Cases) -> None:
    version = _cut(cases)

    assert (version.item_count, version.dataset.task, version.provisional) == (
        18,
        "multichannel",
        False,
    )
    grouped = _by_case(version)
    examples = {e.case_key: e for e in LabeledExample.objects.filter(scope="case")}
    assert set(grouped) == set(examples) and len(grouped) == 6
    for of, case_label, call_label in zip(cases.months, CASE_LABELS, CALL_LABELS, strict=True):
        key = f"{of.customer_id}/{cases.campaign.pk}/2026-10"
        texts = grouped[key]
        assert [t.key for t in texts] == [str(c.pk) for c in of.communications]
        assert [t.order for t in texts] == [1, 2, 3]
        assert [t.channel for t in texts] == ["call", "email", "form"]
        assert {t.case_label for t in texts} == {case_label}
        assert [t.label for t in texts] == [call_label, "", ""]  # only the calls were labelled
        assert len({t.split for t in texts}) == 1  # a case never straddles
        assert {t.example_id for t in texts} == {examples[key].pk}
        assert {t.group_key for t in texts} == {f"customer:{of.customer_id}"}
        assert [t.text_sha256 for t in texts] == [c.text_sha256 for c in of.communications]
    assert {t.split for texts in grouped.values() for t in texts} == {"train", "val", "test"}
    items = list(DatasetItem.objects.filter(version=version))
    manifest = canonical_manifest(rule=CASE_SPLIT_RULE, seed=3, items=items, task="multichannel")
    assert version.manifest == manifest and manifest["task"] == "multichannel"
    assert version.manifest["counts"]["cases"] == 6
    assert version.content_sha256 == content_sha256_of(items, task="multichannel")
    assert version.manifest_sha256 == manifest_sha256(manifest)
    provenance = version.provenance
    assert provenance["cases"] == 6 and provenance["labels"] == {"annotation_unanimous": 6}
    assert provenance["texts"] == {"origin": {"synthetic": 18}, "count": 18}
    assert provenance["text_labels"]["labelled"] == 6
    assert provenance["text_labels"]["sources"] == {"annotation_unanimous": 6}
    assert provenance["text_labels"]["unlabelled"]["count"] == 12
    assert provenance["agreement"]["raw"] == {"value": 1.0, "n": 6}
    assert version.leakage_report["passed"] is True


def test_the_same_cases_and_seed_give_the_same_checksums(cases: Cases) -> None:
    first = _cut(cases)
    other = create_dataset(actor=cases.owner, name="acme-cases-2", task="multichannel")
    second = cut_version(
        actor=cases.owner,
        dataset_id=other.pk,
        request=VersionRequest(task_ids=(cases.task_id,), seed=3),
    )

    assert (first.content_sha256, first.manifest_sha256) == (
        second.content_sha256,
        second.manifest_sha256,
    )


def test_one_customers_cases_share_a_split(cases: Cases, product: Product) -> None:
    """Customer 0's November joins their October in one split: the customer is the
    group, as in an intent version."""
    phone = "+91 98765 50000"
    november = [
        write(
            cases.owner,
            cases.campaign,
            channel=channel,
            text=text,
            when=at(day, month=11),
            phone=phone,
        )
        for channel, text, day in (
            (
                "call",
                "Agent: The branch visit went well? Customer: Yes, the locker is ready now.",
                4,
            ),
            ("email", "Thank you, the locker keys arrived and the nominee form is filed.", 9),
        )
    ]
    task = _labelled_case_task(
        cases.owner, cases.second, [Month(cases.campaign, november, "2026-11")], [INT], "November"
    )
    customer = f"customer:{cases.months[0].customer_id}"

    for seed in range(4):
        dataset = create_dataset(actor=cases.owner, name=f"by-customer-{seed}", task="multichannel")
        version = cut_version(
            actor=cases.owner,
            dataset_id=dataset.pk,
            request=VersionRequest(task_ids=(cases.task_id, task.pk), seed=seed),
        )
        held = DatasetItem.objects.filter(version=version, group_key=customer)
        assert held.values("case_key").distinct().count() == 2, version.provenance  # Oct, Nov
        assert len({item.split for item in held}) == 1, seed


def test_cases_whose_texts_cover_each_other_share_a_split(cases: Cases) -> None:
    """Two new customers' emails say the same thing: their cases join one component."""
    twins = []
    for n, phone in enumerate(("+91 98765 57001", "+91 98765 57002")):
        call = write(
            cases.owner,
            cases.campaign,
            channel="call",
            text=f"Agent: About the pension plan. Customer: Case {n} prefers another advisor.",
            when=at(4),
            phone=phone,
        )
        email = write(
            cases.owner,
            cases.campaign,
            channel="email",
            text="I discussed the annuity brochure with my spouse and we decline it for now.",
            when=at(8),
            phone=phone,
        )
        twins.append(Month(cases.campaign, [call, email]))
    task = _labelled_case_task(cases.owner, cases.second, twins, [D, D], "Twins")

    for seed in range(4):
        dataset = create_dataset(actor=cases.owner, name=f"twins-{seed}", task="multichannel")
        version = cut_version(
            actor=cases.owner,
            dataset_id=dataset.pk,
            request=VersionRequest(task_ids=(cases.task_id, task.pk), seed=seed),
        )
        emails = DatasetItem.objects.filter(
            version=version, key__in=[str(t.communications[1].pk) for t in twins]
        )
        assert len({item.split for item in emails}) == 1, seed
        assert version.leakage_report["passed"] is True


def _project_test_split(text_hash: str) -> None:
    dataset = Dataset.objects.create(org=None, name="elsewhere", task="intent")
    items = [FileItem(key="x-1", split="test", label=INT, text_sha256=text_hash)]
    manifest = canonical_manifest(rule="", seed=None, items=items)
    version = DatasetVersion.objects.create(
        dataset=dataset,
        version=1,
        source="files",
        source_path="experiments/datasets/elsewhere/v1",
        manifest=manifest,
        manifest_sha256=manifest_sha256(manifest),
        content_sha256=content_sha256((i.key, i.text_sha256, i.label, i.split) for i in items),
        item_count=1,
    )
    DatasetItem.objects.create(
        version=version, key="x-1", split="test", label=INT, text_sha256=text_hash
    )


def test_pins_hold_whole_cases(cases: Cases) -> None:
    """A case holding a registered test text stays in test; a case holding a copy of a
    baseline training line stays in train, all its texts with it."""
    in_test = cases.months[0].communications[1]
    _project_test_split(in_test.text_sha256)
    line, _ = CLEAR_CORPUS[0]
    phone = "+91 98765 57100"
    copied = Month(
        cases.campaign,
        [
            write(
                cases.owner,
                cases.campaign,
                channel="call",
                text=f"Agent: Shall we go on? Customer: {line}",
                when=at(6),
                phone=phone,
            ),
            write(
                cases.owner,
                cases.campaign,
                channel="email",
                text="Writing to say my brother may open an account too.",
                when=at(11),
                phone=phone,
            ),
        ],
    )
    task = _labelled_case_task(cases.owner, cases.second, [copied], [INT], "Copied")

    for seed in range(4):
        dataset = create_dataset(actor=cases.owner, name=f"pins-{seed}", task="multichannel")
        version = cut_version(
            actor=cases.owner,
            dataset_id=dataset.pk,
            request=VersionRequest(task_ids=(cases.task_id, task.pk), seed=seed),
        )
        grouped = _by_case(version)
        tested = next(
            texts
            for texts in grouped.values()
            if texts[0].key == str(cases.months[0].communications[0].pk)
        )
        trained = next(
            texts for texts in grouped.values() if texts[0].key == str(copied.communications[0].pk)
        )
        assert {t.split for t in tested} == {"test"}, seed
        assert {t.split for t in trained} == {"train"}, seed
        assert version.leakage_report["passed"] is True


def test_a_child_keeps_its_parents_case_splits(cases: Cases) -> None:
    parent = _cut(cases)
    phone = "+91 98765 57200"
    late = Month(
        cases.campaign,
        [
            write(
                cases.owner,
                cases.campaign,
                channel="call",
                text="Agent: About the gold loan. Customer: Send the valuation slot, Monday suits.",
                when=at(14),
                phone=phone,
            ),
            write(
                cases.owner,
                cases.campaign,
                channel="form",
                text="Helpful valuer, transparent charges, will pledge the bangles.",
                when=at(15),
                phone=phone,
            ),
        ],
    )
    task = _labelled_case_task(cases.owner, cases.second, [late], [INT], "Late")

    child = _cut(cases, cases.task_id, task.pk, seed=9)

    kept = dict(DatasetItem.objects.filter(version=parent).values_list("key", "split"))
    grown = dict(DatasetItem.objects.filter(version=child).values_list("key", "split"))
    assert child.parent_id == parent.pk and child.item_count == parent.item_count + 2
    assert all(grown[key] == split for key, split in kept.items())


def test_a_leak_the_splitter_missed_refuses_the_version_and_names_text_keys(
    cases: Cases, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A splitter that splits one customer's two cases would leak the customer; the
    text-level checks catch it and name the texts' keys."""
    phone = "+91 98765 50000"  # customer 0 again, in November
    november = Month(
        cases.campaign,
        [
            write(
                cases.owner,
                cases.campaign,
                channel="call",
                text="Agent: The locker? Customer: All sorted, thank you kindly.",
                when=at(3, month=11),
                phone=phone,
            )
        ],
        "2026-11",
    )
    task = _labelled_case_task(cases.owner, cases.second, [november], [INT], "November")
    november_key = f"{cases.months[0].customer_id}/{cases.campaign.pk}/2026-11"

    def misplaced(candidates: list[object], **kw: object) -> SplitPlan:
        plan = plan_splits(candidates, **kw)  # type: ignore[arg-type]
        splits = dict(plan.splits)
        october = next(
            k
            for k in splits
            if k.startswith(str(cases.months[0].customer_id)) and k != november_key
        )
        splits[november_key] = "test" if splits[october] != "test" else "train"
        return SplitPlan(splits=splits, excluded=plan.excluded)

    monkeypatch.setattr(case_versions, "plan_splits", misplaced)

    with pytest.raises(DatasetLeakageError) as refused:
        _cut(cases, cases.task_id, task.pk)

    [field] = refused.value.fields
    assert field.field == "leakage.group_in_two_splits"
    assert str(november.communications[0].pk) in field.message
    assert not DatasetVersion.objects.exists()


def test_the_cases_a_cut_leaves_out(cases: Cases) -> None:
    """A case with a purged text, one with a text received after its label, and one two
    tasks labelled differently are left out by case key (the dry run lists them)."""
    owner, months = cases.owner, cases.months
    keys = [f"{m.customer_id}/{cases.campaign.pk}/2026-10" for m in months]
    # Case 0 read again, otherwise: its label conflicts.
    _labelled_case_task(owner, cases.second, [months[0]], [D], "Again")
    # Case 1 gains a text after it was labelled.
    write(
        owner,
        cases.campaign,
        channel="email",
        text="One more thought arrived after the labels were given.",
        when=at(25),
        phone="+91 98765 50001",
    )
    # Case 2 loses a text to the retention purge.
    Organization.objects.filter(pk=owner.org_id).update(retention_days=30)
    Communication.objects.filter(pk=months[2].communications[2].pk).update(
        created_at=timezone.now() - timedelta(days=31)
    )
    purge_expired()
    again = AnnotationTask.objects.get(name="Again")

    preview = preview_version(
        actor=owner,
        dataset_id=cases.dataset.pk,
        request=VersionRequest(task_ids=(cases.task_id, again.pk), seed=3),
    )

    excluded = preview.excluded
    assert excluded["conflicting_labels"] == {"count": 1, "keys": [keys[0]]}
    assert excluded["case_changed"] == {"count": 1, "keys": [keys[1]]}
    assert excluded["text_purged"] == {"count": 1, "keys": [keys[2]]}
    assert preview.item_count == 9 and preview.counts["cases"] == 3


def test_a_text_received_between_the_two_readings_leaves_the_case_out(cases: Cases) -> None:
    """The second annotator read a text the first never saw: the case changed after its
    first reading, so a cut leaves it out, whatever the labels say."""
    phone = "+91 98765 57400"
    texts = [
        write(cases.owner, cases.campaign, channel="call", text=text, when=at(day), phone=phone)
        for text, day in (
            ("Agent: About the recurring deposit. Customer: Let me ask my accountant first.", 2),
            ("Agent: Following up on the deposit. Customer: The accountant is still away.", 9),
        )
    ]
    task = case_task(cases.owner, "Between")
    item = add(cases.owner, task, Month(cases.campaign, texts))
    label(task, item, [cases.owner], [U])
    write(
        cases.owner,
        cases.campaign,
        channel="email",
        text="My accountant approves, please open the recurring deposit at once.",
        when=at(15),
        phone=phone,
    )
    label(task, item, [cases.second], [U])
    close_task(actor=cases.owner, task_id=task.pk)
    key = LabeledExample.objects.get(annotation_item=item).case_key

    preview = preview_version(
        actor=cases.owner,
        dataset_id=cases.dataset.pk,
        request=VersionRequest(task_ids=(cases.task_id, task.pk), seed=3),
    )

    assert preview.excluded["case_changed"] == {"count": 1, "keys": [key]}


def test_cases_without_consent_are_left_out(owner: Membership, product: Product) -> None:
    """A real organization without training consent: every case is left out."""
    campaign = monthly(owner, product)
    months = [month(owner, campaign, n) for n in range(3)]
    second = reviewer(owner.org)
    task = _labelled_case_task(owner, second, months, [INT, D, U], "Real")
    dataset = create_dataset(actor=owner, name="real-cases", task="multichannel")

    with pytest.raises(DatasetEmptyError, match="no_consent 3"):
        cut_version(actor=owner, dataset_id=dataset.pk, request=VersionRequest(task_ids=(task.pk,)))


def test_a_dry_run_of_a_multichannel_cut_writes_nothing(cases: Cases) -> None:
    preview = preview_version(
        actor=cases.owner,
        dataset_id=cases.dataset.pk,
        request=VersionRequest(task_ids=(cases.task_id,), seed=3),
    )

    assert not DatasetVersion.objects.exists()
    assert preview.refusal is None and preview.item_count == 18
    version = _cut(cases)
    assert dict(preview.counts) == version.manifest["counts"]


def test_an_intent_dataset_refuses_case_tasks(cases: Cases) -> None:
    intent = create_dataset(actor=cases.owner, name="acme-calls")

    with pytest.raises(InvalidInputError, match="another kind"):
        cut_version(
            actor=cases.owner,
            dataset_id=intent.pk,
            request=VersionRequest(task_ids=(cases.task_id,)),
        )
    with pytest.raises(InvalidInputError, match="another kind"):
        _cut(cases, cases.calls_task_id)
    version = cut_version(
        actor=cases.owner,
        dataset_id=intent.pk,
        request=VersionRequest(task_ids=(cases.calls_task_id,)),
    )
    assert (
        version.item_count == 6
        and not DatasetItem.objects.filter(version=version).exclude(case_key="").exists()
    )


def test_the_export_writes_the_spec_layout_and_reads_back_with_the_versions_checksums(
    cases: Cases, tmp_path: Path
) -> None:
    version = _cut(cases)

    files = export_files(version)

    lines = [json.loads(line) for line in files.items.decode().splitlines()]
    assert len(lines) == 18
    assert {tuple(line) for line in lines} == {CASE_FIELDS}
    first = lines[0]
    item = DatasetItem.objects.get(version=version, key=first["key"])
    assert (first["case"], first["case_label"], first["order"], first["channel"]) == (
        item.case_key,
        item.case_label,
        item.order,
        item.channel,
    )
    manifest = json.loads(files.manifest)
    assert (manifest["task"], manifest["case_label_rule"], manifest["label_rule"]) == (
        "multichannel",
        "wts-case-rule-1",
        "wts-label-rule-1",
    )
    (tmp_path / "items.jsonl").write_bytes(files.items)
    (tmp_path / "manifest.json").write_bytes(files.manifest)
    read = read_folder(tmp_path)
    assert (read.task, read.case_label_rule) == ("multichannel", "wts-case-rule-1")
    assert read.content_sha256 == version.content_sha256
    assert read.manifest_sha256 == version.manifest_sha256
    records = read.records("train", purpose="train", cases=True)  # a fusion run's read
    assert records and all(record.case and record.case_label for record in records)


def test_a_verdict_on_a_fused_decision_never_enters_a_multichannel_cut(
    cases: Cases, product: Product
) -> None:
    """A review judged a fused decision's inputs, not its window's texts, and its key
    cannot rebuild the window exactly (a rolling window's end is kept to the second):
    a multichannel cut takes case tasks alone, refuses a period of reviews, and leaves a
    review's case-scoped example out. (The probe: a rolling verdict whose newest text's
    event time has a fraction of a second.)"""
    rolling = create_campaign(
        actor=cases.owner, product=product, name="Rolling", window_policy="rolling_30d"
    )
    phone = "+91 98765 57300"
    newest = datetime(2026, 10, 20, 9, 0, 0, 500_000, tzinfo=UTC)
    texts = [
        write(
            cases.owner,
            rolling,
            channel="call",
            text="Agent: About the demat account. Customer: I am not sure the fees suit me.",
            when=newest - timedelta(days=5),
            phone=phone,
        ),
        write(
            cases.owner,
            rolling,
            channel="email",
            text="Could you clarify the annual maintenance charge before I decide anything?",
            when=newest,
            phone=phone,
        ),
    ]
    decision = [process_communication(c.pk).decision for c in texts][-1]
    assert decision is not None and decision.window_id == "rolling_30d"
    kind = "decide" if decision.status == "REQUIRES_REVIEW" else "override"
    verdict, given = ("interested", INT) if decision.to_stop is not False else ("not_interested", D)
    record_review(
        actor=cases.owner,
        kind=kind,
        decision_id=decision.pk,
        verdict=verdict,
        label=given,
        note="" if kind == "decide" else "The reader of the whole window disagrees here.",
    )
    assert LabeledExample.objects.filter(source__in=["review", "override"], scope="case").exists()

    with pytest.raises(InvalidInputError) as refused:
        _cut(cases, cases.task_id, reviews_from=timezone.now() - timedelta(hours=1))

    assert [field.field for field in refused.value.fields] == ["reviews_from"]
    version = _cut(cases)
    assert version.provenance["labels"] == {"annotation_unanimous": 6}
    assert not DatasetItem.objects.filter(version=version, key=str(texts[-1].pk)).exists()


def test_the_export_registers_as_a_project_version_with_the_same_checksums(
    cases: Cases, tmp_path: Path
) -> None:
    """`dataset_export` writes the folder, and once committed `dataset_register` reads it
    back as the project's multichannel version, with the cut version's own checksums and
    each text's case, case label and order."""
    version = _cut(cases)
    checkout = make_checkout(tmp_path)
    out = "experiments/datasets/acme-cases/v1"

    def command(*args: str) -> str:
        written = StringIO()
        call_command(*args, stdout=written)
        return written.getvalue()

    with override_settings(REPO_ROOT=checkout.root):
        assert command("dataset_export", "acme-cases", "1", "--org", "acme", "--out", out)
        checkout.commit("the acme-cases export")
        command("dataset_register", out, "--name", "acme-cases")

    project = DatasetVersion.objects.get(dataset__org__isnull=True, dataset__name="acme-cases")
    assert (project.content_sha256, project.manifest_sha256) == (
        version.content_sha256,
        version.manifest_sha256,
    )
    assert (project.dataset.task, project.dataset.case_label_rule) == (
        "multichannel",
        "wts-case-rule-1",
    )
    mine = {i.key: (i.case_key, i.case_label, i.order, i.label) for i in version.items.all()}
    theirs = {i.key: (i.case_key, i.case_label, i.order, i.label) for i in project.items.all()}
    assert theirs == mine


def test_the_caps_of_a_multichannel_cut(cases: Cases, monkeypatch: pytest.MonkeyPatch) -> None:
    """At most `MAX_VERSION_CASES` cases, counted before any is read; at most
    `MAX_VERSION_ITEMS` texts; and a case grown past `CASE_MAX_TEXTS` since it was
    labelled is left out (`case_too_large`)."""
    from intentguard.datasets.selectors import cases as case_selectors

    monkeypatch.setattr(case_versions, "MAX_VERSION_CASES", 5)
    monkeypatch.setattr(case_versions, "_chosen", mock.Mock(side_effect=AssertionError("read")))
    with pytest.raises(DatasetTooLargeError, match="6 cases"):
        _cut(cases)
    monkeypatch.undo()
    monkeypatch.setattr(case_versions, "MAX_VERSION_ITEMS", 17)
    with pytest.raises(DatasetTooLargeError, match="18 texts"):
        _cut(cases)
    monkeypatch.undo()
    monkeypatch.setattr(case_selectors, "CASE_MAX_TEXTS", 2)
    with pytest.raises(DatasetEmptyError, match="case_too_large 6"):
        _cut(cases)
    assert not DatasetVersion.objects.exists()
