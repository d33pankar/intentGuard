"""An organization's datasets, and the versions cut from its annotations (ADR-0029).

`cut_version` follows five steps, in one transaction under the dataset's row lock,
taken after an advisory lock per organization: one organization's cuts take turns, so
each reads the splits the last one committed.

1. The items. The labelled examples of the chosen closed tasks, and, when a period is
   given, the organization's review and override examples written in it: they have
   one labeller each, and `provenance.labels` counts them apart. One item per
   communication: an annotation's example before a review's, the newest first; a
   communication two tasks labelled differently is left out (`conflicting_labels`).
   An example enters only when its consent is `granted` or its communication's origin
   stamp is `synthetic` (2.3's provenance, read from what ingest stamped, never from
   the organization's mutable flag), and only while its communication's text is
   stored and is still the text that was labelled. At most `MAX_VERSION_ITEMS`
   communications, counted before anything is loaded (422 `dataset_too_large`; a cut
   of 20,000 took about 36 s on a laptop, 20 s of it finding overlapping texts).
2. The splits (`domain.splits`). An item keeps the split the newest earlier version of
   the dataset holding it gave it; a text in any registered test split, or copying a
   baseline probe line, stays in test; one copying a line the baseline trained on stays
   in train; one another dataset of the organization trains or validates on stays out
   of test. The rest are dealt by a seeded shuffle stratified by scenario (by label
   where none). One effective customer (`customers.selectors.effective_ids`), one text and
   the texts that cover it both ways share a split; a text contained in another joins
   nothing (the leakage report lists such pairs in two splits). An unpinned item goes
   before any pinned one: a new item that would join items settled in two splits is
   left out (`bridge`). Where pinned items themselves disagree, earlier versions
   decide, then the most pinned items, ties to test; only the items pinned elsewhere
   are left out (`pin_conflict`), and nothing pinned changes split.
   Of new items that would join items settled in two splits, some are left out
   (`bridge`): each one joined to two splits, then those joined to the split fewer of
   them reach (sound, not always the fewest items).
3. The checks. The leakage checks (`domain.leakage`), stored as the version's
   `leakage_report`: a failed check refuses the version (422 `dataset_leakage`), naming
   item keys only; step 2 makes every check pass, so the refusal guards against a
   splitter bug. A version with no item in one of its three splits is refused (422
   `dataset_split_empty`): its texts may all be trained on elsewhere, and a version
   without a test split measures nothing. Items left out because their text is in a
   registered test split while an earlier version trained or validated on them are
   stranded: `provenance.stranded` reports them (count, share, keys), and more than a
   quarter of the version's items stranded refuses it (422 `dataset_stranded`). The leak
   happened when the earlier version trained on them and nothing undoes it (a new
   dataset is barred from testing what this one trains on), but a version that quietly
   loses a quarter of its items no longer stands for the tasks it was cut from: the
   researcher chooses tasks without them instead.
4. The manifest from `scoring.dataset_files.canonical_manifest`, the function a
   registered folder's manifest comes from, so an export registers with the same
   checksums; both checksums; `provenance` with the annotators, the agreement, and what
   was left out (`excluded`: per reason, the count and the first keys).
5. The version and its items, with `dataset_version.created` and the counts.

A `multichannel` dataset's version (4.9) is cut from the case-scoped examples of case
tasks by the same steps, a case where an intent version has a communication (no
review's: a period is refused): `services.case_versions` plans it, and this module
checks, previews and writes it.

`preview_version` runs steps 1 to 4 under the same locks and writes nothing: a dry run
shows the counts, what would be left out, what would be stranded and the leakage
report, with the refusal the cut would meet, without fixing the organization's test
set the way a trial version would.

An item's key is its communication's id and its `text_sha256` the hash of the text as
stored, which is what an export writes: for a communication stored masked, that is the
masked text's hash, while the example keeps the original's (ADR-0024).
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime

from django.db import IntegrityError, transaction

from intentguard.audit.services import record
from intentguard.core.db import transaction_lock, violated_constraint
from intentguard.core.errors import ConflictError, FieldError, InvalidInputError, NotFoundError
from intentguard.customers import selectors as customer_selectors
from intentguard.datasets import selectors
from intentguard.datasets.models import (
    AnnotationTask,
    Consent,
    Dataset,
    DatasetItem,
    DatasetTask,
    DatasetVersion,
    ExampleSource,
    LabeledExample,
    VersionSource,
)
from intentguard.datasets.services import case_versions
from intentguard.datasets.services.annotation import as_utc, stored_text
from intentguard.datasets.services.registry import check_name
from intentguard.datasets.services.version_parts import (
    CLEAR_LINES,
    MAX_VERSION_ITEMS,
    PROBE_LINES,
    Chosen,
    DatasetEmptyError,
    DatasetTooLargeError,
    Entry,
    Planned,
    empty_detail,
    excluded_record,
)
from intentguard.domain.agreement import Agreement, agreement
from intentguard.domain.annotation import ItemKind, TaskStatus
from intentguard.domain.audit import AuditAction
from intentguard.domain.auth import Permission
from intentguard.domain.cases import CASE_LABEL_RULE
from intentguard.domain.leakage import (
    NEAR_DUPLICATES,
    LeakageItem,
    LeakageReport,
    check_leakage,
)
from intentguard.domain.near_duplicates import copies_a_line, overlaps, tokens
from intentguard.domain.research import SPLITS, text_sha256
from intentguard.domain.splits import (
    PIN_CONFLICT,
    SPLIT_RULE,
    TEST,
    TRAIN,
    SplitCandidate,
    plan_splits,
)
from intentguard.orgs.context import audit_actor
from intentguard.orgs.models import DataOrigin, Membership, Organization
from intentguard.orgs.services import require
from intentguard.scoring.dataset_files import (
    FROZEN_LABEL_RULE,
    FileItem,
    canonical_manifest,
    content_sha256_of,
    manifest_sha256,
)
from intentguard.scoring.pipeline import prepare

DATASET_TAKEN = "uniq_dataset_owner_name"
LABEL_RULE_MAX_CHARS = 64
TASKS_PER_VERSION = 50
# Above this share of a version's items stranded (a registered test text an earlier
# version trained or validated on), the cut is refused (`DatasetStrandedError`).
MAX_STRANDED_SHARE = 0.25


class DatasetNameTakenError(ConflictError):
    code = "dataset_name_taken"
    title = "The organization already has a dataset with this name"


class TaskNotClosedError(ConflictError):
    code = "task_not_closed"
    title = "A version is cut from closed annotation tasks only"


class DatasetLeakageError(InvalidInputError):
    code = "dataset_leakage"
    title = "The version fails a leakage check"


class DatasetSplitEmptyError(InvalidInputError):
    code = "dataset_split_empty"
    title = "A version holds items in each of its three splits"


class DatasetStrandedError(InvalidInputError):
    code = "dataset_stranded"
    title = "Too many of the version's items are stranded by registered test splits"


def create_dataset(
    *,
    actor: Membership,
    name: str,
    task: str = DatasetTask.INTENT,
    label_rule: str = FROZEN_LABEL_RULE,
    case_label_rule: str = "",
    description: str = "",
) -> Dataset:
    """A dataset of the actor's organization: its versions are cut from annotations, an
    `intent` one's from communication tasks, a `multichannel` one's from case tasks
    labelled under its `case_label_rule` (`wts-case-rule-1` when left blank). 409
    `dataset_name_taken` when the organization has one by that name."""
    require(actor, Permission.RESEARCH_MANAGE)
    check_name(name)
    if task not in DatasetTask.values:
        problem = "intent or multichannel"
        raise InvalidInputError(problem, fields=[FieldError("task", problem)])
    if not label_rule.strip() or len(label_rule) > LABEL_RULE_MAX_CHARS:
        problem = f"1 to {LABEL_RULE_MAX_CHARS} characters"
        raise InvalidInputError(problem, fields=[FieldError("label_rule", problem)])
    case_label_rule = _case_label_rule(task, case_label_rule)
    try:
        with transaction.atomic():
            dataset = Dataset.objects.create(
                org=actor.org,
                name=name,
                task=task,
                label_rule=label_rule.strip(),
                case_label_rule=case_label_rule,
                description=stored_text(actor.org, description),
                created_by=actor.user,
            )
            record(
                org=actor.org,
                actor=audit_actor(actor),
                action=AuditAction.DATASET_CREATED,
                subject_type="dataset",
                subject_id=dataset.pk,
                subject_label=dataset.name,
                context={
                    "task": dataset.task,
                    "label_rule": dataset.label_rule,
                    "case_label_rule": dataset.case_label_rule or None,
                },
            )
    except IntegrityError as exc:
        if violated_constraint(exc) != DATASET_TAKEN:
            raise
        msg = f"The organization already has a dataset called {name}"
        raise DatasetNameTakenError(msg) from None
    return dataset


def _case_label_rule(task: str, case_label_rule: str) -> str:
    """A multichannel dataset's case label rule (`wts-case-rule-1` when left blank); an
    intent dataset has none."""
    rule = case_label_rule.strip()
    if task == DatasetTask.MULTICHANNEL:
        rule = rule or CASE_LABEL_RULE
    if len(rule) > LABEL_RULE_MAX_CHARS or (task == DatasetTask.INTENT and rule):
        problem = f"Blank for an intent dataset; at most {LABEL_RULE_MAX_CHARS} characters"
        raise InvalidInputError(problem, fields=[FieldError("case_label_rule", problem)])
    return rule


@dataclass(frozen=True, slots=True)
class VersionRequest:
    task_ids: tuple[uuid.UUID, ...] = ()
    reviews_from: datetime | None = None
    reviews_to: datetime | None = None
    seed: int = 0
    note: str = ""

    @property
    def takes_reviews(self) -> bool:
        return self.reviews_from is not None or self.reviews_to is not None


@dataclass(frozen=True, slots=True)
class _Draft:
    """An example on its way to becoming an item."""

    example: LabeledExample
    key: str
    text_sha256: str  # of the text as stored
    hashes: frozenset[str]  # that hash, and the original's when the text was masked
    tokens: frozenset[str]  # the scoped text's
    group: str
    pins: frozenset[str]  # what its text requires: test or train
    earlier: str  # the split an earlier version of the dataset gave it, or ""
    barred_from_test: bool  # another dataset of the organization trains on its text

    @property
    def stratum(self) -> str:
        return self.example.scenario or self.example.label


@dataclass(frozen=True, slots=True)
class VersionPreview:
    """What a cut would do (`preview_version`): the counts of the version it would
    write, what it would leave out and strand, its leakage report, and the refusal it
    would meet (None when it would be written)."""

    item_count: int
    counts: Mapping[str, object]
    excluded: Mapping[str, object]
    stranded: Mapping[str, object]
    leakage_report: Mapping[str, object]
    refusal: Mapping[str, object] | None  # code, title, detail and fields, or None


def cut_version(
    *, actor: Membership, dataset_id: uuid.UUID, request: VersionRequest
) -> DatasetVersion:
    """A new version of the organization's dataset; see the module docstring."""
    require(actor, Permission.RESEARCH_MANAGE)
    note = stored_text(actor.org, request.note)
    request = _checked(request)
    with transaction.atomic():
        planned = _plan(actor, dataset_id, request)
        if refusal := _refusal(planned):
            raise refusal
        version = _write(
            actor,
            planned.dataset,
            parent=selectors.newest_version(planned.dataset),
            planned=planned,
            request=request,
            note=note,
        )
    return selectors.version_or_404(actor.org, version.pk)


