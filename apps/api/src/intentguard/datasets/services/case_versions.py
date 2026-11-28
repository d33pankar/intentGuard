"""A `multichannel` version's cut (slice 4.9, ADR-0029's addendum): steps 1 to 3 of
`services.versions` with a case where an intent version has a communication.

1. The cases. The case-scoped examples the items of the chosen closed case tasks
   wrote: a review of a fused decision judged the decision's inputs, not the window's
   texts, so it takes no part (ADR-0029's addendum). One example per case key, the
   newest first; a case two tasks labelled differently is left out
   (`conflicting_labels`). A case's texts are its window's communications of its
   customer's merge group as they stand at the cut (`selectors.case_texts`). A case is
   left out when it holds more than `CASE_MAX_TEXTS` (`case_too_large`), its consent is
   missing (`no_consent`: neither granted nor every text stamped synthetic), a text was
   purged (`text_purged`), it is not what was read (`case_changed`: its readings'
   `texts_digest`s differ from each other or from its texts now), or it shares a
   communication with a case already taken (`overlapping_case`: two rolling windows of
   one pair). At most `MAX_VERSION_CASES` cases, counted before anything is loaded, and
   `MAX_VERSION_ITEMS` texts (422 `dataset_too_large`).
2. A text's own label is the one its communication-scoped examples give: an
   annotation's under the dataset's label rule first (two tasks that disagree leave it
   blank), else the newest review's or override's; each only with consent or a
   synthetic origin and while the text is the one labelled. Otherwise it is blank, and
   `provenance.text_labels` counts it.
3. The splits are by case: each case is one candidate of `domain.splits.plan_splits`,
   with its customer as its group (one effective customer's cases share a split), its
   texts' hashes (cases sharing a text share a split), every pin its texts carry, and
   the splits earlier versions gave its texts; two cases whose texts cover each other
   both ways join. Every 4.1 rule (pins, bridges, the advisory lock, stranded and empty
   refusals) applies to cases. The leakage checks run over the texts, each in its case's
   split, so a case never straddles and every text-level check holds.

Every text of the version is an item (`datasets_datasetitem`, one per text, carrying the
case's key, label and the text's order), as the export layout has one line per text.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from intentguard.communications.models import Communication
from intentguard.datasets import selectors
from intentguard.datasets.models import (
    AnnotationTask,
    Consent,
    Dataset,
    ExampleSource,
    LabeledExample,
)
from intentguard.datasets.selectors import CaseTexts
from intentguard.datasets.services.version_parts import (
    CLEAR_LINES,
    MAX_VERSION_ITEMS,
    PROBE_LINES,
    Chosen,
    DatasetEmptyError,
    DatasetTooLargeError,
    Entry,
    Planned,
    consent_exclusion,
    empty_detail,
    is_synthetic,
)
from intentguard.domain.annotation import ExampleScope
from intentguard.domain.cases import CASE_SPLIT_RULE
from intentguard.domain.leakage import KEYS_SHOWN, LeakageItem, LeakageReport, check_leakage
from intentguard.domain.near_duplicates import Overlaps, copies_a_line, overlaps, tokens
from intentguard.domain.research import text_sha256
from intentguard.domain.splits import (
    PIN_CONFLICT,
    TEST,
    TRAIN,
    SplitCandidate,
    SplitPlan,
    plan_splits,
)
from intentguard.orgs.models import Organization
from intentguard.scoring.dataset_files import FileItem
from intentguard.scoring.pipeline import prepare

MAX_VERSION_CASES = 2_000


class _Request(Protocol):
    """What the cut reads of `services.versions.VersionRequest`."""

    @property
    def seed(self) -> int: ...


@dataclass(frozen=True, slots=True)
class _Case:
    """A case example and the case's texts as they stand."""

    example: LabeledExample
    key: str
    texts: CaseTexts


@dataclass(frozen=True, slots=True)
class _Text:
    communication: Communication
    key: str
    order: int
    text_sha256: str  # of the text as stored
    hashes: frozenset[str]  # that hash, and the original's when the text was masked
    tokens: frozenset[str]
    pins: frozenset[str]
    earlier: str
    barred_from_test: bool
    label: str  # its own label, or blank
    label_source: str  # where it came from (`annotation_unanimous`, `review`, ...), or blank


