"""Dataset versions cut from annotations (ADR-0029): their items, splits and checksums,
which are stable; a leak refuses the version; purged text and missing consent are left
out; review examples of a period join; and a child keeps its parent's splits."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any
from unittest import mock

import pytest
from django.test import Client
from django.utils import timezone

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.communications.models import Communication
from intentguard.communications.services import IngestRequest, ingest, purge_expired
from intentguard.core.errors import InvalidInputError, NotFoundError
from intentguard.customers.models import Customer
from intentguard.datasets import selectors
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
    DatasetNameTakenError,
    DatasetSplitEmptyError,
    DatasetStrandedError,
    DatasetTooLargeError,
    TaskNotClosedError,
    VersionRequest,
    close_task,
    create_dataset,
    cut_version,
    preview_version,
    record_annotation,
    versions,
)
from intentguard.decisions.services import process_communication
from intentguard.domain.research import text_sha256
from intentguard.domain.splits import SPLIT_RULE, SplitPlan, plan_splits
from intentguard.orgs.models import Membership, Organization
from intentguard.reviews.services import record_review
from intentguard.scoring.baseline import CLEAR_CORPUS, PROBE_CORPUS
from intentguard.scoring.dataset_files import (
    FileItem,
    canonical_manifest,
    content_sha256,
    manifest_sha256,
)
from support.annotation import CALLS, calls, items_of, label_all, reviewer, task_over
from support.research import FROZEN, register_frozen

if TYPE_CHECKING:
    from conftest import Race

pytestmark = pytest.mark.django_db

INT, U, D = "INTERESTED", "UNCERTAIN", "DISENGAGED"
LABELS = [INT, D, INT, U, INT, U, D, U]


@dataclass(frozen=True)
class Labelled:
    owner: Membership
    second: Membership
    task_id: object
    dataset: Dataset
    calls: list[Communication]


def _labelled_task(
    owner: Membership, second: Membership, size: int, labels: list[str], **kw: object
) -> object:
    task = task_over(owner, size, **kw)  # type: ignore[arg-type]
    label_all(task, owner, labels)
    label_all(task, second, labels)
    close_task(actor=owner, task_id=task.pk)
    return task.pk


@pytest.fixture
def labelled(owner: Membership, product: Product) -> Labelled:
    """A synthetic organization's closed task over eight calls, labelled alike by the
    owner and a reviewer, and an empty dataset."""
    Organization.objects.filter(pk=owner.org_id).update(data_origin="synthetic")
    made = calls(owner)
    second = reviewer(owner.org)
    task_id = _labelled_task(owner, second, len(made), LABELS)
    return Labelled(owner, second, task_id, create_dataset(actor=owner, name="acme-calls"), made)


def _cut(world: Labelled, *task_ids: object, seed: int = 5, **kw: object) -> DatasetVersion:
    return cut_version(
        actor=world.owner,
        dataset_id=world.dataset.pk,
        request=VersionRequest(task_ids=tuple(task_ids or (world.task_id,)), seed=seed, **kw),  # type: ignore[arg-type]
    )


def test_a_version_holds_the_tasks_examples_and_its_checksums(labelled: Labelled) -> None:
    version = _cut(labelled)

    items = list(DatasetItem.objects.filter(version=version).order_by("key"))
    assert (version.version, version.source, version.parent_id) == (1, "annotation", None)
    assert (version.item_count, len(items), version.provisional) == (8, 8, False)
    by_key = {str(c.pk): c for c in labelled.calls}
    assert {item.key for item in items} == set(by_key)
    for item in items:
        call = by_key[item.key]
        assert (item.communication_id, item.text_sha256) == (call.pk, call.text_sha256)
        assert item.group_key == f"customer:{call.customer_id}"
        assert item.channel == "call" and item.example is not None
        assert item.example.annotation_item is not None
    assert version.manifest == canonical_manifest(rule=SPLIT_RULE, seed=5, items=items)
    assert version.manifest_sha256 == manifest_sha256(version.manifest)
    assert version.content_sha256 == content_sha256(
        (i.key, i.text_sha256, i.label, i.split) for i in items
    )
    # Stratified by label (no scenario was set): 3 INTERESTED, 2 DISENGAGED, 3 UNCERTAIN.
    assert version.counts["split"] == {"test": 3, "train": 2, "val": 3}
    assert version.leakage_report["passed"] is True
    provenance = version.provenance
    assert provenance["labels"] == {"annotation_unanimous": 8}
    assert provenance["texts"] == {"origin": {"synthetic": 8}}
    assert (provenance["annotators"], provenance["adjudicators"]) == (2, 0)
    assert provenance["agreement"]["raw"] == {"value": 1.0, "n": 8}
    assert provenance["agreement"]["kappa"][0]["annotators"] == ["annotator-1", "annotator-2"]
    [event] = AuditEvent.objects.filter(action="dataset_version.created")
    assert (event.subject_id, event.context["item_count"]) == (version.pk, 8)
    assert event.context["counts"]["split"] == {"test": 3, "train": 2, "val": 3}


def test_the_same_items_and_seed_give_the_same_checksums(labelled: Labelled) -> None:
    first = _cut(labelled)
    twin = create_dataset(actor=labelled.owner, name="acme-twin")

    again = cut_version(
        actor=labelled.owner,
        dataset_id=twin.pk,
        request=VersionRequest(task_ids=(labelled.task_id,), seed=5),  # type: ignore[arg-type]
    )

    assert (again.content_sha256, again.manifest_sha256) == (
        first.content_sha256,
        first.manifest_sha256,
    )


def test_an_item_copying_a_training_line_lands_in_train(labelled: Labelled) -> None:
    """The baseline trained on `CLEAR_CORPUS`: a copy of one of its lines is pinned to
    train, so val and test never hold text the baseline has seen."""
    line, _ = CLEAR_CORPUS[0]
    copied = calls(
        labelled.owner, [f"Agent: Shall we go on? Customer: {line}"], first_phone=9876541000
    )[0]
    extra = _labelled_task(
        labelled.owner, labelled.second, 1, [INT], name="extra", not_in_other_task=True
    )

    for seed in range(4):
        dataset = create_dataset(actor=labelled.owner, name=f"clear-{seed}")
        version = cut_version(
            actor=labelled.owner,
            dataset_id=dataset.pk,
            request=VersionRequest(task_ids=(labelled.task_id, extra), seed=seed),  # type: ignore[arg-type]
        )
        assert DatasetItem.objects.get(version=version, communication=copied).split == "train"
        assert version.leakage_report["checks"]["clear_corpus_in_val_or_test"]["passed"] is True


def test_a_leak_the_splitter_missed_refuses_the_version_and_names_keys_only(
    labelled: Labelled, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check guards the splitter: a plan that put a training-line copy in test is
    refused, naming the item's key and never its text."""
    line, _ = CLEAR_CORPUS[0]
    copied = calls(
        labelled.owner, [f"Agent: Shall we go on? Customer: {line}"], first_phone=9876541000
    )[0]
    extra = _labelled_task(
        labelled.owner, labelled.second, 1, [INT], name="extra", not_in_other_task=True
    )
    planned = plan_splits

    def misplaced(*args: object, **kwargs: object) -> SplitPlan:
        plan = planned(*args, **kwargs)  # type: ignore[arg-type]
        return SplitPlan(splits={**plan.splits, str(copied.pk): "test"}, excluded=plan.excluded)

    monkeypatch.setattr(versions, "plan_splits", misplaced)

    with pytest.raises(DatasetLeakageError) as refused:
        _cut(labelled, labelled.task_id, extra)

    assert refused.value.code == "dataset_leakage" and refused.value.status == 422
    [field] = refused.value.fields
    assert field.field == "leakage.clear_corpus_in_val_or_test"
    assert str(copied.pk) in field.message and line not in field.message
    assert line not in (refused.value.detail or "")
    assert not DatasetVersion.objects.exists()


