# ADR-0029: Annotation and agreement

Status: accepted · Date: 2026-11-21

## Context
Phase 4 cites numbers for three hypotheses, and EC1 and EC4 ask that a citable number
stand on data people labelled, with their agreement reported (`11-phase-4-plan.md`,
slice 4.1). Slice 4.0 gave the project a registry of dataset versions (ADR-0028), but
the only way into it was a folder of the repository. Phase 2's labelled examples
(ADR-0019) come from one reviewer each, seeing the model's output, so they measure
neither agreement nor an unprimed reading. The plan asks for two people to label the
same communication without seeing each other's label or the model's, for the tool to
report how often they agree, for a third look to settle a disagreement, and for a
frozen selection of the results to become a dataset version with a manifest, a
checksum and a leakage report.

## Decision
- **Tasks and items.** An annotation task (`datasets_annotationtask`, mutable, the
  organization's) holds a seeded sample of at most 5,000 of the organization's
  communications that still hold their text, chosen by campaign, event-time period,
  channel and "in no other task". The sample is the first `sample_size` in the order of
  MD5 over `"<seed>:<communication id>"`, so the same seed draws the same items, and the
  items (`datasets_annotationitem`, mutable) keep that random order as their positions.
  Creating a task takes a transaction-level advisory lock per organization, so two
  creations asking for "in no other task" take turns. A period's ends, here and for a
  version's review examples, are read in UTC, and a time without an offset as UTC, as
  the exports read theirs: a naive and an aware end always compare.
- **Two readings, blind.** An item takes two annotations (`datasets_annotation`,
  append-only, unique per item and annotator), from two people with
  `datasets.annotate` (owners, admins, reviewers, researchers; no API key). The rules are
  pure (`domain/annotation.py`):
  - two equal labels make the item `agreed` and write one labelled example (source
    `annotation`, agreement `unanimous`); two different labels make it `disputed`;
  - a `research.manage` holder, the two annotators included (question 5), adjudicates a
    disputed item (`datasets_adjudication`, append-only, one per item): the item becomes
    `adjudicated` and the example is written with agreement `adjudicated`;
  - a scenario or a style the two annotators disagree on stays blank unless the
    adjudicator sets it;
  - a third annotation is refused (409 `item_complete`), as are a second from one
    person (`already_annotated`), any on a closed task (`task_closed`) and any on an
    item whose text was purged (`item_unavailable`).
- **The blind rule.** Until an item has two annotations nobody is shown another
  person's label: the item view (`annotation_items_get`, `annotation_items_next`) gives
  the text and the caller's own annotation, the list (`annotation_items_list`) shows
  annotations only from two on, and `annotation.recorded` carries no label (owners and
  admins read the trail while they may be annotating the same item). From two on, a
  `research.manage` holder sees both, to adjudicate. The annotate view never carries the
  model's label, score or evidence, nor the communication's metadata (where the demo
  keeps a seeded `expected`): its payload holds the text, the channel and the time, and
  no annotation payload carries the communication's id, which would lead to
  `communications_get` and the model's output.
- **The example's provenance.** An annotation's example names its item (a partial
  unique index: one example per item), the scenario, the style and the agreement; its
  annotator is the person whose write completed it (the second annotator, or the
  adjudicator). Its consent is the organization's when it is written; its origin, like
  every example's from 4.1, is the communication's own stamp (below). It keeps the
  model's latest assessment of the communication for agreement studies,
  which no annotator is shown. `datasets_labeledexample` gains these columns, and
  `scope` (`communication`, or `case` from 4.7) and `case_key`, through `ADD COLUMN ...
  DEFAULT`: Postgres writes no row version for it, so the append-only trigger never
  fires and every existing row reads `communication`.
- **Locks.** An annotation or an adjudication locks its item's communication (`FOR NO
  KEY UPDATE`), then the item, under which it counts the annotations; it takes no lock
  on the task, and reads the task's status after the item's lock. A close locks the
  task, then every item in the order of their ids, so it waits for the annotations in
  flight, and an annotation that waited for a close reads the task closed. The purge
  locks communications (skipping a locked one, `SKIP LOCKED`, which it takes on its
  next run) and then, through its receiver, the items it changes in id order, as a
  close does. No two writes wait for each other in a circle, and annotators work on
  different items side by side: nothing serializes a task.
- **Purged text.** The retention purge sends `communications.services.text_purged`
  inside each batch's transaction, with `send_robust`; the datasets slice makes the
  open and disputed items of those communications `unavailable`. Receivers connect
  through `communications.services.connect_purge_receiver`, which runs each in a
  savepoint of its own: a receiver that fails, a database error included, takes back
  its own writes alone, and the receivers after it run on a sound transaction. The
  purge holds one more savepoint around them all as a backstop: when a receiver
  connected any other way fails, it may have left the transaction aborted or half
  written, so the purge rolls that savepoint back, with every receiver's writes.
  Either way the purge goes on, and logs each failure by the receiver's name and the
  exception's type (Django's own line about it is cut to the same by
  `config.logging.RobustSignalFailures`; a message may repeat a row's values). A close makes unavailable anything missed, then refuses while an item
  is disputed (409 `task_has_disputes`), and an annotation finds the text gone itself.
  An agreed or adjudicated item keeps its state and example: the reading happened, and a
  version leaves the item out because its text is gone.
- **Agreement** (`domain/agreement.py`, pure Python with fractions; the API may not
  import scikit-learn). Over every item of the task that holds two annotations, whatever
  its state, so a purge never moves a figure (an unavailable item that was disputed
  still counts its disagreement): raw agreement; Cohen's kappa for each pair of annotators over the items both labelled,
  equal to scikit-learn's `cohen_kappa_score`; Krippendorff's alpha for nominal labels;
  and the confusion of the first annotation's label against the second's. Each figure
  carries its `n`. A figure is null where it is undefined: without items; kappa when the
  agreement expected by chance is 1 (both gave one same label to every item); alpha when
  every reading gives one label. `annotation_tasks_list` counts the paired and agreeing
  items from their annotations, so its raw agreement equals the full computation's.
- **Cutting a version** (`datasets.services.versions.cut_version`, `research.manage`,
  the organization's own datasets only), in one transaction under the dataset's row
  lock, after a transaction-level advisory lock per organization
  (`core.db.transaction_lock`): one organization's cuts take turns, so each reads the
  splits the last one committed (a cut of 20,000 items holds it for its whole length;
  ingestion and other writes never take it):
  1. The items: the labelled examples of the chosen closed tasks, and the organization's
     review and override examples of a period when one is given (one labeller each,
     counted apart in `provenance.labels`). At most 20,000 communications
     (`MAX_VERSION_ITEMS`), counted before any example is loaded (422
     `dataset_too_large`); a cut at the cap took about 36 s on a laptop when measured
     at review, 20 s of it in the near-duplicate pass, so the cap stays. One item per communication, an annotation's example before a
     review's, the newest first; a communication two tasks labelled differently is left
     out (`conflicting_labels`), while equal labels make one item. An example enters only
     when its consent is `granted` or its communication's origin stamp is `synthetic`
     (2.3's provenance), and only while its communication's text is stored and is still
     the text labelled. Nothing left: 422 `dataset_empty`.
  2. The splits (`domain/splits.py`). An item is pinned to the split the newest earlier
     version of the dataset holding it gave it (every earlier version counts, not only
     the parent); to `test` when its text is in the test split of any registered version
     the organization may read; to `train` when it copies a line of the baseline's
     training corpus (`CLEAR_CORPUS`): the baseline has seen that text, so val and test
     never hold it, and training another model on it is harmless; and to `test` when it
     copies one of the baseline's held-out probes (`PROBE_CORPUS`), which no model
     trained or selected on the dataset may see. Copying is the benchmark test's rule
     (the item covers the line) for a text of at least five tokens
     (`MIN_CORPUS_TOKENS`): a shorter reply ("not right now", "send the details") sits
     inside lines of both corpora and is too common to be a copy. An item is also
     barred from test when its text is in the train or val split of any version of the
     organization's other datasets: test is then one set across the organization's
     datasets, and the other dataset's next version can keep the text where it is (a
     text one dataset trains on and another tests on could stay in neither). The
     project's versions bar nothing (no cut grows them; their test splits still pin).
     Nothing pinned ever changes split, and an item without a pin is left out before
     any pinned item:
     - an item with two different pins, or pinned to test and barred from it, is left
       out (`pin_conflict`);
     - pinned items joined to each other form clusters, each settled by the rule below.
       New, unpinned items joined to each other form regions; a region joined to
       clusters settled in two different splits would merge them, so its items joined
       directly to a pinned item are left out (`bridge`), and its other items are dealt
       as new. One new call covering six train calls and three test calls, which do not
       cover each other, is left out alone; all nine stay;
     - the conflicts left are among pinned items themselves (customers merged after an
       earlier version, or near-duplicates an older rule split): the earlier versions
       decide first, with the split their items hold (most of them, after a merge);
       with no earlier version, the split most of the pinned items hold. Ties go to
       test, then val. Only the items pinned elsewhere, or barred from that split, are
       left out (`pin_conflict`); the component's other items, new ones included,
       follow its split. A customer's six calls in train since v1 stay there when the
       customer's new call copies a probe line: the copy alone is left out.
     The rest are dealt stratum by stratum (the scenario, or the label where none is
     set). Each stratum's target counts are the floor or the ceiling of its shares of
     about 40% test, 30% val and the rest train, with the remainders given out across
     strata so that the targets of the whole version are within one item of its
     shares, in the seed's order and with the seed breaking ties, so no split is
     favoured, strata with the fewest choices first; then each component, in the seed's
     order, goes to the split with the most room left (test excepted for one holding a
     barred item). A last pass moves remainders within strata, directly or through a
     third split, should the targets ever stray past one item: no mix tried has needed
     it, but nothing proves the first pass never will, so it stays, tested on its own
     (a search of every valid rounding of up to five strata of up to twelve items found
     it mends them all, some only through a third split). The counts meet the targets
     only when every component is a single unpinned item: a component of several items
     goes whole to one split, and pinned and barred items go where they must, so the
     version can stray further (a customer of 15 calls in a stratum of 30 gives 18/6/6,
     not 12/9/9); the counts are stored with the version (`counts.split`). One
     effective customer (`customers.selectors.effective_ids`), one text and its
     near-duplicates form one component and share a split.
  3. The leakage checks (`domain/leakage.py`), stored as `leakage_report`: one text in
     two splits; near-duplicates in two splits, reported pair by pair; one customer in
     two splits; a train or val text in the test split of any registered version the
     organization may read, the frozen benchmark's included (by hash: no test text is
     read); a test text another dataset of the organization trains or validates on
     (`test_in_another_datasets_train_or_val`); a copy of a training line in val or
     test (`clear_corpus_in_val_or_test`); a copy of a probe in train or val
     (`probe_corpus_in_train_or_val`). One finding is reported and refuses nothing:
     contained texts in two splits (`reported.contained_texts_across_splits`, with the
     count of the keys, the first 50 keys and the first 50 (part, whole) pairs). The
     splitter and the checks use the same
     relations, and step 2 keeps every component whole and every pinned item where its
     pin says, so a cut it made passes every check (a full copy of the frozen benchmark
     cuts, wts-017, a probe line, in test); a failure, which only a splitter bug could
     cause, refuses the version (422 `dataset_leakage`), naming the checks and item
     keys, never a text.
  4. The manifest from `scoring.dataset_files.canonical_manifest`, the function a
     registered folder's manifest comes from, both checksums, and `provenance`: the
     texts' origins, the labels by source, the annotators and adjudicators, the tasks,
     the period, the agreement over the version's annotated items, with annotators named
     `annotator-1`, `annotator-2` so no member is named, and `excluded`: for each reason
     (`duplicate`, `conflicting_labels`, `no_consent`, `text_purged`, `text_changed`,
     `pin_conflict`, `bridge`), the count and the first 50 keys.
  5. The version and its items, and `dataset_version.created` with the counts.

  An item's key is its communication's id and its `text_sha256` the hash of the text as
  stored. For a communication stored masked (ADR-0024) that is the masked text's hash,
  while the example keeps the original's; the text check of step 1 then compares the
  example with the communication, since the masked text never had the original's hash.
  A version is `provisional` only when a model wrote or labelled an item, which a cut
  from people's readings never is.
- **Near-duplicates.** The token rule of `tests/unit/test_benchmark.py`, on normalised
  tokens: a text's words, lower-cased, with punctuation stripped from their ends and
  speaker labels (`Customer:`, `Agent:`) left out, so "No thanks, not interested." and
  "no thanks not interested" are one text. A text covers another when 80% or more of its
  tokens are among the other's. Two items are near-duplicates when they cover each
  other: one reading in two places, which share a component and may never straddle
  splits. A text of at least three tokens (`MIN_CONTAINED_TOKENS`) covered by another
  that does not cover it is contained in it ("call me tomorrow" inside a long call).
  Containment joins nothing: a templated phrase inside many calls would chain them into
  one component (one five-word call covered by nineteen others put all twenty in one
  split), so the leakage report lists the contained pairs dealt to two splits for a
  researcher to weigh. Below three tokens containment is not even reported: a bare
  "yes" is inside half the calls. Both relations are found in one pass by prefix
  filtering (rarest tokens first, each text's first tokens probed against every text
  holding them), which finds exactly the pairs a full comparison finds.
- **Exporting.** `manage.py dataset_export <dataset> <version> --org <slug> --out
  experiments/datasets/<name>/v<N>/` writes `items.jsonl` (key, split, label, scenario,
  style, channel, text) and `manifest.json` in the export layout of ADR-0028, byte-stable
  (items in key order, fields in a fixed order, the manifest's keys sorted, line
  separators escaped). It refuses unless every item's communication is stamped
  synthetic: a real customer's text never reaches the repository. It writes only under
  `experiments/datasets/` (question 3), never in `datasets/` nor under a `results/`
  folder, creates each file exclusively (`xb`: never through a link, never over a file),
  and refuses a folder holding anything else. Once committed, the folder
  registers (`dataset_register`) as a project dataset with the version's own
  `content_sha256` and `manifest_sha256`.
- **Origin is stamped.** `communications_communication.origin` is the organization's
  `data_origin` when the communication was ingested, set once and never changed
  (`communications/0007` stamped the rows already stored with their organization's flag
  then). Labelled examples take their origin from it, and a version's consent rule and
  the export read it: flipping the organization to synthetic never turns a real
  customer's call into one that may train without consent or leave the database.
- **Registering needs a commit.** `manage.py dataset_register` refuses a folder whose
  files are not tracked and equal to HEAD (`experiments.provenance.uncommitted`), as a
  run's data already is: a registered version is evidence, and its bytes must be in the
  history another checkout reads.
- **Notes.** Annotation, adjudication and version notes are free text in rows, like
  review notes: masked while the organization masks, never purged (question 4 keeps
  labels and hashes after the retention window, and a version whose text was purged
  cannot train again), never in a log line, an audit payload or a problem detail.
- **Audit and API.** `dataset.created`, `annotation_task.created`,
  `annotation_task.closed`, `annotation.recorded`, `annotation.adjudicated` and
  `dataset_version.created`, each in its write's transaction, with ids and counts. The
  twelve operations are session only and throttled; reads use `datasets.annotate` for
  the annotator's views and `research.manage` for the rest.

## Consequences
- EC1 and EC4 have their ground: a version cut from two people's blind readings carries
  its agreement, its leakage report and its checksums, and its synthetic exports join
  the project's registry under the rules of ADR-0028.
- Annotating serializes per item and per communication, never per task: annotators work
  side by side, and a close waits only for the writes in flight.
- A dataset grows without refusals from its own history, the organization's other
  datasets or the baseline: earlier versions pin their items, copies of registered test
  texts and of the baseline's probes stay in test, copies of its training lines stay in
  train, texts other datasets train on stay out of test, and what a merge or a later
  registration of a project's version makes impossible to keep is left out by key,
  never moved, and alone: a new item goes before any pinned one, and the items an
  exclusion shares a component with stay.
- Test is one set across an organization's datasets: a second dataset over the same
  calls cannot draw a new test split from them, only reshuffle train and val. A
  project's version (the frozen benchmark, a registered export) pins its test texts but
  bars nothing, so a copy of its train or val texts may sit in an organization's test.
- A short text and a long call holding it may sit in two splits: containment joins
  nothing, so a template inside many calls cannot pull them into one split. The leakage
  report lists every such pair; texts that cover each other never straddle.
- A disputed item whose text is purged before its adjudication is lost to the dataset;
  so is any item purged before a cut. The retention window bounds how long a task may
  run on real data, and a synthetic organization sets no window.
- The leakage check against registered test splits compares hashes, so it catches
  copies, not paraphrases, of another dataset's test texts; reading those texts would
  open the test split outside a final run.
- The splits of a version depend on the dataset's earlier versions, the registered test
  splits, the splits of the organization's other datasets, the seed and its items
  alone, so a cut repeated over the same examples and the same registry reproduces its
  checksums, and a grown dataset never moves an item between splits.

## Amendment (slice 4.3, 2026-11-22)
Three follow-ups of the 4.1 review, before cuts are used for real:
- **Bridges lose less.** A region of new items joined to clusters settled in two splits
  used to lose every item joined directly to a pinned one: two bridging calls and thirty
  variants of the train cluster lost all 32. Now an item joined to two settled splits
  goes (it alone would merge them); then, in each part of the rest still joined to two,
  the items joined to a split other than the one most of the part's joined items reach
  go (ties to test, then val); the others follow the split they are still joined to, or
  are dealt. The 2-and-30 case loses the two. The rule is sound (nothing straddles) but
  not minimal: it leaves out the unpinned side of a bridge, which is not always the
  fewest items. A hub joining thirty variants of a train item to thirty of a test item
  costs one side's thirty, where leaving out the hub alone would do
  (`test_a_hub_between_two_families_costs_the_losing_side_whole`); a minimal cut is a
  multiway vertex cut, which this rule does not attempt.
- **No empty split, and stranded items counted.** A cut that would leave train, val or
  test without an item is refused (422 `dataset_split_empty`, a field per empty split):
  a version over texts another dataset trains on had passed with no test item. An item
  left out as `pin_conflict` because its text is in a registered test split while an
  earlier version trained or validated on it is stranded, as twelve of the frozen
  benchmark's 62 texts were when it was registered after a first cut:
  `provenance.stranded` reports them (count, share of the items considered, the first 20
  keys), and more than a quarter stranded refuses the cut (422 `dataset_stranded`,
  checked before the empty splits it may also cause). The leak happened when the earlier
  version trained on them and nothing undoes it (a new dataset is barred from testing
  what this one trains on); below a quarter the version is still mostly what its tasks
  labelled and says what it lost, above it the researcher chooses tasks without them.
- **A dry run.** `preview_version` (`POST /datasets/{dataset_id}/versions/preview`,
  `dataset_versions_preview`, the cut's body) runs the cut's steps under its locks and
  writes nothing: the counts, what would be left out and stranded, the leakage report,
  and the refusal the cut would meet. A trial version used to fix the organization's
  test set for good; a preview fixes nothing. It writes nothing, so it records no audit
  event (`NOT_AUDITED`).

## Addendum: case annotation and multichannel versions (slice 4.9, 2026-11-23)
People label a case, one customer and one campaign in one window read across its
communications, as the engine fuses it (ADR-0035), and a `multichannel` dataset version
is cut from those labels (`datasets/0007_case_items`, `0008_case_digests`,
`0009_case_blindness`). The code review's fixes (rounds 1 and 2) are part of this record.
- **Case tasks and items.** A task has a `kind`, set at creation: `communication`, drawn
  by its selection as before, or `case`, created empty (no selection, no seed) and given
  its cases one by one (`annotation_items_create`, `research.manage`: `{kind: "case",
  customer_id, campaign_id, window_id, window_end?}`).
  A task's label rule defaults to its kind's (`wts-label-rule-1` for texts,
  `wts-case-rule-1` for cases), and the other kind's is refused (422), so a case task
  made with the defaults is cut by a multichannel dataset made with its defaults. A case
  item names the customer (the effective one when it is added), a campaign that decides
  by windows and a window with its bounds (a month by its id, any end given being the
  month's; `rolling_30d` with its end, the 30 days up to it), and no communication:
  `ck_annotationitem_kind_shape` ties each kind to its columns and
  `uniq_annotationitem_task_case` holds a case once per task. The customer, campaign and
  task must be the organization's (404); refused are a campaign deciding per
  communication or a window it does not have (422 `case_not_windowed`: a `default` window
  is one text, labelled as one), a window holding no communication (422 `case_empty`) or
  more than 50 (`CASE_MAX_TEXTS`, 409 `case_too_large`), a purged text (409
  `item_unavailable`), a case the task holds (409 `case_in_task`), a task at 2,000 cases
  (409 `task_full`: a cut holds 2,000 cases too), a closed task and a communication task
  (422 `task_kind_mismatch`). Adding a case locks the task's row for its status and size,
  and records `annotation_item.created` with the task, the item, the window's id and the
  count of texts (never the customer or the campaign).
- **The adder is not blind.** A case is added from its decision's page, where the adder
  read the model's score, outcome and reasons, and `research.manage` holders also hold
  `datasets.annotate`. The item records its adder (`added_by`); their annotation of it
  is refused (409 `adder_not_blind`, "You added this case from its decision, so another
  person labels it"), `next` skips it for them, and the annotate view says so
  (`added_by_you`). The adder may adjudicate it: an adjudicator reads both blind readings
  anyway and settles between them, and refusing would leave a researcher who added every
  case unable to settle any.
- **A secret served order.** A case's place in its task is its `order_key`, an HMAC
  (SHA-256) keyed by a key derived from `SECRET_KEY` with a fixed purpose label, over the
  task's id and the case (customer, campaign, window): the same task and cases give the
  same order, and nobody outside the server can compute it. Round 1 hashed a public
  seed, so a member who read the customers' ids recovered the customer from `position`.
  The API's `position` is a case's rank (1 and up) in that order, computed on read; the
  stored `position` is the order cases were added in, never shown, and a case item's
  `created_at` and `updated_at` are withheld (null) from the item list. Item ids stay
  UUIDv7: sorted, many of them still tell the order cases were added in. That is
  accepted: the served order no longer follows it, an id says nothing of a case's
  customer, and a researcher who sees many ids is a `research.manage` holder, who adds
  cases and reads both readings from two on. The item list, a `research.manage` view,
  still pages by creation time.
- **A case's texts** are what the engine holds of the window (ADR-0035): the merge
  group's communications for the campaign whose event time falls in the window, whatever
  their status, and the opt-outs it holds by their receipt (an opt-out is effective on
  receipt: received in the month, or at or after a rolling window's start), through the
  engine's own predicates (`communications.selectors.held_by_event`, `held_by_receipt`,
  the latest assessment's opt-out) and `domain.windows.holds_receipt` for the purge's
  receiver; in event-time order, at most 50. What a person reads, what an annotation
  locks, what a cut holds. Round 1 took every text received in the window, so a backfill
  ingested today became this month's case and a 2019 email landed in it. Nothing marks
  why a text is in: an opt-out's text says what it says.
- **The annotate view of a case** (`case` in `annotation_items_get` and `_next`, with
  `communication` null) carries the window, each text's channel, event time and text
  alone (null once purged), and `texts_digest`, the SHA-256 of the texts as shown
  (`domain.cases.texts_digest`: each one's channel, event time and text or null, in
  order), opaque; never an id of a communication, the customer, the campaign or a
  decision, a model's label, score or evidence, a decision, the communications' metadata,
  or another person's label before two annotations exist. The list shows a case's window.
  A case annotation's scenario is one of `wts-multichannel`'s eight (a communication's
  stays the benchmark's; the checks take either, the rule per kind is the service's).
- **A reading is bound to what was read.** An annotation or an adjudication of a case
  sends the `texts_digest` it was shown (422 without it); under the item's lock the case
  is read again, and a digest that differs is refused (409 `case_changed`: a text arrived,
  was purged or masked, or a merge brought one in, since the reader's GET), and the
  reader reads the case again. The annotation and the adjudication rows keep the digest
  (`texts_digest`, `datasets/0008`, blank for a communication's reading).
- **Unreadable cases.** `next` serves an open case only while it can be read whole: every
  text stored and at most 50 of them (a merge can bring in a text purged before it, and a
  window can grow, which no purge's receiver marks). A reading refused for either
  (`item_unavailable`, `case_too_large`) makes the item unavailable in its own
  transaction, which commits before the refusal is raised, so nobody is served it
  again; a close and the purge's receiver do the same, and, like the receiver, it
  records no audit event: the state follows from the texts.
- **Locks.** An annotation or an adjudication of a case locks the case's communications in
  the order of their ids (`FOR NO KEY UPDATE`), then the item, under which it reads the
  case again and counts the annotations; it never locks the task. The purge's receiver
  finds the open or disputed cases holding a purged communication (by its merge group,
  campaign, and event time or receipt) and locks them with the communications' items in
  one id order, then makes them unavailable; a close locks the task, then its items in id
  order, and makes unavailable a case whose text the purge missed. The purge never waits
  for a communication (`SKIP LOCKED`), so an annotation waiting for one of a case's
  communications holds no item the purge needs; an annotation holding them is skipped and
  purged next time; two annotators of a case meet on its first communication. A
  communication that joins the case after it was read (received just then, or a merged
  customer's) is not locked, and the write never waits for it: the case is read again
  under the item's lock, and the example names the newest communication the write holds,
  so the example's foreign-key lock is never taken on a row the purge may hold while it
  waits for the item (naming the case's newest text there was a deadlock, which the proof
  shows Postgres breaking). Proved on two connections
  (`tests/integration/test_case_locking.py`); the review's stress runs found no deadlock.
  The operators' retry of failed scoring (`communications.services.recovery`) now locks
  the communications it reopens in id order too.
- **The example.** An agreed or adjudicated case writes a `case`-scoped example with
  ADR-0035's key (`domain.cases.case_key`, which the review of a fused decision now
  calls too: `<effective customer>/<campaign>/<window>`, a rolling window's end in place of
  its id), naming the newest text it holds and its latest assessment, as a review's names
  its newest input. Text-level readers (`review_examples`, `people_label`,
  `annotation_tag`) skip it.
- **A `multichannel` version** (`datasets_create` with `task` `multichannel` and a
  `case_label_rule`, `wts-case-rule-1` by default) is cut from closed case tasks labelled
  under that rule; an intent dataset refuses case tasks and a multichannel one
  communication tasks. A review's case-scoped example takes no part, and a period of
  reviews is refused (422 on `reviews_from`): a review judged the fused decision's
  inputs, not the window's texts, and its key cannot rebuild the window exactly (a rolling
  window's end is kept to the second, so a newest text with a fraction of a second falls
  outside the window read back). Reading a reviewed case from its decision is future
  work. The 4.1 steps hold with a case in place of a communication
  (`services.case_versions`): one example per case key (newest first;
  `conflicting_labels`, `duplicate`); a case is left out when it holds more than 50 texts
  (`case_too_large`), its consent is missing (`no_consent`: not granted and not every text
  stamped synthetic), a text was purged (`text_purged`), it is not what was read
  (`case_changed`: its readings' digests differ from each other or from its texts now), or
  it shares a text with a case taken before it (`overlapping_case`: two rolling windows of
  a pair); at most 2,000 cases, counted first, and 20,000 texts. Each text's own label comes
  from its communication-scoped examples (annotations under the dataset's label rule, two
  of which disagreeing leave it blank, else the newest review or override, each with
  consent or a synthetic origin and the text unchanged), else it is blank;
  `provenance.text_labels` counts the labelled, by source, and lists the unlabelled and
  the conflicting. A blank text label never reaches a text-level run: only a fusion
  config reads a multichannel version (`scoring.dataset_files`). The splits are by case:
  each case is one candidate of `plan_splits`, its group its customer (one customer's
  cases share a split), its hashes every text's (cases sharing a text join), its pins
  every text's (registered test, probe and training-line copies) and the splits earlier
  versions gave its texts, and two cases whose texts cover each other join. Pins, bridges,
  the advisory lock, the stranded and empty-split refusals and the dry run apply as they
  do to items. The leakage checks run over the texts, each in its case's split.
- **Storage.** `datasets_datasetitem` is append-only and holds a version's items, so a
  case is stored as its texts: one item per text, keyed by its communication, carrying
  the case's key, label and scenario, its own label (blank allowed only on a case's text,
  `ck_datasetitem_label`) and its `order` in the case, all pointing at the case's example.
  Chosen over a case payload because every reader of the registry is text-level and stays
  so: `registered_test_hashes`, `trained_elsewhere_hashes`, `history_splits` and the
  leakage checks see a multichannel version's texts with no new code (an intent cut keeps
  out of test what a multichannel version trains on), the export is one line per text,
  and the file reader (`scoring.dataset_files`) reads the same rows back; the case's label
  repeats on its texts, which `check_cases` holds equal. The manifest and the content hash
  are `canonical_manifest(..., task="multichannel")` (it counts cases) and
  `content_sha256_of(..., task="multichannel")` (over each text's case, case label and
  channel too), the functions the reader uses, so an export registers with the version's
  own checksums.
- **Export.** `dataset_export` of a synthetic multichannel version writes the v0 layout of
  `wts-multichannel`: `items.jsonl` with one line per text (`key`, `case`, `split`,
  `label`, `case_label`, `channel`, `order`, `scenario`, `text`) and `manifest.json` naming
  `task` `multichannel` and the `case_label_rule`. Only synthetic versions leave the
  database, as before.

Consequences: a case is read as it stands, and every reading is bound to what it read, so
a case whose window grows while it is annotated is refused until read again, and left out
of a cut if its readings differ; closed windows are the ones to annotate. A case whose
text is purged is lost to the dataset, as an item is. A multichannel version's text labels
are only as complete as the communication tasks that labelled them, and its provenance
says how complete. The reviews of fused decisions do not yet feed a multichannel version.
A case's adder never reads it, so a task needs two annotators besides whoever added its
cases.