@dataclass(frozen=True, slots=True)
class _CaseDraft:
    case: _Case
    texts: tuple[_Text, ...]
    group: str

    @property
    def key(self) -> str:
        return self.case.key

    @property
    def example(self) -> LabeledExample:
        return self.case.example

    def candidate(self) -> SplitCandidate:
        """The case as one candidate: every pin of its texts, and the splits earlier
        versions gave them (two of them conflict, and leave the case out)."""
        earlier = sorted({text.earlier for text in self.texts if text.earlier})
        pins = frozenset().union(*(text.pins for text in self.texts)) | set(earlier[1:])
        return SplitCandidate(
            key=self.key,
            stratum=self.example.scenario or self.example.label,
            group=self.group,
            hashes=frozenset().union(*(text.hashes for text in self.texts)),
            pins=frozenset(pins),
            earlier=earlier[0] if earlier else "",
            barred_from_test=any(text.barred_from_test for text in self.texts),
        )


def plan_cases(
    org: Organization,
    dataset: Dataset,
    tasks: Sequence[AnnotationTask],
    request: _Request,
) -> Planned:
    """Steps 1 to 3 of a multichannel cut, inside `versions`' transaction and locks."""
    _check_size(org, tasks)
    chosen, cases = _chosen(org, tasks)
    if not cases:
        raise DatasetEmptyError(empty_detail(chosen.counts))
    if (texts := sum(len(case.texts.communications) for case in cases)) > MAX_VERSION_ITEMS:
        msg = f"The cases hold {texts:,} texts; a version holds at most {MAX_VERSION_ITEMS:,}"
        raise DatasetTooLargeError(msg)
    registered_tests = selectors.registered_test_hashes(org)
    trained_elsewhere = selectors.trained_elsewhere_hashes(org, dataset)
    labels = _text_labels(org, dataset, cases)
    history = selectors.history_splits(dataset)
    drafts = [_draft(case, history, labels, registered_tests, trained_elsewhere) for case in cases]
    found = overlaps({text.key: text.tokens for draft in drafts for text in draft.texts})
    plan = _split(drafts, found, seed=request.seed)
    for key, reason in sorted(plan.excluded.items()):
        chosen.leave_out(reason, key)
    kept = [draft for draft in drafts if draft.key in plan.splits]
    if not kept:
        raise DatasetEmptyError(empty_detail(chosen.counts))
    return Planned(
        dataset=dataset,
        chosen=chosen,
        entries=_entries(kept, plan.splits),
        units={draft.key: plan.splits[draft.key] for draft in kept},
        examples=[draft.example for draft in kept],
        report=_leakage(kept, plan, found, registered_tests, trained_elsewhere),
        stranded=_stranded(drafts, plan, registered_tests),
        considered=len(drafts),
        rule=CASE_SPLIT_RULE,
        extra=_provenance(kept, labels),
    )


def _split(drafts: Sequence[_CaseDraft], found: Overlaps, *, seed: int) -> SplitPlan:
    """Step 3: each case one candidate; two cases whose texts cover each other join."""
    case_of = {text.key: draft.key for draft in drafts for text in draft.texts}
    joined = sorted(
        {
            (min(case_of[a], case_of[b]), max(case_of[a], case_of[b]))
            for a, b in found.near
            if case_of[a] != case_of[b]
        }
    )
    return plan_splits([draft.candidate() for draft in drafts], seed=seed, near_pairs=joined)


def _stranded(
    drafts: Sequence[_CaseDraft], plan: SplitPlan, registered_tests: set[str]
) -> list[str]:
    """The cases left out because a text is in a registered test split while an earlier
    version trained or validated on it."""
    return sorted(
        draft.key
        for draft in drafts
        if plan.excluded.get(draft.key) == PIN_CONFLICT
        and any(not text.hashes.isdisjoint(registered_tests) for text in draft.texts)
    )