def _project_test_split(text_hash: str) -> None:
    """A project dataset registered with one test item: a text of `text_hash`."""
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


def test_an_item_pinned_to_train_whose_text_entered_a_test_split_is_left_out(
    labelled: Labelled,
) -> None:
    """An earlier version pinned it to train; another registered version now holds its
    text in test. It can keep neither split, so it is left out, listed by key."""
    parent = _cut(labelled)
    pinned = DatasetItem.objects.filter(version=parent, split="train").order_by("key").first()
    assert pinned is not None
    _project_test_split(pinned.text_sha256)

    child = _cut(labelled)

    assert child.item_count == parent.item_count - 1
    assert not DatasetItem.objects.filter(version=child, key=pinned.key).exists()
    assert child.provenance["excluded"] == {"pin_conflict": {"count": 1, "keys": [pinned.key]}}
    kept = dict(DatasetItem.objects.filter(version=parent).values_list("key", "split"))
    grown = dict(DatasetItem.objects.filter(version=child).values_list("key", "split"))
    assert all(kept[key] == split for key, split in grown.items())  # nothing moved
    assert child.leakage_report["passed"] is True


def test_the_frozen_test_split_counts_as_registered(labelled: Labelled) -> None:
    frozen = register_frozen().version
    test_hashes = set(
        DatasetItem.objects.filter(version=frozen, split="test").values_list(
            "text_sha256", flat=True
        )
    )

    assert test_hashes and test_hashes <= selectors.registered_test_hashes(labelled.owner.org)
    assert _cut(labelled).leakage_report["compared"]["registered_test_texts"] == len(test_hashes)


def test_purged_text_is_left_out(labelled: Labelled) -> None:
    gone = labelled.calls[0]
    Organization.objects.filter(pk=labelled.owner.org_id).update(retention_days=30)
    Communication.objects.filter(pk=gone.pk).update(created_at=timezone.now() - timedelta(days=31))
    purge_expired()

    version = _cut(labelled)

    assert version.item_count == 7
    assert not DatasetItem.objects.filter(version=version, key=str(gone.pk)).exists()
    assert version.provenance["excluded"] == {"text_purged": {"count": 1, "keys": [str(gone.pk)]}}


def test_examples_without_consent_are_left_out(owner: Membership, product: Product) -> None:
    calls(owner, CALLS[:2])
    second = reviewer(owner.org)
    task_id = _labelled_task(owner, second, 2, [INT, D])  # a real organization, no consent
    dataset = create_dataset(actor=owner, name="real-calls")

    with pytest.raises(DatasetEmptyError, match="no_consent 2"):
        cut_version(
            actor=owner,
            dataset_id=dataset.pk,
            request=VersionRequest(task_ids=(task_id,)),  # type: ignore[arg-type]
        )
    Organization.objects.filter(pk=owner.org_id).update(training_consent=True)
    with pytest.raises(DatasetEmptyError):  # consent counts as it was when they labelled
        cut_version(
            actor=owner,
            dataset_id=dataset.pk,
            request=VersionRequest(task_ids=(task_id,)),  # type: ignore[arg-type]
        )
    with pytest.raises(DatasetEmptyError, match="no labelled example"):
        cut_version(actor=owner, dataset_id=dataset.pk, request=VersionRequest())


