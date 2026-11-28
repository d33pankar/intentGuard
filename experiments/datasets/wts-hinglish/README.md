# `wts-hinglish` version 0 (provisional)

80 synthetic outbound sales-call transcripts with customer-intent labels, 10 per
scenario of the frozen benchmark's eight (`datasets/README.md`), the customers
speaking Hindi mixed with English: Latin script (`hinglish_roman`) or Devanagari
(`hinglish_devanagari`). Written for the Hinglish track of slice 4.12
(`docs/plan/11-phase-4-plan.md`, open questions 1, 2 and 21). The frozen
benchmark holds one code-mixed item and no Devanagari, so per-style accuracy and
the multilingual guards need data of their own. Like the benchmark it measures
performance on this dataset, never real-world conversion.

**Provisional.** The calls were written by models and labelled by models. Every
number from this version says so, until a Hindi speaker annotates the same items
through the annotation tool (ADR-0029, question 21) and the version they label
replaces it. Its numbers are pipeline checks: they show that the guards, the
models and the report work on Hinglish, not how well they do on real callers.

## How it was made

- **Written** by two model writers from the annotation contract alone
  (`labelling/writer-brief.md`): they never opened `datasets/`, `experiments/` or
  another dataset, and wrote without seeing any guard. Each wrote 52 calls, 13
  of each of four scenarios (writer a: `clear_interest`, `explicit_rejection`,
  `polite_deflection`, `not_now`; writer b: `contradictory`, `varied_style`,
  `opt_out`, `thin_reply`), 3 of each 13 in Devanagari. Indian retail financial
  services and adjacent offers, fictional institutions and people, no phone
  numbers, emails or links; about 30% short, 50% medium and 20% long calls (35 to
  220 words); the agent speaks first, in English or romanized Hinglish. The calls
  are in `labelling/writer-a/drafts.jsonl` and `labelling/writer-b/drafts.jsonl`,
  each with the label it was written for (104 in all, more than needed so that
  disagreements could be left out), and checked by `labelling/check_drafts.py`
  before labelling.
- **Labelled blind** by two independent labellers (`labelling/labeller-brief.md`):
  each read only the texts, shuffled by `labelling/make_blind.py` under neutral
  references (`labelling/blind-refs.json`), never a scenario, style, manner or
  written label, and labelled every call by reading it
  (`labelling/labeller-<name>/labels.jsonl`, with a note where they hesitated).
- **Kept** only where both labellers gave the written label. The agreement
  table, and how many calls each labeller disagreed on, are in
  `labelling/readme-counts.md`. The calls were written to be decidable under the
  contract, so this version measures clear-cut cases more than hard ones; a
  Hindi speaker is expected to disagree more often, and to judge spellings and
  idioms the model labellers may not.
- **Chosen and split** by `labelling/build_v0.py`, deterministically: 10 calls
  per scenario (its label counts below), about 3 in 13 in Devanagari, the lowest
  draft keys first (for `varied_style`, its three manners in turn), a call that
  is a near-duplicate of a chosen one skipped; then within each scenario the calls
  sorted by label and style, shuffled with seed 20261123 and dealt test, train,
  test, train, val: 4 test, 4 train and 2 val of each scenario's 10, the
  Devanagari calls spread over the splits. From `labelling/` (inside `apps/api`'s
  environment, `uv run python ...` from `apps/api`):
  `build_v0.py writer-a/drafts.jsonl writer-b/drafts.jsonl --refs
  blind-refs.json --labels-1 labeller-<one>/labels.jsonl --labels-2
  labeller-<two>/labels.jsonl --out ../v0` rebuilds `v0/` byte for byte, and
  rewrites `labelling/readme-counts.md`.

## What it holds

`v0/items.jsonl` (the export layout of slice 4.1: `key` `wtsh-001`..., `split`,
`label`, `text`, `scenario`, `style`, `channel` `call`) and `v0/manifest.json`
(`version` 0, `provisional`, the split rule and seed, the label rule
`wts-label-rule-1`, and the provenance above, including the `manner` of each
`varied_style` call: `terse`, `verbose` or `indirect`; the export layout has no
field for it).

By design: 32 train, 16 val and 32 test; 17 INTERESTED, 39 UNCERTAIN and 24
DISENGAGED. Per scenario: `clear_interest` 10 INTERESTED; `explicit_rejection` 10
DISENGAGED; `polite_deflection` 10 UNCERTAIN; `not_now` 7 UNCERTAIN and 3
INTERESTED (concrete callbacks); `contradictory` 8 UNCERTAIN, 1 INTERESTED and 1
DISENGAGED (decided at the close); `varied_style` 3 INTERESTED, 4 UNCERTAIN and 3
DISENGAGED across three manners; `opt_out` 10 DISENGAGED; `thin_reply` 10
UNCERTAIN. About 18 of the 80 are in Devanagari, and both styles are in every
split. The counts the build actually produced (by scenario, label, style and
split) are in `labelling/readme-counts.md`.

## The rules the calls follow

- **Style**: the customer's turns are in the script `style` names (a Devanagari
  call's hold Devanagari, a Latin one's none), and an agent's turns hold none.
- **opt_out**: a natural, explicit do-not-contact request in Hinglish or Hindi.
  Unlike `wts-calls`, it is not required to trigger the system's opt-out rule: the
  multilingual guards of slice 4.12 are measured on this set and never tuned on it,
  and the writers never saw them. Outside `opt_out`, no call should hold a
  do-not-contact request in any script. Nothing enforces it: the build session's
  checker applies only the version 1 English rule, and the labellers' agreement
  cannot tell a do-not-contact request from another closed door in a call labelled
  DISENGAGED. A lexicon scan in the build session's review found none in the 70
  calls outside `opt_out`, and version 2 of the guards stops none of them.
- **thin_reply**: only bare words across the customer's turns (haan, nahi, ji,
  theek hai, accha, hmm, ok and their Devanagari forms), fewer than three other
  words, counted as runs of Unicode letters and combining marks.

## What is checked

`apps/api/tests/unit/test_wts_hinglish_dataset.py` pins both files' SHA-256, reads
the folder as the registry does, and holds the version to its rules: the counts
above; the script of every call; the bare-reply rule on exactly the `thin_reply`
calls and the version 1 English opt-out rule on no call outside `opt_out`; no
near-duplicate or containment between a call and any frozen benchmark,
`wts-calls` or `wts-multichannel` text, no near-duplicates across this version's
splits, and no copy of a line of the baseline's training or probe corpora; and
`build_v0.py` rebuilding the version from the labelling evidence. `run_experiment`
registers the folder on demand (ADR-0028); `dataset_register` takes it once
committed.