def _leakage(
    kept: Sequence[_CaseDraft],
    plan: SplitPlan,
    found: Overlaps,
    registered_tests: set[str],
    trained_elsewhere: set[str],
) -> LeakageReport:
    """The leakage checks over the texts, each in its case's split."""
    return check_leakage(
        [
            LeakageItem(text.key, plan.splits[draft.key], draft.group, text.hashes, text.tokens)
            for draft in kept
            for text in draft.texts
        ],
        near_pairs=found.near,
        contained_pairs=found.contained,
        registered_test_hashes=registered_tests,
        trained_elsewhere_hashes=trained_elsewhere,
        clear_lines=CLEAR_LINES,
        probe_lines=PROBE_LINES,
    )


def _check_size(org: Organization, tasks: Sequence[AnnotationTask]) -> None:
    """At most `MAX_VERSION_CASES` cases, counted before anything is loaded."""
    count = selectors.case_candidate_count(org, [task.pk for task in tasks])
    if count > MAX_VERSION_CASES:
        msg = f"The tasks hold {count:,} cases; a version holds at most {MAX_VERSION_CASES:,}"
        raise DatasetTooLargeError(msg)


def _chosen(org: Organization, tasks: Sequence[AnnotationTask]) -> tuple[Chosen, list[_Case]]:
    """Step 1: one example per case, then the case's own rules, in case key order."""
    chosen = Chosen()
    by_case: dict[str, list[LabeledExample]] = {}
    examples = selectors.annotation_examples(
        org, [task.pk for task in tasks], scope=ExampleScope.CASE
    )
    for example in examples:
        by_case.setdefault(example.case_key, []).append(example)
    picked: dict[str, LabeledExample] = {}
    for key, labelled in by_case.items():
        if len({example.label for example in labelled}) > 1:
            chosen.leave_out("conflicting_labels", key)
            continue
        picked[key] = labelled[0]  # the newest
        for _ in labelled[1:]:
            chosen.leave_out("duplicate", key)
    read = selectors.reading_digests(
        [e.annotation_item_id for e in picked.values() if e.annotation_item_id is not None]
    )
    cases: list[_Case] = []
    used: set[uuid.UUID] = set()
    for key, example in sorted(picked.items()):
        item = example.annotation_item
        if item is None:  # the examples of case tasks name their items
            continue
        texts = selectors.case_texts(item, org=org)
        if reason := _exclusion(example, texts, used, read=read.get(item.pk, frozenset())):
            chosen.leave_out(reason, key)
            continue
        used.update(c.pk for c in texts.communications)
        cases.append(_Case(example=example, key=key, texts=texts))
    return chosen, cases


def _exclusion(
    example: LabeledExample,
    texts: CaseTexts,
    used: Collection[uuid.UUID],
    *,
    read: frozenset[str],
) -> str:
    """Why the case may not enter the version, or "" when it may: the first of the
    rules, in order, that it breaks. It changed when its readings saw other texts than
    each other or than it holds now (`read`: the digests its annotations and its
    adjudication recorded)."""
    communications = texts.communications
    synthetic = all(is_synthetic(c.origin) for c in communications)
    rules = (
        ("case_too_large", texts.too_large),
        (consent_exclusion(example, synthetic=synthetic), True),
        ("text_purged", not texts.has_text),
        ("case_changed", read != {texts.digest}),
        ("overlapping_case", any(c.pk in used for c in communications)),
    )
    return next((reason for reason, broken in rules if reason and broken), "")


@dataclass(frozen=True, slots=True)
class _TextLabels:
    labels: dict[uuid.UUID, tuple[str, str]]  # each text's own label and its source
    conflicting: frozenset[uuid.UUID]  # texts two tasks labelled differently