def test_review_examples_of_a_period_join_and_are_counted_apart(labelled: Labelled) -> None:
    owner = labelled.owner
    bare = ingest(
        actor=owner,
        request=IngestRequest(
            text="Agent: Can you hear me? Customer: Yes.",
            product_code="gold-card",
            phone="+91 9876542000",
        ),
    ).communication
    decision = process_communication(bare.pk).decision
    assert decision is not None and decision.status == "REQUIRES_REVIEW"
    record_review(
        actor=owner,
        kind="decide",
        decision_id=decision.pk,
        verdict="interested",
        label=INT,
        note="",
    )

    version = _cut(labelled, reviews_from=timezone.now() - timedelta(hours=1))

    assert version.item_count == 9
    assert version.provenance["labels"] == {"annotation_unanimous": 8, "review": 1}
    assert version.provenance["reviews"]["to"] is None
    later = _cut(labelled, reviews_from=timezone.now() + timedelta(hours=1))
    assert later.item_count == 8


def test_a_child_keeps_its_parents_splits(labelled: Labelled) -> None:
    owner = labelled.owner
    parent = _cut(labelled, seed=1)
    calls(
        owner,
        ["Agent: Ready to switch? Customer: Yes, switch me over this Friday."],
        first_phone=9876543000,
    )
    more = _labelled_task(owner, labelled.second, 1, [INT], name="more", not_in_other_task=True)

    child = _cut(labelled, labelled.task_id, more, seed=99)

    assert (child.version, child.parent_id) == (2, parent.pk)
    kept = dict(DatasetItem.objects.filter(version=parent).values_list("key", "split"))
    grown = dict(DatasetItem.objects.filter(version=child).values_list("key", "split"))
    assert len(grown) == 9 and {key: grown[key] for key in kept} == kept


def test_one_customers_calls_share_a_split(labelled: Labelled) -> None:
    owner = labelled.owner
    same = [
        ingest(
            actor=owner,
            request=IngestRequest(text=text, product_code="gold-card", phone="+91 9876544000"),
        ).communication
        for text in (
            "Agent: Following up on the gold card. Customer: Still deciding, call me in June.",
            "Agent: Hello again about the card. Customer: June did not work, try me in August.",
        )
    ]
    more = _labelled_task(owner, labelled.second, 2, [U, U], name="one", not_in_other_task=True)

    version = _cut(labelled, labelled.task_id, more, seed=4)

    pair = DatasetItem.objects.filter(version=version, communication__in=same)
    assert pair.count() == 2
    assert len({item.group_key for item in pair}) == 1
    assert len({item.split for item in pair}) == 1


def test_only_closed_tasks_of_the_organization_and_its_own_datasets(labelled: Labelled) -> None:
    owner = labelled.owner
    calls(
        owner,
        ["Agent: One more thing? Customer: No, that is all, thank you kindly."],
        first_phone=9876545000,
    )
    open_task = task_over(owner, 1, name="open", not_in_other_task=True)

    with pytest.raises(TaskNotClosedError):
        _cut(labelled, labelled.task_id, open_task.pk)
    with pytest.raises(NotFoundError):
        _cut(labelled, labelled.task_id, labelled.dataset.pk)  # not a task id
    project = register_frozen().version.dataset
    with pytest.raises(NotFoundError):  # the project's datasets take no API write
        cut_version(
            actor=owner,
            dataset_id=project.pk,
            request=VersionRequest(task_ids=(labelled.task_id,)),  # type: ignore[arg-type]
        )
    with pytest.raises(DatasetNameTakenError):
        create_dataset(actor=owner, name="acme-calls")
    assert not DatasetVersion.objects.filter(dataset__org=owner.org).exists()
    assert items_of(open_task)[0].state == "open"


def test_a_request_or_a_dataset_that_cannot_be_cut_is_refused(labelled: Labelled) -> None:
    owner = labelled.owner
    now = timezone.now()

    with pytest.raises(InvalidInputError) as refused:
        cut_version(
            actor=owner,
            dataset_id=labelled.dataset.pk,
            request=VersionRequest(
                task_ids=tuple(uuid.uuid4() for _ in range(51)),
                reviews_from=now,
                reviews_to=now - timedelta(hours=1),
            ),
        )
    assert {field.field for field in refused.value.fields} == {"task_ids", "reviews_to"}
    other_rule = create_dataset(actor=owner, name="other-rule", label_rule="acme-rule-2")
    with pytest.raises(InvalidInputError, match="another rule"):
        cut_version(
            actor=owner,
            dataset_id=other_rule.pk,
            request=VersionRequest(task_ids=(labelled.task_id,)),  # type: ignore[arg-type]
        )
    with pytest.raises(InvalidInputError, match="intent or multichannel"):
        create_dataset(actor=owner, name="cases", task="cases")
    with pytest.raises(InvalidInputError) as refused:  # a case rule is a multichannel one's
        create_dataset(actor=owner, name="cases", case_label_rule="wts-case-rule-1")
    assert [field.field for field in refused.value.fields] == ["case_label_rule"]
    with pytest.raises(InvalidInputError, match="another kind"):  # 4.9: its tasks are cases
        cut_version(
            actor=owner,
            dataset_id=create_dataset(actor=owner, name="cases", task="multichannel").pk,
            request=VersionRequest(task_ids=(labelled.task_id,)),  # type: ignore[arg-type]
        )
    with pytest.raises(InvalidInputError):
        create_dataset(actor=owner, name="no-rule", label_rule=" ")
    with pytest.raises(InvalidInputError, match="lowercase"):
        create_dataset(actor=owner, name="Not A Slug")
    assert not DatasetVersion.objects.exists()


# ---- review findings: near-duplicates, pins, stamps, conflicts, the cap -------------------


def _both_label(
    task_id: uuid.UUID, owner: Membership, second: Membership, label_of: dict[uuid.UUID, str]
) -> None:
    """Two people label every item of the task, each item by its communication."""
    task = AnnotationTask.objects.get(pk=task_id)
    for item in items_of(task):
        for annotator in (owner, second):
            record_annotation(
                actor=annotator,
                task_id=task.pk,
                item_id=item.pk,
                label=label_of.get(item.communication_id, INT),  # type: ignore[arg-type]
            )