def preview_version(
    *, actor: Membership, dataset_id: uuid.UUID, request: VersionRequest
) -> VersionPreview:
    """A dry run of `cut_version`: the same steps under the same locks, nothing written.
    A request that cannot be cut at all is refused as the cut would refuse it; a plan
    the checks refuse comes back with its refusal."""
    require(actor, Permission.RESEARCH_MANAGE)
    request = _checked(request)
    with transaction.atomic():
        planned = _plan(actor, dataset_id, request)
        manifest = _manifest(planned, request)
        return VersionPreview(
            item_count=len(planned.entries),
            counts=manifest["counts"],  # type: ignore[arg-type]  # canonical_manifest's shape
            excluded=excluded_record(planned.chosen),
            stranded=planned.stranded_record,
            leakage_report=planned.report.as_json(),
            refusal=_refusal_record(_refusal(planned)),
        )


def _refusal_record(refusal: InvalidInputError | None) -> dict[str, object] | None:
    if refusal is None:
        return None
    return {
        "code": refusal.code,
        "title": refusal.title,
        "detail": refusal.detail or refusal.title,
        "fields": {problem.field: problem.message for problem in refusal.fields},
    }


def _manifest(planned: Planned, request: VersionRequest) -> dict[str, object]:
    return canonical_manifest(
        rule=planned.rule, seed=request.seed, items=planned.items(), task=planned.dataset.task
    )


