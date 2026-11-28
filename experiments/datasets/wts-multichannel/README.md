# `wts-multichannel` version 0 (provisional)

60 synthetic customer cases (180 texts) with a label for each text and a label for each
case, written for H3 in slice 4.9 (`docs/plan/11-phase-4-plan.md`, open questions 1, 2 and
12). A case is one customer and one campaign in one month, seen through exactly three
texts, one per channel: a `call` transcript, an `email` reply and a feedback `form`, in a
time order that varies from case to case (`order` 1 to 3). Like the frozen benchmark, it
measures performance on this dataset, never real-world conversion.

**Provisional.** The cases were written by models and labelled by models. Every number
from this version says so until two people annotate the same cases through the tool, as
case items (slice 4.9's case annotation: two blind annotators, agreement, adjudication),
and the version cut from their labels replaces it.

## The labels

- **Text label: `wts-label-rule-1`.** This is the frozen benchmark's and `wts-calls`'
  contract, applied to each text on its own, reading the customer's words only.
  - **INTERESTED:** the customer explicitly commits or agrees to a concrete, agent-owned
    next step.
  - **DISENGAGED:** the door is closed: an explicit rejection, or an explicit
    do-not-contact request.
  - **UNCERTAIN:** a vague deferral, a timing block, a thin or bare reply, or
    contradictory signals. When in doubt, UNCERTAIN.

  The customer's words are a call's `Customer:` turns, the whole email, and a form's
  answers and comment. A form's rating is never a signal.
- **Case label: `wts-case-rule-1`.** It mirrors the engine's fusion rules (ADR-0035):
  1. An opt-out on any channel makes the case DISENGAGED.
  2. Otherwise, an INTERESTED channel beside a DISENGAGED one makes it UNCERTAIN.
  3. Otherwise, an INTERESTED channel makes it INTERESTED.
  4. Otherwise, a DISENGAGED channel makes it DISENGAGED.
  5. Otherwise, it is UNCERTAIN.

## How it was made

- **Written** in the build session by two Claude Opus agents, from the contracts and
  the scenarios alone (`labelling/writer-brief.md`). They never opened `datasets/`,
  `experiments/` or another dataset.
  - **Content:** Indian retail financial services, fictional institutions and people,
    and no phone numbers, emails, links or account numbers. A case's three texts concern
    one customer, product and institution.
  - **Shares:** each writer took a share of the eight scenarios (below). 78 cases were
    written (`labelling/drafts.jsonl`, each with the labels it was written for), more
    than needed, so that disagreements could be left out.
  - **Checks:** every case passed `labelling/check_cases.py` before it was labelled.
- **Stored as ingest stores them.** A call is kept as written. An email is reduced to
  its reply through `domain.email_reply.email_words`. A form is rendered as turns by
  `domain.feedback.render`: each question an `Agent:` line, each answer and the comment a
  `Customer:` line, and the rating left out of the text. A fusion run therefore scores the
  same text production would.
- **Labelled blind** by two independent labellers, Claude Sonnet and Claude Fable
  (`labelling/labeller-brief.md`).
  - **What they saw:** each read only its own packet (made by `labelling/make_blind.py`).
    It holds every case once, under a neutral reference (`labelling/blind-refs.json`), in
    its own shuffled order. A case's stored texts come in time order, with each form's
    rating beside it. The packets never showed a scenario, a written label, a draft key
    or a rule outcome.
  - **What they gave:** each labelled every text and then the case
    (`labelling/labels-sonnet.jsonl`, `labelling/labels-fable.jsonl`).
- **Kept** only where both labellers gave the written case label and every one of the
  three written text labels. They did on all 78 cases, and agreed with each other on
  all 78 (234 of 234 texts).
  - **What that means:** the cases were written to be decidable under the contracts, so
    this version measures clear-cut cases more than hard ones, as `wts-calls` found.
    People annotating it are expected to disagree more often.
  - **In the manifest:** `provenance.kept_by_both_labellers` counts the cases the
    labellers agreed on (all 78), and `provenance.chosen` the 60 taken from them.
- **Chosen and split** by `labelling/build_v0.py`, deterministically.
  - **Choice:** per scenario, the first agreed cases by draft key, up to the scenario's
    count. The 18 cases left out were left out by this rule, not by disagreement. A
    shortfall would have stopped the build.
  - **Splits:** by case (a case never straddles two splits), stratified by case label.
    The totals of 20 train, 16 val and 24 test cases are shared out over the labels in
    proportion, the largest remainders first and ties to the labels in alphabetical
    order. Within a label, the cases are grouped by scenario, shuffled with seed 20261123
    and dealt through an even pattern of the label's split counts, so every scenario
    reaches every split.
  - **Rebuild:** this command (from `labelling/`) rebuilds `v0/` byte for byte. It needs
    the API's environment, since the stored texts come from the project's code:

```
uv run --project ../../../../apps/api python build_v0.py drafts.jsonl --refs blind-refs.json \
    --labels-1 labels-sonnet.jsonl --labels-2 labels-fable.jsonl --out ../v0
```

## What it holds

`v0/items.jsonl` has one line per text, the layout `FileDataset.records` reads for task
`multichannel`:
- `key` (`wtsm-001-call`), `case` (the group key, `wtsm-001`), `split`;
- `label` (the text's), `case_label`, `channel`, `order` (time order), `scenario`;
- `text` (the stored text).

`v0/manifest.json` carries:
- `version` 0, `task` `multichannel`, `provisional`;
- `label_rule` `wts-label-rule-1` and `case_label_rule` `wts-case-rule-1`;
- the `split_rule` and `seed`, and the provenance above.

| | train | val | test | all |
|---|---|---|---|---|
| Cases | 20 | 16 | 24 | 60 |
| INTERESTED cases | 7 | 5 | 8 | 20 |
| UNCERTAIN cases | 6 | 6 | 8 | 20 |
| DISENGAGED cases | 7 | 5 | 8 | 20 |
| Texts | 60 | 48 | 72 | 180 |
| INTERESTED texts | 14 | 12 | 19 | 45 |
| UNCERTAIN texts | 33 | 26 | 39 | 98 |
| DISENGAGED texts | 13 | 10 | 14 | 37 |

| Scenario | Case label | What the three texts do | Written | Cases | train / val / test |
|---|---|---|---|---|---|
| `all_warm` | INTERESTED | two or three commit, none closes the door | 13 | 10 | 4 / 2 / 4 |
| `one_commits` | INTERESTED | one commits, two are vague, polite or thin | 13 | 10 | 3 / 3 / 4 |
| `all_closed` | DISENGAGED | two or three close the door, none commits, no opt-out | 8 | 6 | 2 / 2 / 2 |
| `polite_then_refusal` | DISENGAGED | a polite UNCERTAIN text and a plain refusal, none commits, no opt-out | 9 | 7 | 3 / 1 / 3 |
| `opt_out_one_channel` | DISENGAGED | exactly one opt-out; the others anything (in 5 of the 7, one commits) | 9 | 7 | 2 / 2 / 3 |
| `all_vague` | UNCERTAIN | three deferrals, none commits or closes the door | 9 | 7 | 2 / 2 / 3 |
| `commit_and_refuse` | UNCERTAIN | one commits and another closes the door (rule 2) | 9 | 7 | 2 / 2 / 3 |
| `thin_mixed` | UNCERTAIN | one or two bare replies, the others vague | 8 | 6 | 2 / 2 / 2 |

Writer a's cases make up 31 of the 60 and writer b's 29.

**Channel roles.** Each role is on every channel. A commitment is an INTERESTED text, a
refusal a DISENGAGED one without an opt-out, and a bare reply one the worker's bare-reply
rule decides.

| | call | email | form |
|---|---|---|---|
| Commitment | 19 | 12 | 14 |
| Refusal | 10 | 11 | 9 |
| Opt-out | 2 | 3 | 2 |
| Bare reply | 5 | 0 | 5 |

The 10 bare replies are 8 in `thin_mixed` and 2 in `one_commits`. An email cannot be bare
at its 15-word minimum.

**Time order.** Every channel comes first, second and third in some cases:

| | 1st | 2nd | 3rd |
|---|---|---|---|
| call | 17 | 22 | 21 |
| email | 21 | 22 | 17 |
| form | 22 | 16 | 22 |

**Lengths and ratings.**
- **Lengths:** calls run 47 to 89 words, not counting the turn labels; emails run 24 to
  62 words. A form's answers and comment run 1 to 36 words.
- **Ratings:** of the 60 forms, 25 rate on a scale of 5 and 35 on a scale of 10. 15 are
  at odds with their words: an INTERESTED form in the bottom half, or a DISENGAGED one in
  the top half.
- **Wording:** no text says "interested" or "not interested".

## What is checked

- **Before labelling: `labelling/check_cases.py`.** The writers ran it on their drafts,
  and the build runs it again on every written case and stops on any problem. It
  checks:
  - the fields, each scenario's case label and texts, and the written text labels giving
    the written case label under `wts-case-rule-1`;
  - each channel's format and word range;
  - an email stored exactly as written;
  - the worker's opt-out rule on exactly the one opt-out text of each
    `opt_out_one_channel` case, and its bare-reply rule only on thin texts, on the stored
    text as `scoring.pipeline` prepares it;
  - no do-not-contact wording elsewhere, the agent's turns and the form's questions
    included;
  - no near-duplicates among the texts;
  - no near-duplicate or containment with any frozen benchmark or `wts-calls` v0 text,
    and no copy of a baseline training or probe line;
  - no phone number, email address, link, long digit run or Devanagari;
  - the spread of roles, time order and ratings above.
- **Since: `apps/api/tests/unit/test_wts_multichannel_dataset.py`.** It pins both files'
  SHA-256 and reads the folder through `FileDataset.records`, as the registry does. It
  holds the version to its rules:
  - the counts above;
  - one text per channel and one split per case;
  - every case label equal to `wts-case-rule-1` over its text labels, and each
    scenario's texts what it says;
  - the opt-out and bare-reply rules firing exactly where the scenarios say;
  - the texts stored as ingest stores them;
  - no overlap with the frozen benchmark, `wts-calls` v0 or the baseline's corpora;
  - no near-duplicates;
  - `build_v0.py` rebuilding the version from the labelling evidence.