def _synthetic_task(
    owner: Membership, texts: list[str], *, first_phone: int, name: str
) -> tuple[Membership, object, list[Communication]]:
    Organization.objects.filter(pk=owner.org_id).update(data_origin="synthetic")
    made = calls(owner, texts, first_phone=first_phone)
    second = reviewer(owner.org)
    task = task_over(owner, len(made), name=name)
    _both_label(task.pk, owner, second, {})
    close_task(actor=owner, task_id=task.pk)
    return second, task.pk, made


NEAR_PAIRS = [
    ("Please stop calling me!", "please stop calling me"),
    (
        "Send the forms tonight, I will sign tomorrow.",
        "send the forms tonight i will sign tomorrow",
    ),
    ("Maybe next month, call me then.", "Maybe next month call me then"),
    (
        "The rate looks fine, but the paperwork scares me.",
        "the rate looks fine but the paperwork scares me",
    ),
    ("Thursday at four works for me.", "Thursday at four works for me"),
    ("Sounds good to me", "Sounds good to me but I need to check the numbers with my accountant"),
    (
        "Ring my office on Friday",
        "Ring my office on Friday afternoon, my assistant keeps the diary",
    ),
    (
        "We switched banks already",
        "We switched banks already last spring, so the card is no use now",
    ),
    ("Fees are too steep", "Fees are too steep for a student like me, maybe after graduation"),
]


def _split_by_call(version: DatasetVersion) -> dict[uuid.UUID, str]:
    return dict(
        DatasetItem.objects.filter(version=version).values_list("communication_id", "split")
    )


def _contained_report(version: DatasetVersion) -> dict[str, object]:
    reported: dict[str, dict[str, object]] = version.leakage_report["reported"]
    return reported["contained_texts_across_splits"]


def test_near_duplicates_share_a_split_and_contained_texts_are_only_reported(
    owner: Membership, product: Product
) -> None:
    """Five punctuation variants cover each other: each pair shares a split at every
    seed. Four short texts sit inside longer ones without covering them: they join
    nothing, and a pair dealt to two splits is reported, never refused."""
    texts = [
        f"Agent: Opening line number {n}{side}. Customer: {text}"
        for n, pair in enumerate(NEAR_PAIRS)
        for side, text in zip("ab", pair, strict=True)
    ]
    _, task_id, made = _synthetic_task(owner, texts, first_phone=9876547000, name="pairs")
    variants, inside = range(5), range(5, len(NEAR_PAIRS))
    straddled = 0

    for seed in range(6):
        dataset = create_dataset(actor=owner, name=f"pairs-{seed}")
        version = cut_version(
            actor=owner,
            dataset_id=dataset.pk,
            request=VersionRequest(task_ids=(task_id,), seed=seed),  # type: ignore[arg-type]
        )
        split = _split_by_call(version)
        assert all(split[made[2 * n].pk] == split[made[2 * n + 1].pk] for n in variants)
        apart = sorted(
            [str(made[2 * n].pk), str(made[2 * n + 1].pk)]
            for n in inside
            if split[made[2 * n].pk] != split[made[2 * n + 1].pk]
        )
        assert version.leakage_report["passed"] is True
        assert _contained_report(version)["pairs"] == apart
        straddled += len(apart)
    assert straddled  # some seed dealt a contained pair to two splits, and it passed


TEMPLATE = ("not", "now", "maybe", "next", "spring")
ASIDES = (
    "roof repair", "garden plans", "car service", "boiler fitting", "kitchen budget",
    "wedding deposit", "harvest contract", "exam results", "house sale", "surgery recovery",
    "audit review", "tour dates", "lease renewal", "pension approval", "fence permit",
    "bakery opening", "studio rental", "tractor inspection", "visa interview",
)  # fmt: skip


def test_a_template_inside_twenty_calls_cuts_in_normal_proportions(
    owner: Membership, product: Product
) -> None:
    """One call's five words, four of them in each of nineteen other calls: the short
    call is contained in all nineteen, which used to join the twenty into one split.
    Now they are dealt 8/6/6 and the pairs dealt apart are reported."""
    texts = [
        "Agent: Quick question about the card. Customer: Not now, maybe next spring.",
        *(
            f"Agent: Call {n + 1} about the card. Customer: "
            + " ".join(word for k, word in enumerate(TEMPLATE) if k != n % len(TEMPLATE))
            + f", {aside}."
            for n, aside in enumerate(ASIDES)
        ),
    ]
    _, task_id, made = _synthetic_task(owner, texts, first_phone=9876552000, name="template")
    dataset = create_dataset(actor=owner, name="template")

    version = cut_version(
        actor=owner,
        dataset_id=dataset.pk,
        request=VersionRequest(task_ids=(task_id,), seed=3),  # type: ignore[arg-type]
    )

    assert version.counts["split"] == {"test": 8, "val": 6, "train": 6}
    assert version.leakage_report["passed"] is True
    split = _split_by_call(version)
    short = made[0]
    apart = sorted(str(c.pk) for c in made[1:] if split[c.pk] != split[short.pk])
    report = _contained_report(version)
    assert report["pairs"] == [[str(short.pk), key] for key in apart]
    assert report["count"] == len(apart) + 1 and len(apart) >= 12


SHORT_REPLIES = (
    "Not interested thanks",
    "Call me tomorrow",
    "Send the details",  # inside lines of both corpora
    "No thank you",
    "Maybe later thanks",
    "Yes please send",
    "Not right now",  # inside lines of both corpora
    "Call me later please",
    "Sounds good thanks",
    "I am not interested",
    "Please stop calling me",
    "Yes go ahead",
)