def _plan(actor: Membership, dataset_id: uuid.UUID, request: VersionRequest) -> Planned:
    """Steps 1 to 3, inside the caller's transaction."""
    # One organization's cuts take turns, so each reads the splits the last one
    # committed: its registered test texts and the texts its datasets train on.
    transaction_lock(f"datasets.cut_version:{actor.org.pk}")
    dataset = _locked_dataset(actor.org, dataset_id)
    tasks = selectors.tasks_by_ids(actor.org, request.task_ids)
    _check_tasks(dataset, tasks)
    if dataset.task == DatasetTask.MULTICHANNEL:
        if request.takes_reviews:
            # A review judged a fused decision's inputs, not its window's texts.
            problem = "A multichannel version is cut from case tasks alone"
            raise InvalidInputError(problem, fields=[FieldError("reviews_from", problem)])
        return case_versions.plan_cases(actor.org, dataset, tasks, request)
    _check_size(actor.org, tasks, request)
    chosen = _chosen(actor.org, tasks, request)
    if not chosen.examples:
        raise DatasetEmptyError(empty_detail(chosen.counts))
    registered_tests = selectors.registered_test_hashes(actor.org)
    trained_elsewhere = selectors.trained_elsewhere_hashes(actor.org, dataset)
    drafts = _drafts(actor.org, chosen.examples, dataset, registered_tests, trained_elsewhere)
    found = overlaps({draft.key: draft.tokens for draft in drafts})
    plan = plan_splits(
        [
            SplitCandidate(
                d.key, d.stratum, d.group, d.hashes, d.pins, d.earlier, d.barred_from_test
            )
            for d in drafts
        ],
        seed=request.seed,
        near_pairs=found.near,
    )
    for key, reason in sorted(plan.excluded.items()):
        chosen.leave_out(reason, key)
    stranded = sorted(
        d.key
        for d in drafts
        if plan.excluded.get(d.key) == PIN_CONFLICT and not d.hashes.isdisjoint(registered_tests)
    )
    considered = len(drafts)
    drafts = [draft for draft in drafts if draft.key in plan.splits]
    if not drafts:
        raise DatasetEmptyError(empty_detail(chosen.counts))
    report = check_leakage(
        [LeakageItem(d.key, plan.splits[d.key], d.group, d.hashes, d.tokens) for d in drafts],
        near_pairs=found.near,
        contained_pairs=found.contained,
        registered_test_hashes=registered_tests,
        trained_elsewhere_hashes=trained_elsewhere,
        clear_lines=CLEAR_LINES,
        probe_lines=PROBE_LINES,
    )
    return Planned(
        dataset=dataset,
        chosen=chosen,
        entries=_entries(drafts, plan.splits),
        units={d.key: plan.splits[d.key] for d in drafts},
        examples=[d.example for d in drafts],
        report=report,
        stranded=stranded,
        considered=considered,
        rule=SPLIT_RULE,
    )


