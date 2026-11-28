# `wts-calls` version 0 (provisional)

240 synthetic outbound sales-call transcripts with customer-intent labels, 30 per
scenario of the frozen benchmark's eight (`datasets/README.md`), written for H1 in
slice 4.3 (`docs/plan/11-phase-4-plan.md`, open questions 1 and 2). Like the frozen
benchmark it measures performance on this dataset, never real-world conversion.

**Provisional.** The calls were written by a model and labelled by models. Every
number from this version says so, until two people annotate the same items through
the annotation tool (ADR-0029) and the version they label replaces it.

## How it was made

- **Written** in the build session by two Claude Opus agents, from the annotation
  contract alone (`labelling/writer-brief.md`): they never opened `datasets/`,
  `experiments/` or another dataset. Indian retail financial services and adjacent
  offers, fictional institutions and people, no phone numbers, emails or links;
  about 30% short, 50% medium and 20% long calls (35 to 230 words); the agent
  speaks first. 301 calls were written (`labelling/drafts.jsonl`, each with the
  label it was written for), more than needed so that disagreements could be left
  out.
- **Labelled blind** by two independent labellers, Claude Sonnet and Claude Fable
  (`labelling/labeller-brief.md`): each read only the texts, shuffled, under neutral
  references (`labelling/blind-refs.json`), never a scenario, style or written
  label, and labelled every call by reading it (`labelling/labels-sonnet.jsonl`,
  `labelling/labels-fable.jsonl`, with a note where they hesitated).
- **Kept** only where both labellers gave the written label. They did on all 301
  calls, and agreed with each other on all 301. The calls were written to be
  decidable under the contract, so this version measures clear-cut cases more than
  hard ones; people annotating it are expected to disagree more often.
- **Chosen and split** by `labelling/build_v0.py`, deterministically: per scenario
  and label the first agreed calls by draft key (for `varied_style`, its four
  styles in turn), then within each scenario the calls sorted by label and style,
  shuffled with seed 20261122 and dealt test, train, test, train, val: 12 test,
  12 train and 6 val of each scenario's 30. `python3 build_v0.py drafts.jsonl
  --refs blind-refs.json --labels-1 labels-sonnet.jsonl --labels-2
  labels-fable.jsonl --out ../v0` (from `labelling/`) rebuilds `v0/` byte for byte.

## What it holds

`v0/items.jsonl` (the export layout of slice 4.1: `key`, `split`, `label`, `text`,
`scenario`, `style` for `varied_style`, `channel` `call`) and `v0/manifest.json`
(`version` 0, `provisional`, the split rule and seed, the label rule
`wts-label-rule-1`, and the provenance above).

| | train | val | test |
|---|---|---|---|
| Items | 96 | 48 | 96 |

Labels: 51 INTERESTED, 116 UNCERTAIN, 73 DISENGAGED. Per scenario:
`clear_interest` 30 INTERESTED; `explicit_rejection` 30 DISENGAGED;
`polite_deflection` 30 UNCERTAIN; `not_now` 22 UNCERTAIN and 8 INTERESTED (concrete
callbacks); `contradictory` 24 UNCERTAIN, 3 INTERESTED and 3 DISENGAGED (decided at
the close); `varied_style` 10 of each label across `terse`, `verbose`,
`code_mixed` and `indirect`; `opt_out` 30 DISENGAGED; `thin_reply` 30 UNCERTAIN.

## What is checked

`apps/api/tests/unit/test_wts_calls_dataset.py` pins both files' SHA-256, reads the
folder as the registry does, and holds the version to its rules: the counts above;
the worker's opt-out rule firing on exactly the `opt_out` calls and its bare-reply
rule on exactly the `thin_reply` calls; no near-duplicate or containment between a
call and any frozen benchmark text, no near-duplicates across this version's
splits, and no copy of a line of the baseline's training or probe corpora; and
`build_v0.py` rebuilding the version from the labelling evidence. `run_experiment`
registers the folder on demand (ADR-0028); `dataset_register` takes it once
committed.