def test_short_replies_are_pinned_nowhere(owner: Membership, product: Product) -> None:
    """Replies under five words sit inside corpus lines, some inside lines of both
    corpora, and are too common to be copies: nothing is pinned or left out, and the
    version is dealt as rounding allows. A five-word reply inside a probe line is a
    copy, and stays in test."""
    texts = [
        f"Agent: Is this a good time to talk about the card? Customer: {reply}"
        for reply in (*SHORT_REPLIES, "I will think about it")
    ]
    _, task_id, made = _synthetic_task(owner, texts, first_phone=9876553000, name="replies")

    for seed in range(3):
        dataset = create_dataset(actor=owner, name=f"replies-{seed}")
        version = cut_version(
            actor=owner,
            dataset_id=dataset.pk,
            request=VersionRequest(task_ids=(task_id,), seed=seed),  # type: ignore[arg-type]
        )
        assert version.item_count == len(texts) and version.provenance["excluded"] == {}
        assert version.counts["split"] == {"test": 5, "val": 4, "train": 4}
        assert _split_by_call(version)[made[-1].pk] == "test"
        assert version.leakage_report["passed"] is True


CUSTOMER_CALLS = (
    "Agent: About the savings plan. Customer: My daughter handles the money, ask her next week.",
    "Agent: Following up on the plan. Customer: She was travelling, try again after the holidays.",
    "Agent: Checking in again. Customer: We looked at the brochure and liked the interest rate.",
    "Agent: Any questions? Customer: Only whether the branch near the station stays open.",
    "Agent: Ready to proceed? Customer: Almost, the bank manager wants one more signature.",
    "Agent: Last call about the plan. Customer: Everything is signed, please confirm by letter.",
)


def test_a_customers_earlier_calls_keep_train_and_a_new_probe_copy_is_left_out(
    labelled: Labelled, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v1 put one customer's six calls in train (the plan is set here; a seed could
    have dealt it). The customer then makes a call copying a probe line, pinned to
    test: v2 keeps the six in train and leaves the copy out alone."""
    owner, phone = labelled.owner, "+91 9876554000"
    six = [
        ingest(
            actor=owner, request=IngestRequest(text=text, product_code="gold-card", phone=phone)
        ).communication
        for text in CUSTOMER_CALLS
    ]
    theirs = _labelled_task(
        owner, labelled.second, 6, [INT] * 6, name="six", not_in_other_task=True
    )
    planned = plan_splits

    def in_train(*args: object, **kwargs: object) -> SplitPlan:
        plan = planned(*args, **kwargs)  # type: ignore[arg-type]
        return SplitPlan(
            splits={**plan.splits, **{str(c.pk): "train" for c in six}}, excluded=plan.excluded
        )

    with monkeypatch.context() as patched:
        patched.setattr(versions, "plan_splits", in_train)
        parent = _cut(labelled, labelled.task_id, theirs)
    copy = ingest(
        actor=owner,
        request=IngestRequest(
            text=f"Agent: Anything else? Customer: {PROBE_CORPUS[0]}",
            product_code="gold-card",
            phone=phone,
        ),
    ).communication
    probe = _labelled_task(owner, labelled.second, 1, [INT], name="probe", not_in_other_task=True)

    child = _cut(labelled, labelled.task_id, theirs, probe)

    kept = dict(DatasetItem.objects.filter(version=parent).values_list("key", "split"))
    grown = dict(DatasetItem.objects.filter(version=child).values_list("key", "split"))
    assert {grown[str(c.pk)] for c in six} == {"train"}
    assert grown == kept  # nothing moved, and nothing joined
    assert child.provenance["excluded"] == {"pin_conflict": {"count": 1, "keys": [str(copy.pk)]}}
    assert child.leakage_report["passed"] is True


SHARED_WORDS = (
    "about the new travel card offer with lower fees and better cover for long trips abroad"
)
TRAIN_WORDS, TEST_WORDS = "sounds useful so sign me", "but rather wait until spring"


def test_a_new_call_joining_a_train_cluster_to_a_test_cluster_is_left_out_as_a_bridge(
    labelled: Labelled, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v1 put six calls that cover each other in train and three others in test (the
    plan is set here; a seed could have dealt it). A new call covers all nine and would
    merge them into one component: it alone is left out, and the nine keep their
    splits."""
    owner, second = labelled.owner, labelled.second
    clusters = calls(
        owner,
        [f"Agent: Call {n}. Customer: {SHARED_WORDS} {TRAIN_WORDS}" for n in range(6)]
        + [f"Agent: Visit {n}. Customer: {SHARED_WORDS} {TEST_WORDS}" for n in range(3)],
        first_phone=9876555000,
    )
    nine = _labelled_task(owner, second, 9, [INT] * 9, name="nine", not_in_other_task=True)
    forced = {str(c.pk): "train" for c in clusters[:6]} | {str(c.pk): "test" for c in clusters[6:]}
    planned = plan_splits

    def as_forced(*args: object, **kwargs: object) -> SplitPlan:
        plan = planned(*args, **kwargs)  # type: ignore[arg-type]
        return SplitPlan(splits={**plan.splits, **forced}, excluded=plan.excluded)

    with monkeypatch.context() as patched:
        patched.setattr(versions, "plan_splits", as_forced)
        parent = _cut(labelled, labelled.task_id, nine)
    [bridge] = calls(
        owner,
        [f"Agent: One more. Customer: {SHARED_WORDS} {TRAIN_WORDS} {TEST_WORDS}"],
        first_phone=9876555100,
    )
    new = _labelled_task(owner, second, 1, [INT], name="bridge", not_in_other_task=True)

    child = _cut(labelled, labelled.task_id, nine, new)

    kept = dict(DatasetItem.objects.filter(version=parent).values_list("key", "split"))
    grown = dict(DatasetItem.objects.filter(version=child).values_list("key", "split"))
    assert grown == kept and {grown[key] for key in forced} == {"train", "test"}
    assert child.provenance["excluded"] == {"bridge": {"count": 1, "keys": [str(bridge.pk)]}}
    assert child.leakage_report["passed"] is True