def _entries(drafts: Sequence[_Draft], splits: Mapping[str, str]) -> list[Entry]:
    """An intent version's items: one per example, keyed by its communication."""
    return [
        Entry(
            item=FileItem(
                key=d.key,
                split=splits[d.key],
                label=d.example.label,
                text_sha256=d.text_sha256,
                scenario=d.example.scenario,
                style=d.example.style,
                channel=d.example.communication.channel,
                group_key=d.group,
            ),
            communication_id=d.example.communication_id,
            example=d.example,
        )
        for d in drafts
    ]


def _refusal(planned: Planned) -> InvalidInputError | None:
    """The check a plan fails, if any: a leakage check, too many of its items stranded
    (which may also be what empties a split), or an empty split."""
    if not planned.report.passed:
        return _leakage_error(planned.report)
    stranded = planned.stranded_record
    if planned.considered and len(planned.stranded) / planned.considered > MAX_STRANDED_SHARE:
        return DatasetStrandedError(
            f"{stranded['count']} of {planned.considered} items are stranded: their texts "
            "are in a registered test split and an earlier version trained or validated on "
            f"them (more than {MAX_STRANDED_SHARE:.0%}); choose tasks without them (the dry "
            "run lists them)",
            fields=[FieldError("stranded", f"{stranded['count']} item(s)")],
        )
    held = Counter(planned.units.values())
    if empty := [split for split in SPLITS if not held[split]]:
        counts = ", ".join(f"{split} {held[split]}" for split in SPLITS)
        return DatasetSplitEmptyError(
            f"The version would hold no item in {', '.join(empty)} ({counts})",
            fields=[FieldError(f"splits.{split}", "holds no item") for split in empty],
        )
    return None