def _text_labels(org: Organization, dataset: Dataset, cases: Sequence[_Case]) -> _TextLabels:
    """Step 2: each text's own label from its communication-scoped examples."""
    ids = [c.pk for case in cases for c in case.texts.communications]
    found = selectors.text_examples(org, ids, label_rule=dataset.label_rule)
    labels: dict[uuid.UUID, tuple[str, str]] = {}
    conflicting: set[uuid.UUID] = set()
    for communication_id in ids:
        usable = [e for e in found.get(communication_id, []) if _usable(e)]
        annotated = [e for e in usable if e.source == ExampleSource.ANNOTATION]
        if len({e.label for e in annotated}) > 1:
            conflicting.add(communication_id)
            continue
        chosen = annotated[0] if annotated else (usable[0] if usable else None)
        if chosen is not None:
            source = (
                f"annotation_{chosen.agreement}"
                if chosen.source == ExampleSource.ANNOTATION
                else chosen.source
            )
            labels[communication_id] = (chosen.label, source)
    return _TextLabels(labels, frozenset(conflicting))


def _usable(example: LabeledExample) -> bool:
    """A text's example gives its label only with consent or a synthetic origin, and
    while the text is the one labelled."""
    communication = example.communication
    if example.consent != Consent.GRANTED and not is_synthetic(communication.origin):
        return False
    return example.text_sha256 == communication.text_sha256


def _draft(
    case: _Case,
    history: dict[str, str],
    labels: _TextLabels,
    registered_tests: set[str],
    trained_elsewhere: set[str],
) -> _CaseDraft:
    """The case's texts with their pins, as `versions._drafts` pins an intent item."""
    texts = []
    for order, communication in enumerate(case.texts.communications, start=1):
        text = communication.text or ""
        stored_hash = text_sha256(text)
        hashes = frozenset({stored_hash, communication.text_sha256})
        words = tokens(prepare(text).scoped)
        pins = set()
        if not hashes.isdisjoint(registered_tests) or copies_a_line(words, PROBE_LINES):
            pins.add(TEST)
        if copies_a_line(words, CLEAR_LINES):
            pins.add(TRAIN)
        key = str(communication.pk)
        label, source = labels.labels.get(communication.pk, ("", ""))
        texts.append(
            _Text(
                communication=communication,
                key=key,
                order=order,
                text_sha256=stored_hash,
                hashes=hashes,
                tokens=words,
                pins=frozenset(pins),
                earlier=history.get(key, ""),
                barred_from_test=not hashes.isdisjoint(trained_elsewhere),
                label=label,
                label_source=source,
            )
        )
    return _CaseDraft(
        case=case, texts=tuple(texts), group=f"customer:{case.texts.group.effective_id}"
    )


def _entries(kept: Sequence[_CaseDraft], split_of: Mapping[str, str]) -> list[Entry]:
    """One item per text, carrying its case's key, label and scenario and its order."""
    entries = [
        Entry(
            item=FileItem(
                key=text.key,
                split=split_of[draft.key],
                label=text.label,
                text_sha256=text.text_sha256,
                scenario=draft.example.scenario,
                channel=text.communication.channel,
                case_key=draft.key,
                group_key=draft.group,
                case_label=draft.example.label,
                order=text.order,
            ),
            communication_id=text.communication.pk,
            example=draft.example,
        )
        for draft in kept
        for text in draft.texts
    ]
    return sorted(entries, key=lambda entry: entry.item.key)


def _provenance(kept: Sequence[_CaseDraft], labels: _TextLabels) -> dict[str, object]:
    """What a multichannel version adds to its provenance: its cases, its texts'
    origins, and where its texts' own labels came from, with those that have none
    (`unlabelled`, of which `conflicting` two tasks labelled differently)."""
    texts = [text for draft in kept for text in draft.texts]
    unlabelled = sorted(text.key for text in texts if not text.label)
    conflicting = sorted(text.key for text in texts if text.communication.pk in labels.conflicting)
    return {
        "cases": len(kept),
        "texts": {
            "origin": dict(sorted(Counter(t.communication.origin for t in texts).items())),
            "count": len(texts),
        },
        "text_labels": {
            "labelled": len(texts) - len(unlabelled),
            "sources": dict(sorted(Counter(t.label_source for t in texts if t.label).items())),
            "unlabelled": {"count": len(unlabelled), "keys": unlabelled[:KEYS_SHOWN]},
            "conflicting": {"count": len(conflicting), "keys": conflicting[:KEYS_SHOWN]},
        },
    }