def test_another_dataset_keeps_out_of_test_what_the_first_trains_on(
    owner: Membership, product: Product
) -> None:
    """Dataset A splits sixty calls; five more datasets each take twelve of them. What A
    trains or validates on never enters their test splits, so A's next version keeps all
    sixty where they were."""
    texts = [
        f"Agent: Hello {n}. Customer: "
        + " ".join(f"{chr(97 + (n + 3 * k) % 26)}{n}q{k}" for k in range(12))
        for n in range(60)
    ]
    second, all_calls, _ = _synthetic_task(owner, texts, first_phone=9876556000, name="all")
    wide = create_dataset(actor=owner, name="wide")
    first = cut_version(
        actor=owner,
        dataset_id=wide.pk,
        request=VersionRequest(task_ids=(all_calls,), seed=1),  # type: ignore[arg-type]
    )
    in_wide = dict(DatasetItem.objects.filter(version=first).values_list("key", "split"))

    for n, sample_seed in enumerate((9, 3, 4, 5, 6)):
        sample = task_over(owner, 12, seed=sample_seed, name=f"sample-{n}")
        _both_label(sample.pk, owner, second, {})
        close_task(actor=owner, task_id=sample.pk)
        narrow = create_dataset(actor=owner, name=f"narrow-{n}")
        version = cut_version(
            actor=owner, dataset_id=narrow.pk, request=VersionRequest(task_ids=(sample.pk,), seed=2)
        )
        split = dict(DatasetItem.objects.filter(version=version).values_list("key", "split"))
        assert {key for key, s in split.items() if s == "test"} == {
            key for key in split if in_wide[key] == "test"
        }
        assert version.leakage_report["checks"]["test_in_another_datasets_train_or_val"]["passed"]
    again = cut_version(
        actor=owner,
        dataset_id=wide.pk,
        request=VersionRequest(task_ids=(all_calls,), seed=1),  # type: ignore[arg-type]
    )

    assert again.item_count == 60 and again.provenance["excluded"] == {}
    assert dict(DatasetItem.objects.filter(version=again).values_list("key", "split")) == in_wide