def _checked(request: VersionRequest) -> VersionRequest:
    """The request with its period in UTC (a time without an offset is read as UTC), or
    a 422 naming the fields at fault."""
    problems: list[FieldError] = []
    if len(set(request.task_ids)) > TASKS_PER_VERSION:
        problems.append(FieldError("task_ids", f"At most {TASKS_PER_VERSION} tasks"))
    start = as_utc(request.reviews_from, "reviews_from")
    end = as_utc(request.reviews_to, "reviews_to")
    if start is not None and end is not None and start >= end:
        problems.append(FieldError("reviews_to", "The period must end after it starts"))
    if problems:
        raise InvalidInputError("The version request is incomplete", fields=problems)
    return replace(request, reviews_from=start, reviews_to=end)


def _locked_dataset(org: Organization, dataset_id: uuid.UUID) -> Dataset:
    """The organization's dataset, FOR NO KEY UPDATE, so that two cuts take turns and
    number their versions one after the other; the project's take no API write."""
    dataset = (
        Dataset.objects.owned_by(org).select_for_update(no_key=True).filter(pk=dataset_id).first()
    )
    if dataset is None:
        raise NotFoundError("Dataset not found")
    return dataset


def _check_tasks(dataset: Dataset, tasks: Sequence[AnnotationTask]) -> None:
    """Closed tasks of the dataset's kind under its rule: an intent dataset's are
    communication tasks under its label rule, a multichannel one's case tasks under its
    case label rule."""
    if open_tasks := [task for task in tasks if task.status != TaskStatus.CLOSED]:
        msg = f"Close the task(s) first: {', '.join(str(task.pk) for task in open_tasks)}"
        raise TaskNotClosedError(msg)
    multichannel = dataset.task == DatasetTask.MULTICHANNEL
    kind = ItemKind.CASE if multichannel else ItemKind.COMMUNICATION
    if other_kind := [task for task in tasks if task.kind != kind]:
        problem = f"Each task must hold {kind} items: the dataset is {dataset.task}"
        msg = f"{len(other_kind)} task(s) hold items of another kind"
        raise InvalidInputError(msg, fields=[FieldError("task_ids", problem)])
    rule = dataset.case_label_rule if multichannel else dataset.label_rule
    if other_rule := [task for task in tasks if task.label_rule != rule]:
        problem = f"Each task must label under the dataset's rule, {rule}"
        msg = f"{len(other_rule)} task(s) label under another rule"
        raise InvalidInputError(msg, fields=[FieldError("task_ids", problem)])


def _check_size(
    org: Organization, tasks: Sequence[AnnotationTask], request: VersionRequest
) -> None:
    """At most `MAX_VERSION_ITEMS` communications, counted before anything is loaded."""
    count = selectors.candidate_count(
        org,
        [task.pk for task in tasks],
        reviews=request.takes_reviews,
        start=request.reviews_from,
        end=request.reviews_to,
    )
    if count > MAX_VERSION_ITEMS:
        msg = (
            f"The tasks and period hold {count:,} communications; "
            f"a version holds at most {MAX_VERSION_ITEMS:,}"
        )
        raise DatasetTooLargeError(msg)


