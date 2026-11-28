# `wts-calls-hinglish` version 0 (provisional)

320 synthetic outbound sales-call transcripts with customer-intent labels: `wts-calls` v0 (240
calls, English but for six `code_mixed` romanized Hinglish ones) and `wts-hinglish` v0 (80
Hinglish and Hindi calls) in one folder, for the Hinglish track's training
(`experiments/hinglish/README.md`, slice 4.12). Like its sources it measures performance on this
data, never real-world conversion.

**Provisional.** Both sources are model-written and model-labelled (kept where two blind model
labellers gave the written label), so every number from this version says so, until people
annotate them through the tool and a Hindi speaker the Hinglish calls (open questions 1 and 21).

## What it is

It composes and invents nothing. `v0/items.jsonl` is `wts-calls` v0's `items.jsonl` followed by
`wts-hinglish` v0's, byte for byte, and `v0/manifest.json` names both with their file hashes.
So every item keeps its key (`wtsc-001` ..., `wtsh-001` ...), split, label, text, scenario and
style: a Hinglish call has `hinglish_roman` or `hinglish_devanagari`, a `wts-calls` call has a
style (`terse`, `verbose`, `code_mixed`, `indirect`) only where it was written with one, and
none is added.

| | train | val | test |
|---|---|---|---|
| `wts-calls` v0 | 96 | 48 | 96 |
| `wts-hinglish` v0 | 32 | 16 | 32 |
| `wts-calls-hinglish` v0 | 128 | 64 | 128 |

Each item keeps the split of its source: no new split is cut, so a Hinglish test call is a test
call here and trains nothing. The track trains on this version's train split, selects on its
Hinglish val items (the 16 with a `hinglish_*` style), and reads no test split of it: its final
runs score `wts-hinglish` v0's own test split.

## How to rebuild it

`python3 build_v0.py --calls ../wts-calls/v0 --hinglish ../wts-hinglish/v0 --out v0` (from this
folder; plain Python) rebuilds `v0/` byte for byte. Nothing depends on the clock.

## What is checked

`apps/api/tests/unit/test_wts_calls_hinglish_dataset.py` pins both files' SHA-256, reads the folder
as the registry does, holds `items.jsonl` to the two sources' bytes, every item to its source's
split, the Hinglish items to their styles, the manifest to its sources' hashes, and
`build_v0.py` to rebuilding the version. The sources' own tests
(`test_wts_calls_dataset.py`, `test_wts_hinglish_dataset.py`) hold their rules, including that no
Hinglish call is a near-duplicate of a `wts-calls` call. `run_experiment` and `train` register the
folder on demand (ADR-0028); `dataset_register` takes it once committed.