@pytest.mark.django_db(transaction=True)
def test_two_datasets_cut_at_once_take_turns(
    owner: Membership, product: Product, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two datasets of one organization cut over the same calls at once: the second
    waits for the first's commit, then keeps its test split and keeps what it trains
    on out of test, instead of reading the splits before they exist."""
    Organization.objects.filter(pk=owner.org_id).update(data_origin="synthetic")
    calls(owner)
    second = reviewer(owner.org)
    task = task_over(owner, len(CALLS))
    _both_label(task.pk, owner, second, {})
    close_task(actor=owner, task_id=task.pk)
    first, other = (create_dataset(actor=owner, name=name) for name in ("first", "other"))
    planned = plan_splits

    def held(*args: object, **kwargs: object) -> SplitPlan:
        race.hold()
        return planned(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(versions, "plan_splits", held)

    def cut(dataset: Dataset, seed: int) -> DatasetVersion:
        actor = Membership.objects.select_related("org", "user").get(pk=owner.pk)
        return cut_version(
            actor=actor,
            dataset_id=dataset.pk,
            request=VersionRequest(task_ids=(task.pk,), seed=seed),
        )

    outcomes = race.run(lambda: cut(first, 1), lambda: cut(other, 2), in_turn=True)

    assert [type(outcome).__name__ for outcome in outcomes] == ["DatasetVersion"] * 2
    assert race.lock_waits >= 1
    tested = [
        set(
            DatasetItem.objects.filter(version__dataset=d, split="test").values_list(
                "key", flat=True
            )
        )
        for d in (first, other)
    ]
    assert tested[0] and tested[0] == tested[1]


def test_copies_of_a_registered_test_split_stay_in_test(
    owner: Membership, product: Product
) -> None:
    """The frozen benchmark's own 62 calls, cut as an organization's dataset: every copy
    of a frozen test text is pinned to test, and so is wts-017, a line of the baseline's
    held-out probes; no seed is refused."""
    rows = [
        json.loads(line)
        for line in (FROZEN / "wts_benchmark.jsonl").read_text().splitlines()
        if line.strip()
    ]
    probe = next(row for row in rows if row["id"] == "wts-017")
    frozen = register_frozen().version
    frozen_tests = set(
        DatasetItem.objects.filter(version=frozen, split="test").values_list(
            "text_sha256", flat=True
        )
    )
    _, task_id, _ = _synthetic_task(
        owner, [row["text"] for row in rows], first_phone=9876548000, name="benchmark"
    )

    for seed in (0, 1, 2):
        dataset = create_dataset(actor=owner, name=f"bench-{seed}")
        version = cut_version(
            actor=owner,
            dataset_id=dataset.pk,
            request=VersionRequest(task_ids=(task_id,), seed=seed),  # type: ignore[arg-type]
        )
        items = list(DatasetItem.objects.filter(version=version))
        assert len(items) == len(rows) == 62 and version.leakage_report["passed"] is True
        assert {i.split for i in items if i.text_sha256 in frozen_tests} == {"test"}
        assert sum(1 for i in items if i.text_sha256 in frozen_tests) == 23
        [copy] = [i for i in items if i.text_sha256 == text_sha256(probe["text"])]
        assert copy.split == "test"


def test_every_earlier_version_pins_its_items(labelled: Labelled) -> None:
    """v1 holds T1 and T2, v2 only T1, v3 both again: T2's items keep v1's splits."""
    owner = labelled.owner
    calls(owner, list(CALLS[:4]), first_phone=9876549000)
    more = task_over(owner, 4, name="t2", not_in_other_task=True)
    _both_label(more.pk, owner, labelled.second, {})
    close_task(actor=owner, task_id=more.pk)

    first = _cut(labelled, labelled.task_id, more.pk, seed=1)
    second = _cut(labelled, labelled.task_id, seed=2)
    third = _cut(labelled, labelled.task_id, more.pk, seed=3)

    kept = dict(DatasetItem.objects.filter(version=first).values_list("key", "split"))
    grown = dict(DatasetItem.objects.filter(version=third).values_list("key", "split"))
    assert (second.item_count, third.item_count) == (8, 12)
    assert grown == kept  # T2's items came back to the splits v1 gave them
    assert third.parent_id == second.pk


def test_a_merge_after_a_version_leaves_out_what_cannot_stay(labelled: Labelled) -> None:
    """Two customers merged after v1, one call in test and one in train: a tie between
    the earlier versions' splits, which test wins; the train call is left out by key,
    and nothing changes split."""
    parent = _cut(labelled, seed=3)
    split_of = dict(
        DatasetItem.objects.filter(version=parent).values_list("communication_id", "split")
    )
    tested = next(c for c in labelled.calls if split_of[c.pk] == "test")
    trained = next(c for c in labelled.calls if split_of[c.pk] == "train")
    Customer.objects.filter(pk=trained.customer_id).update(
        merged_into_id=tested.customer_id, merged_at=timezone.now()
    )

    child = _cut(labelled, seed=3)

    assert child.item_count == parent.item_count - 1
    assert child.provenance["excluded"] == {"pin_conflict": {"count": 1, "keys": [str(trained.pk)]}}
    grown = dict(DatasetItem.objects.filter(version=child).values_list("communication_id", "split"))
    assert grown[tested.pk] == "test" and trained.pk not in grown
    assert all(split_of[key] == split for key, split in grown.items())


def test_the_origin_is_the_communications_stamp_not_the_organizations_flag(
    owner: Membership, owner_client: Client, product: Product
) -> None:
    """Real calls stay real when the flag is flipped: without consent they never enter a
    version, and the call ingested after the flip is the only synthetic one. One item
    cannot fill three splits, so the dry run shows it and the cut is refused."""
    real = calls(owner, list(CALLS[:2]))
    flipped = owner_client.patch(
        "/api/v1/orgs/current", {"data_origin": "synthetic"}, "application/json"
    )
    assert flipped.status_code == 200
    invented = calls(owner, [CALLS[2]], first_phone=9876549500)
    second = reviewer(owner.org)
    task = task_over(owner, 3)
    _both_label(task.pk, owner, second, {})
    close_task(actor=owner, task_id=task.pk)
    dataset = create_dataset(actor=owner, name="flipped")

    preview = preview_version(
        actor=owner, dataset_id=dataset.pk, request=VersionRequest(task_ids=(task.pk,))
    )
    with pytest.raises(DatasetSplitEmptyError):
        cut_version(actor=owner, dataset_id=dataset.pk, request=VersionRequest(task_ids=(task.pk,)))

    assert [c.origin for c in Communication.objects.filter(pk__in=[c.pk for c in real])] == [
        "real"
    ] * 2
    split_counts: Any = preview.counts["split"]
    assert preview.item_count == 1 and sum(split_counts.values()) == 1
    assert preview.excluded["no_consent"] == {
        "count": 2,
        "keys": sorted(str(c.pk) for c in real),
    }
    assert preview.refusal is not None and preview.refusal["code"] == "dataset_split_empty"
    assert str(invented[0].pk) not in str(preview.excluded)
    assert set(
        LabeledExample.objects.filter(communication__in=real).values_list("origin", flat=True)
    ) == {"real"}


def test_one_call_labelled_differently_in_two_tasks_is_left_out(labelled: Labelled) -> None:
    owner, second = labelled.owner, labelled.second
    again = task_over(owner, 8, name="second look")
    first_labels = dict(LabeledExample.objects.values_list("communication_id", "label"))
    disagreeing = labelled.calls[0]
    _both_label(
        again.pk, owner, second, {**first_labels, disagreeing.pk: _other_label(disagreeing)}
    )
    close_task(actor=owner, task_id=again.pk)

    version = _cut(labelled, labelled.task_id, again.pk)

    assert version.item_count == 7
    excluded = version.provenance["excluded"]
    assert excluded["conflicting_labels"] == {"count": 1, "keys": [str(disagreeing.pk)]}
    assert excluded["duplicate"]["count"] == 7  # equal labels make one item each


def _other_label(call: Communication) -> str:
    """A label other than the one the first task gave the call."""
    first = (
        LabeledExample.objects.filter(communication=call).values_list("label", flat=True).first()
    )
    return D if first != D else INT


def test_a_review_example_of_an_annotated_call_and_changed_texts_are_left_out(
    labelled: Labelled,
) -> None:
    owner = labelled.owner
    annotated = labelled.calls[0]
    decision = process_communication(annotated.pk).decision
    assert decision is not None
    record_review(
        actor=owner,
        kind="override",
        decision_id=decision.pk,
        verdict="interested",
        label=INT,
        note="checked the recording again",
    )
    Communication.objects.filter(pk=labelled.calls[1].pk).update(text="Customer: an edited text")
    Communication.objects.filter(pk=labelled.calls[2].pk).update(text_sha256="0" * 64)

    version = _cut(labelled, reviews_from=timezone.now() - timedelta(hours=1))

    excluded = version.provenance["excluded"]
    assert excluded["duplicate"] == {"count": 1, "keys": [str(annotated.pk)]}
    assert excluded["text_changed"]["count"] == 2
    assert version.item_count == 6


def test_a_version_holds_at_most_its_cap(
    labelled: Labelled, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Counted before any example is loaded."""
    monkeypatch.setattr(versions, "MAX_VERSION_ITEMS", 7)
    monkeypatch.setattr(versions, "_chosen", mock.Mock(side_effect=AssertionError("loaded")))

    with pytest.raises(DatasetTooLargeError) as refused:
        _cut(labelled)

    assert (refused.value.code, refused.value.status) == ("dataset_too_large", 422)
    assert not DatasetVersion.objects.exists()


# ---- 4.3 follow-ups: an empty split, stranded items, the dry run ----------------------


def _registered_test_split(org: Organization, items: list[DatasetItem], *, name: str) -> None:
    """Another dataset of the organization whose version tests on these items' texts:
    what registering a test split over them elsewhere does to the next cut."""
    dataset = Dataset.objects.create(org=org, name=name, task="intent")
    rows = [
        FileItem(key=f"{name}-{n}", split="test", label=item.label, text_sha256=item.text_sha256)
        for n, item in enumerate(items)
    ]
    manifest = canonical_manifest(rule="", seed=None, items=rows)
    version = DatasetVersion.objects.create(
        dataset=dataset,
        version=0,
        source="annotation",
        manifest=manifest,
        manifest_sha256=manifest_sha256(manifest),
        content_sha256=content_sha256((i.key, i.text_sha256, i.label, i.split) for i in rows),
        item_count=len(rows),
    )
    for row in rows:
        DatasetItem.objects.create(
            version=version, key=row.key, split="test", label=row.label, text_sha256=row.text_sha256
        )


def test_a_cut_that_would_leave_a_split_empty_is_refused(
    owner: Membership, product: Product
) -> None:
    """Every text copies a line the baseline trained on, so every item is pinned to
    train: a version with no val and no test item measures nothing, and is refused."""
    texts = [f"Agent: Shall we go on? Customer: {line}" for line, _ in CLEAR_CORPUS[:4]]
    _, task_id, _ = _synthetic_task(owner, texts, first_phone=9876557000, name="clear")
    dataset = create_dataset(actor=owner, name="all-train")
    request = VersionRequest(task_ids=(task_id,))  # type: ignore[arg-type]

    with pytest.raises(DatasetSplitEmptyError) as refused:
        cut_version(actor=owner, dataset_id=dataset.pk, request=request)
    preview = preview_version(actor=owner, dataset_id=dataset.pk, request=request)

    assert [(f.field, f.message) for f in refused.value.fields] == [
        ("splits.val", "holds no item"),
        ("splits.test", "holds no item"),
    ]
    assert preview.counts["split"] == {"train": 4}
    assert preview.refusal == {
        "code": "dataset_split_empty",
        "title": DatasetSplitEmptyError.title,
        "detail": "The version would hold no item in val, test (train 4, val 0, test 0)",
        "fields": {"splits.val": "holds no item", "splits.test": "holds no item"},
    }
    assert not DatasetVersion.objects.filter(dataset=dataset).exists()


def test_items_stranded_by_a_registered_test_split_are_reported(labelled: Labelled) -> None:
    """Another dataset registers a test split over one call the first version trained
    on: the call can neither stay in train nor go to test, so the next version leaves it
    out and says so (one of eight, under a quarter)."""
    first = _cut(labelled)
    trained = DatasetItem.objects.filter(version=first, split="train").order_by("key")[0]
    _registered_test_split(labelled.owner.org, [trained], name="elsewhere")

    preview = preview_version(
        actor=labelled.owner,
        dataset_id=labelled.dataset.pk,
        request=VersionRequest(task_ids=(labelled.task_id,), seed=5),  # type: ignore[arg-type]
    )
    second = _cut(labelled)

    stranded = {"count": 1, "share": 0.125, "keys": [trained.key]}
    assert preview.stranded == stranded and preview.refusal is None
    assert second.provenance["stranded"] == stranded
    assert second.provenance["excluded"]["pin_conflict"] == {"count": 1, "keys": [trained.key]}
    assert first.provenance["stranded"] == {"count": 0, "share": 0.0, "keys": []}


def test_more_than_a_quarter_stranded_refuses_the_cut(labelled: Labelled) -> None:
    """Three of eight (more than a quarter) stranded: the version would no longer stand
    for its tasks, so the cut is refused, before the empty split the loss also makes,
    and the dry run lists what it would strand."""
    first = _cut(labelled)
    kept = list(DatasetItem.objects.filter(version=first).exclude(split="test").order_by("key"))
    _registered_test_split(labelled.owner.org, kept[:3], name="elsewhere")
    request = VersionRequest(task_ids=(labelled.task_id,), seed=5)  # type: ignore[arg-type]

    with pytest.raises(DatasetStrandedError) as refused:
        _cut(labelled)
    preview = preview_version(actor=labelled.owner, dataset_id=labelled.dataset.pk, request=request)

    assert refused.value.code == "dataset_stranded" and "3 of 8" in str(refused.value)
    assert DatasetVersion.objects.filter(dataset=labelled.dataset).count() == 1
    assert preview.stranded == {
        "count": 3,
        "share": 0.375,
        "keys": sorted(item.key for item in kept[:3]),
    }
    assert preview.refusal is not None and preview.refusal["code"] == "dataset_stranded"


def test_a_dry_run_writes_nothing_and_fixes_no_test_set(labelled: Labelled) -> None:
    """A preview shows the version a cut would write, and leaves nothing behind: no
    version, no item, no event, so no later cut is pinned by it."""
    request = VersionRequest(task_ids=(labelled.task_id,), seed=5)  # type: ignore[arg-type]

    preview = preview_version(actor=labelled.owner, dataset_id=labelled.dataset.pk, request=request)

    assert preview.item_count == 8 and preview.refusal is None
    assert preview.counts["split"] == {"test": 3, "train": 2, "val": 3}
    assert preview.leakage_report["passed"] is True
    assert not DatasetVersion.objects.filter(dataset=labelled.dataset).exists()
    assert not DatasetItem.objects.filter(version__dataset__org=labelled.owner.org).exists()
    assert not AuditEvent.objects.filter(action="dataset_version.created").exists()
    version = _cut(labelled)
    assert version.counts == preview.counts