def _chosen(org: Organization, tasks: Sequence[AnnotationTask], request: VersionRequest) -> Chosen:
    """Step 1: one example per communication, then the consent and text rules."""
    chosen = Chosen()
    by_communication: dict[uuid.UUID, list[LabeledExample]] = {}
    for example in selectors.annotation_examples(org, [task.pk for task in tasks]):
        by_communication.setdefault(example.communication_id, []).append(example)
    picked: dict[uuid.UUID, LabeledExample] = {}
    for communication_id, examples in by_communication.items():
        key = str(communication_id)
        if len({example.label for example in examples}) > 1:
            chosen.leave_out("conflicting_labels", key)
            continue
        picked[communication_id] = examples[0]  # the newest
        for _ in examples[1:]:
            chosen.leave_out("duplicate", key)
    if request.takes_reviews:
        reviewed = selectors.review_examples(
            org, start=request.reviews_from, end=request.reviews_to
        )
        for example in reviewed:
            if example.communication_id in picked or example.communication_id in by_communication:
                chosen.leave_out("duplicate", str(example.communication_id))
                continue
            picked[example.communication_id] = example
    for example in picked.values():
        if reason := _exclusion(example):
            chosen.leave_out(reason, str(example.communication_id))
        else:
            chosen.examples.append(example)
    return chosen


def _exclusion(example: LabeledExample) -> str:
    """Why the example may not enter a version, or "" when it may. Its origin is the
    communication's stamp: the organization's flag may have changed since ingest."""
    communication = example.communication
    if example.consent != Consent.GRANTED and communication.origin != DataOrigin.SYNTHETIC:
        return "no_consent"
    if communication.text is None:
        return "text_purged"
    if example.text_sha256 != communication.text_sha256:
        return "text_changed"
    if not communication.masked and text_sha256(communication.text) != example.text_sha256:
        return "text_changed"
    return ""


def _drafts(
    org: Organization,
    examples: Sequence[LabeledExample],
    dataset: Dataset,
    registered_tests: set[str],
    trained_elsewhere: set[str],
) -> list[_Draft]:
    """Each example as an item to split, with its pins: the split the newest earlier
    version of the dataset holding it gave it; test when its text is in a registered
    test split or copies a baseline probe line; train when it copies a line the
    baseline trained on. It is barred from test when another dataset of the
    organization trains or validates on its text."""
    effective = customer_selectors.effective_ids(
        org, {example.communication.customer_id for example in examples}
    )
    history = selectors.history_splits(dataset)
    drafts: list[_Draft] = []
    for example in examples:
        communication = example.communication
        text = communication.text or ""
        stored_hash = text_sha256(text)
        key = str(communication.pk)
        hashes = frozenset({stored_hash, communication.text_sha256})
        words = tokens(prepare(text).scoped)
        pins = set()
        if not hashes.isdisjoint(registered_tests) or copies_a_line(words, PROBE_LINES):
            pins.add(TEST)
        if copies_a_line(words, CLEAR_LINES):
            pins.add(TRAIN)
        drafts.append(
            _Draft(
                example=example,
                key=key,
                text_sha256=stored_hash,
                hashes=hashes,
                tokens=words,
                group=f"customer:{effective[communication.customer_id]}",
                pins=frozenset(pins),
                earlier=history.get(key, ""),
                barred_from_test=not hashes.isdisjoint(trained_elsewhere),
            )
        )
    return sorted(drafts, key=lambda draft: draft.key)


LEAKAGE_SHOWN = 20  # keys or pairs a refusal names per check


def _leakage_error(report: LeakageReport) -> DatasetLeakageError:
    fields = []
    for check in report.failed:
        if check.name == NEAR_DUPLICATES:
            named = [f"{a} ~ {b}" for a, b in check.pairs[:LEAKAGE_SHOWN]]
            what, count = "pair(s)", len(check.pairs)
        else:
            named, what, count = list(check.keys[:LEAKAGE_SHOWN]), "item(s)", len(check.keys)
        more = " and more" if count > LEAKAGE_SHOWN else ""
        fields.append(
            FieldError(f"leakage.{check.name}", f"{count} {what}: {', '.join(named)}{more}")
        )
    names = ", ".join(check.name for check in report.failed)
    return DatasetLeakageError(f"The version fails these leakage checks: {names}", fields=fields)


def _agreement_record(result: Agreement) -> dict[str, object]:
    """The agreement figures, with each annotator named by the order they first appear
    (`annotator-1`, ...): a version's provenance, which an export carries into the
    repository, names no member."""
    names: dict[str, str] = {}
    for pair in result.kappa:
        for annotator in pair.annotators:
            names.setdefault(annotator, f"annotator-{len(names) + 1}")
    return {
        "items": result.items,
        "annotators": result.annotators,
        "raw": {"value": result.raw.value, "n": result.raw.n},
        "kappa": [
            {
                "annotators": [names[a] for a in pair.annotators],
                "value": pair.value,
                "n": pair.n,
                "observed": pair.observed,
                "expected": pair.expected,
            }
            for pair in result.kappa
        ],
        "alpha": {"value": result.alpha.value, "n": result.alpha.n},
        "confusion": {
            "labels": list(result.confusion.labels),
            "matrix": [list(row) for row in result.confusion.matrix],
            "n": result.confusion.n,
        },
    }


def _provenance(
    planned: Planned, tasks: Sequence[uuid.UUID], request: VersionRequest
) -> dict[str, object]:
    examples, chosen = planned.examples, planned.chosen
    item_ids = [e.annotation_item_id for e in examples if e.annotation_item_id is not None]
    result = agreement(selectors.readings_of(item_ids))
    labels: Counter[str] = Counter(
        f"annotation_{e.agreement}" if e.source == ExampleSource.ANNOTATION else e.source
        for e in examples
    )
    return {
        "texts": {
            "origin": dict(sorted(Counter(e.communication.origin for e in examples).items()))
        },
        "labels": dict(sorted(labels.items())),
        "annotators": result.annotators,
        "adjudicators": selectors.adjudicator_count(item_ids),
        "tasks": [str(task_id) for task_id in tasks],
        "reviews": (
            {
                "from": request.reviews_from.isoformat() if request.reviews_from else None,
                "to": request.reviews_to.isoformat() if request.reviews_to else None,
            }
            if request.takes_reviews
            else None
        ),
        "excluded": excluded_record(chosen),
        "stranded": planned.stranded_record,
        "agreement": _agreement_record(result),
        **planned.extra,
    }


def _write(
    actor: Membership,
    dataset: Dataset,
    *,
    parent: DatasetVersion | None,
    planned: Planned,
    request: VersionRequest,
    note: str,
) -> DatasetVersion:
    """Steps 4 and 5: the manifest and checksums, the rows, and the event."""
    chosen, report = planned.chosen, planned.report
    items = planned.items()
    manifest = _manifest(planned, request)
    task_ids = sorted(set(request.task_ids), key=str)
    provenance = _provenance(planned, task_ids, request)
    version = DatasetVersion.objects.create(
        dataset=dataset,
        version=selectors.next_version_number(dataset),
        source=VersionSource.ANNOTATION,
        manifest=manifest,
        manifest_sha256=manifest_sha256(manifest),
        content_sha256=content_sha256_of(items, task=dataset.task),
        item_count=len(items),
        provisional=False,  # people labelled every item: annotators or reviewers
        provenance=provenance,
        leakage_report=report.as_json(),
        parent=parent,
        created_by=actor.user,
        note=note,
    )
    DatasetItem.objects.bulk_create(
        DatasetItem(
            version=version,
            key=entry.item.key,
            split=entry.item.split,
            label=entry.item.label,
            scenario=entry.item.scenario,
            style=entry.item.style,
            channel=entry.item.channel,
            case_key=entry.item.case_key,
            case_label=entry.item.case_label,
            order=entry.item.order,
            group_key=entry.item.group_key,
            text_sha256=entry.item.text_sha256,
            communication_id=entry.communication_id,
            example=entry.example,
        )
        for entry in planned.entries
    )
    record(
        org=actor.org,
        actor=audit_actor(actor),
        action=AuditAction.DATASET_VERSION_CREATED,
        subject_type="dataset_version",
        subject_id=version.pk,
        subject_label=f"{dataset.name} v{version.version}",
        context={
            "dataset_id": str(dataset.pk),
            "version": version.version,
            "parent_id": str(parent.pk) if parent is not None else None,
            "task": dataset.task,
            "item_count": version.item_count,
            "counts": manifest["counts"],
            "labels": provenance["labels"],
            "excluded": dict(sorted(chosen.counts.items())),
            "tasks": provenance["tasks"],
            "content_sha256": version.content_sha256,
            "leakage_checks": len(report.checks),
        },
    )
    return version
