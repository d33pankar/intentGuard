# Benchmark results

Frozen synthetic benchmark (`datasets/synthetic`, manifest v1, 62 items: 22 train /
17 val / 23 test), registered as the project dataset `wts-synthetic` version 1 with
its files' SHA-256 pinned (`tests/unit/test_benchmark_frozen.py`). The Phase 1 rows
below were produced by `manage.py eval --save` on 2026-10-30. From slice 4.0
(ADR-0028) every reported number is a run of a config under `experiments/`, recorded
with its config hash, dataset version and checksum, and commit, and exported beside
its config. The test split is never used for tuning: `eval` scores train and val
only, and only `run_experiment --final` reads the test split, once per
configuration, after the configuration's val run; later runs are reproductions.

The eight rows of the Phase 1 parity table are the config
`experiments/benchmark/phase1-parity.toml`, which fails on any difference:

```bash
cd apps/api && uv run manage.py run_experiment experiments/benchmark/phase1-parity.toml --final
```

Scoring is the worker's own pipeline: text normalization, header stripping,
customer-turn scope, the deterministic guards (opt-out, then bare reply), the
model, the default policy band (0.4 to 0.6, threshold 0.5).

## 2026-10-30, Phase 1 parity

| Model / style | Split | Accuracy | Macro F1 | False stops | False continues | Review rate |
|---|---|---|---|---|---|---|
| baseline (TF-IDF + LR) | test | 0.652 (15/23) | 0.582 | 0 | 0 | 0.565 |
| zeroshot / direct (ONNX) | test | 0.478 (11/23) | 0.513 | 1 | 0 | 0.087 |
| zeroshot / literal (ONNX) | test | 0.478 | 0.483 | 0 | 0 | 0.130 |
| zeroshot / role (ONNX) | test | 0.522 | 0.528 | 0 | 0 | 0.174 |
| baseline (TF-IDF + LR) | val | 0.824 | 0.798 | 0 | 0 | 0.471 |
| zeroshot / direct (ONNX) | val | 0.588 | 0.615 | 0 | 0 | 0.118 |
| zeroshot / literal (ONNX) | val | 0.588 | 0.635 | 0 | 0 | 0.353 |
| zeroshot / role (ONNX) | val | 0.647 | 0.645 | 0 | 0 | 0.176 |

Per-scenario accuracy on test, baseline: clear_interest 0.33, explicit_rejection 0.67,
polite_deflection 0.75, not_now 0.33, contradictory 0.67, varied_style 0.67, opt_out
1.0, thin_reply 1.0. Zero-shot/direct: clear_interest 1.0, explicit_rejection 1.0,
polite_deflection 0.0, not_now 0.0, contradictory 0.0, varied_style 0.33, opt_out 1.0,
thin_reply 1.0.

## Parity with the prototype (exit criterion, 05-roadmap)

The prototype published, on the same test split with PyTorch inference: baseline
accuracy 0.65 (macro F1 0.58, review rate 0.57, no false stops) and zero-shot/direct
0.48 (one false stop, polite deflection 0.0). Both numbers are reproduced here to
the item, so the ONNX export (`Xenova/DeBERTa-v3-base-mnli-fever-anli` at commit
`72a1ce83`, fp32 graph) introduces no label difference on this split.

## Reading the numbers

- The zero-shot model is confident and usually wrong on polite deflection and
  "not now": it reads a customer-owned brush-off as a closed door and stops.
  Its low review rate is the symptom, and its one false stop on test is the
  costly error the policy exists to avoid.
- The baseline abstains far more (review rate 0.57) and therefore never stops an
  interested customer, at the price of sending most calls to a human.
- 62 items are too few to rank prompt styles; `role` leads on both splits by one
  or two items. Phase 4 (calibration, fine-tuning, LLM scorer) is where these
  numbers are meant to move.

## 2026-11-22, H1: a model trained on labelled calls against the baseline and zero-shot

H1 asks whether a small encoder tuned with the SetFit method on labelled calls classifies
the customer's intent better than the Phase 1 baseline and than zero-shot `direct`, on
the same test items. The protocol (`experiments/h1/README.md`: the models, the SetFit
grid and its tie-breaks, the metrics, the comparisons, the verdict rule, the
calibration and the expectation) was committed with every selection config before any
H1 run, and the selection before any model was registered or any H1 test run.
Every number below is a run of a config under `experiments/h1/`, exported to
`experiments/h1/results/`. `experiments/h1/compare.py` computes the selection, figures,
comparisons and verdicts from those exports into
`experiments/h1/results/comparisons.json`, and the tables between the markers are what
`compare.py --markdown` prints from them. `tests/unit/test_thesis_numbers.py` computes
both again, ties each figure of the prose to the cell it names, and checks every cited
run id.

Two analyses, each trained, selected and tested inside one dataset version:

- `wts-synthetic` v1, the frozen benchmark: hand-written calls with gold labels. Its
  test figures for `baseline` and `zeroshot` `direct` are the Phase 1 final runs, which
  H1's configs reproduced row for row (nothing was tuned on them).
- `wts-calls` v0, **provisional**: 240 calls written and labelled blind by models, kept
  where both model labellers agreed with the written label. Every number from it is
  provisional until two people annotate the version that replaces it.

All runs use the worker's pipeline and the policy band the benchmark uses (threshold
0.5, review band 0.4 to 0.6). Intervals are 95%: Wilson for proportions, a percentile
bootstrap for macro F1 (as each run records it) and a paired bootstrap of 10,000
resamples, seed 0, for the differences.

<!-- h1-tables:begin (generated: experiments/h1/compare.py --markdown) -->
### Selection on val (the SetFit grid)

`wts-synthetic` v1: selected **multilingual-i20-s1**.

| Point | Val macro F1 | Val accuracy | Train seconds | Run |
|---|---|---|---|---|
| minilm-i5-s0 | 0.490 | 0.471 | 1.8 | `01a20106-5069-7770-b164-f8cc52421007` |
| minilm-i5-s1 | 0.437 | 0.412 | 1.8 | `01a20106-69db-7652-96f9-cfa24ad0a412` |
| minilm-i5-s2 | 0.490 | 0.471 | 1.7 | `01a20106-832b-7323-9973-642b1a72e7ae` |
| minilm-i20-s0 | 0.672 | 0.706 | 5.8 | `01a20106-b1b6-7171-b99a-1036bec863a3` |
| minilm-i20-s1 | 0.626 | 0.647 | 6.2 | `01a20106-e544-74f7-ab62-629b4eef2a4b` |
| minilm-i20-s2 | 0.672 | 0.706 | 6.8 | `01a20107-1be3-70c6-8941-9124a2ff7fc8` |
| multilingual-i5-s0 | 0.719 | 0.706 | 8.9 | `01a20108-3521-7590-b5e1-31006026f045` |
| multilingual-i5-s1 | 0.719 | 0.706 | 6.0 | `01a20108-9ba4-75e7-8d33-3637a3bb8e07` |
| multilingual-i5-s2 | 0.658 | 0.647 | 8.5 | `01a20108-f089-7799-a5ca-f6c41d14cea1` |
| multilingual-i20-s0 | 0.658 | 0.647 | 18.6 | `01a20109-7aac-7270-8fcc-dd33fc99e644` |
| **multilingual-i20-s1** | 0.821 | 0.824 | 19.4 | `01a2010a-06df-712c-b995-fe17c0fc3001` |
| multilingual-i20-s2 | 0.708 | 0.706 | 18.0 | `01a2010a-8b79-7700-b729-10b010998435` |

Trained again with `--register` (run `01a20134-b848-72fe-8413-e2cf6419cb88`), its bundle scored val at macro F1 0.821, accuracy 0.824.

`wts-calls` v0, **provisional**: selected **minilm-i20-s2**.

| Point | Val macro F1 | Val accuracy | Train seconds | Run |
|---|---|---|---|---|
| minilm-i5-s0 | 0.561 | 0.667 | 45.9 | `01a2010b-d7b7-75cc-8b79-641ce0facd6a` |
| minilm-i5-s1 | 0.561 | 0.667 | 51.2 | `01a2010d-02de-7583-9c77-201b8384a07f` |
| minilm-i5-s2 | 0.617 | 0.688 | 48.9 | `01a2010e-2aa5-74eb-9fe1-d5cc29548698` |
| minilm-i20-s0 | 0.914 | 0.917 | 197.4 | `01a20111-901c-76cf-8c27-8058c16b6edc` |
| minilm-i20-s1 | 0.914 | 0.917 | 188.0 | `01a20114-d9cd-75ac-ae84-d52bed647c5a` |
| **minilm-i20-s2** | 0.981 | 0.979 | 190.8 | `01a20118-2ddc-70c9-b0df-98933c30b1f5` |
| multilingual-i5-s0 | 0.676 | 0.708 | 78.5 | `01a2011a-0152-7051-bce6-9ef73c34b411` |
| multilingual-i5-s1 | 0.796 | 0.812 | 78.1 | `01a2011b-cb18-70ca-ae00-2aaa4831b15c` |
| multilingual-i5-s2 | 0.755 | 0.771 | 79.0 | `01a2011d-9f90-70d9-b5a8-1b6c61ce1b73` |
| multilingual-i20-s0 | 0.930 | 0.938 | 313.5 | `01a20123-0a9e-7338-a3c7-263bfc7ad78e` |
| multilingual-i20-s1 | 0.916 | 0.917 | 340.8 | `01a20128-db78-771a-9c90-1ce18067dd20` |
| multilingual-i20-s2 | 0.893 | 0.896 | 356.1 | `01a2012f-0a99-74e2-8621-6feb1eb2897a` |

Trained again with `--register` (run `01a20133-e4d7-77d6-a7e4-07c6b8c22fb5`), its bundle scored val at macro F1 0.981, accuracy 0.979.

### Test figures

`wts-synthetic` v1, 23 test items of 62. The committed runs read its test split 13 times, each a method's first look or a reproduction of one (a floor: a read with no committed export, such as a Phase 1 `eval --save` row, is not counted). Its 4 `polite_deflection` items are all gold UNCERTAIN.

| Model | Macro F1 [95%] | Polite deflection | Accuracy | No guard | False stops | Review rate | Run |
|---|---|---|---|---|---|---|---|
| baseline | 0.582 [0.373, 0.778] | 3/4: 0.750 [0.301, 0.954] | 15/23: 0.652 [0.449, 0.812] | 11/19: 0.579 [0.363, 0.769] | 0/4: 0.000 [0.000, 0.490] | 13/23: 0.565 [0.368, 0.744] | `01a1fed5-6cb2-7433-8ab9-03fbdf96065a` (final), `01a20135-c819-702f-99f4-36aa59e447e4` (reproduction) |
| zeroshot/direct | 0.513 [0.256, 0.689] | 0/4: 0.000 [0.000, 0.490] | 11/23: 0.478 [0.292, 0.670] | 7/19: 0.368 [0.191, 0.590] | 1/4: 0.250 [0.046, 0.699] | 2/23: 0.087 [0.024, 0.268] | `01a1fed5-773e-7144-9669-3202c85584e0` (final), `01a20135-cca6-7160-a2c1-f8141fdc7400` (reproduction) |
| tfidf (`h1-synthetic-tfidf` v1) | 0.448 [0.190, 0.645] | 1/4: 0.250 [0.046, 0.699] | 10/23: 0.435 [0.256, 0.632] | 6/19: 0.316 [0.154, 0.540] | 0/4: 0.000 [0.000, 0.490] | 7/23: 0.304 [0.156, 0.509] | `01a20136-30fd-777e-ae69-fe52e8cd7a1e` |
| setfit (`h1-synthetic-setfit` multilingual-i20-s1) | 0.684 [0.422, 0.864] | 3/4: 0.750 [0.301, 0.954] | 16/23: 0.696 [0.491, 0.844] | 12/19: 0.632 [0.410, 0.809] | 0/4: 0.000 [0.000, 0.490] | 12/23: 0.522 [0.330, 0.708] | `01a20136-33b1-7618-851b-81f23aea1f1d` |

`wts-calls` v0, **provisional**, 96 test items of 240. The committed runs read its test split 8 times, each a method's first look or a reproduction of one (a floor: a read with no committed export, such as a Phase 1 `eval --save` row, is not counted). Its 12 `polite_deflection` items are all gold UNCERTAIN.

| Model | Macro F1 [95%] | Polite deflection | Accuracy | No guard | False stops | Review rate | Run |
|---|---|---|---|---|---|---|---|
| baseline (provisional) | 0.597 [0.488, 0.691] | 5/12: 0.417 [0.193, 0.680] | 57/96: 0.594 [0.494, 0.687] | 33/72: 0.458 [0.348, 0.573] | 0/21: 0.000 [0.000, 0.155] | 42/96: 0.438 [0.343, 0.537] | `01a20135-f5b5-7421-9799-62aa497db1d4` |
| zeroshot/direct (provisional) | 0.587 [0.482, 0.689] | 2/12: 0.167 [0.047, 0.448] | 56/96: 0.583 [0.483, 0.677] | 32/72: 0.444 [0.335, 0.559] | 5/21: 0.238 [0.106, 0.451] | 17/96: 0.177 [0.114, 0.265] | `01a20136-0f4d-77db-985a-56667bd9832e` |
| tfidf (`h1-calls-tfidf` v1, provisional) | 0.763 [0.659, 0.846] | 12/12: 1.000 [0.758, 1.000] | 75/96: 0.781 [0.689, 0.852] | 51/72: 0.708 [0.595, 0.801] | 0/21: 0.000 [0.000, 0.155] | 64/96: 0.667 [0.568, 0.753] | `01a20136-4c9e-76a7-a106-4eb7014da14b` |
| setfit (`h1-calls-setfit` minilm-i20-s2, provisional) | 0.960 [0.918, 0.991] | 12/12: 1.000 [0.758, 1.000] | 92/96: 0.958 [0.898, 0.984] | 68/72: 0.944 [0.866, 0.978] | 0/21: 0.000 [0.000, 0.155] | 47/96: 0.490 [0.392, 0.588] | `01a20136-4f14-763b-9269-27ed6915fa8c` |

Confusion matrices (rows: gold INTERESTED, UNCERTAIN, DISENGAGED; each row's counts decided INTERESTED, UNCERTAIN, DISENGAGED):

| Dataset | Model | INTERESTED | UNCERTAIN | DISENGAGED |
|---|---|---|---|---|
| `wts-synthetic` | baseline | 1 3 0 | 2 9 2 | 0 1 5 |
| `wts-synthetic` | zeroshot/direct | 3 0 1 | 1 2 10 | 0 0 6 |
| `wts-synthetic` | tfidf | 4 0 0 | 9 4 0 | 1 3 2 |
| `wts-synthetic` | setfit | 4 0 0 | 4 9 0 | 0 3 3 |
| `wts-calls` (provisional) | baseline | 17 4 0 | 19 26 0 | 4 12 14 |
| `wts-calls` (provisional) | zeroshot/direct | 16 0 5 | 8 15 22 | 3 2 25 |
| `wts-calls` (provisional) | tfidf | 12 9 0 | 1 44 0 | 0 11 19 |
| `wts-calls` (provisional) | setfit | 20 1 0 | 0 44 1 | 0 2 28 |

### Comparisons and verdicts

| Dataset | SetFit against | Macro F1 difference [95% paired bootstrap] | McNemar: SetFit only / other only, exact p | Verdict |
|---|---|---|---|---|
| `wts-synthetic` v1 | baseline | 0.102 [-0.192, 0.376] | 6 / 5, p = 1.000 | **inconclusive** |
| `wts-synthetic` v1 | zeroshot/direct | 0.172 [-0.093, 0.438] | 8 / 3, p = 0.227 | **inconclusive** |
| `wts-calls` v0, **provisional** | baseline | 0.363 [0.260, 0.475] | 37 / 2, p < 0.001 | **supported** (provisional) |
| `wts-calls` v0, **provisional** | zeroshot/direct | 0.374 [0.267, 0.484] | 39 / 3, p < 0.001 | **supported** (provisional) |

### Exploratory: SetFit against tfidf (outside the protocol, no verdict)

| Dataset | SetFit against tfidf: macro F1 difference [95% paired bootstrap] | McNemar: SetFit only / tfidf only, exact p |
|---|---|---|
| `wts-synthetic` v1 | 0.236 [0.081, 0.435] | 6 / 0, p = 0.031 |
| `wts-calls` v0, **provisional** | 0.198 [0.107, 0.304] | 19 / 2, p < 0.001 |

### Transfer check

The SetFit model selected on `wts-calls`, **provisional** (`h1-calls-setfit` minilm-i20-s2), on the frozen benchmark's 23 gold-labelled test items (figures only, no verdict):

| Model | Macro F1 [95%] | Polite deflection | Accuracy | No guard | False stops | Review rate | Run |
|---|---|---|---|---|---|---|---|
| `h1-calls-setfit` minilm-i20-s2 (trained on provisional `wts-calls`) | 0.687 [0.450, 0.904] | 3/4: 0.750 [0.301, 0.954] | 18/23: 0.783 [0.581, 0.903] | 14/19: 0.737 [0.512, 0.882] | 0/4: 0.000 [0.000, 0.490] | 16/23: 0.696 [0.491, 0.844] | `01a20136-640f-751e-bf9f-5e7da0062344` |

### Calibration (isotonic; after is out of fold)

| Model | Fitted on | Fitted / scored | Brier before | Brier after | ECE before | ECE after | Run |
|---|---|---|---|---|---|---|---|
| `baseline` | `wts-synthetic` v1 train | 16 / 9 | 0.081 [0.061, 0.099] | 0.033 [0.000, 0.090] | 0.280 [0.241, 0.313] | 0.090 [0.000, 0.204] | `01a20136-c45b-77c6-b77f-2a5c7dee17c6` |
| `zeroshot` direct | `wts-synthetic` v1 train | 16 / 9 | 0.155 [0.003, 0.367] | 0.063 [0.014, 0.122] | 0.212 [0.027, 0.462] | 0.165 [0.044, 0.296] | `01a20136-cc45-7459-b02f-bd571d1e965b` |
| `h1-synthetic-tfidf` v1 | `wts-synthetic` v1 val | 13 / 6 | 0.232 [0.130, 0.350] | 0.229 [0.111, 0.348] | 0.237 [0.146, 0.569] | 0.228 [0.107, 0.556] | `01a20136-d5ef-73b4-b097-2a85d566768f` |
| `h1-synthetic-setfit` multilingual-i20-s1 | `wts-synthetic` v1 val | 13 / 6 | 0.109 [0.028, 0.217] | 0.092 [0.008, 0.175] | 0.282 [0.153, 0.426] | 0.050 [0.016, 0.317] | `01a20136-de11-77a4-a3e7-051a43c20a9a` |
| `h1-calls-tfidf` v1 | `wts-calls` v0 val (provisional) | 36 / 18 | 0.168 [0.143, 0.194] | 0.065 [0.020, 0.122] | 0.343 [0.239, 0.416] | 0.080 [0.034, 0.203] | `01a20136-e818-72dc-ac3e-1e315c4560b0` |
| `h1-calls-setfit` minilm-i20-s2 | `wts-calls` v0 val (provisional) | 36 / 18 | 0.062 [0.036, 0.095] | 0.019 [0.000, 0.048] | 0.221 [0.172, 0.276] | 0.050 [0.000, 0.115] | `01a20136-eaec-73e2-9d00-8095011b1e78` |
<!-- h1-tables:end -->

### Verdicts

- `wts-synthetic`, SetFit against `baseline`: **inconclusive**, macro-F1 difference
  0.102 [-0.192, 0.376]; SetFit alone right on 6 items, `baseline` alone on 5
  (p = 1.000).
- `wts-synthetic`, SetFit against `zeroshot/direct`: **inconclusive**, macro-F1
  difference 0.172 [-0.093, 0.438]; SetFit alone right on 8 items, `zeroshot/direct`
  alone on 3 (p = 0.227).
- `wts-calls` (provisional), SetFit against `baseline`: **supported** (provisional),
  macro-F1 difference 0.363 [0.260, 0.475]; SetFit alone right on 37 items, `baseline`
  alone on 2 (p < 0.001).
- `wts-calls` (provisional), SetFit against `zeroshot/direct`: **supported**
  (provisional), macro-F1 difference 0.374 [0.267, 0.484]; SetFit alone right on 39
  items, `zeroshot/direct` alone on 3 (p < 0.001).

On the frozen benchmark SetFit's macro F1 is 0.684 against 0.582 for `baseline` and
0.513 for `zeroshot/direct`, but on 23 test items both intervals hold zero: a null
result, reported as such (EC4), not as support. On `wts-calls` (provisional) the calls
were written to be decidable and labelled by models, so its verdicts say that SetFit
learns this version's label rule from 72 training calls, not how it would do on
people's calls.

### What the expectation said

The protocol's expectation, as committed before the runs:

> On the frozen benchmark's 23 test items one item moves accuracy by 4.3 points, and a
> 95% interval around 0.7 reaches about 18 points either side: the frozen benchmark alone
> will most likely end `inconclusive`, and the report will say so. `wts-calls` has 96 test
> items, so its intervals are about half as wide, but its calls were written to be
> decidable, so its numbers may run high for every model.

Its first part held: the frozen benchmark ended inconclusive against `baseline` and
inconclusive against `zeroshot/direct`. Its last part did not hold for the built-ins:
on `wts-calls` (provisional) `baseline` scored 0.597 and `zeroshot/direct` 0.587, near
their frozen-benchmark figures (0.582 and 0.513); only the two models trained on
`wts-calls` ran high.

### Reading the numbers

- **Polite deflection**, a primary metric, has no verdict rule in the protocol, so no
  verdict is drawn on it. On the frozen benchmark SetFit gets 3/4, equal to `baseline`
  3/4, against `zeroshot/direct` 0/4 and `tfidf` 1/4. On `wts-calls` (provisional)
  SetFit gets 12/12 against `baseline` 5/12 and `zeroshot/direct` 2/12, and `tfidf`
  also 12/12. Every polite-deflection item is gold UNCERTAIN (4 of 4 and 12 of 12), so
  a model that leans to UNCERTAIN scores well on them.
- **False stops.** `zeroshot/direct` stops interested customers: 1/4 on the frozen
  benchmark and 5/21 on `wts-calls` (provisional). SetFit stops none: 0/4 and 0/21.
- **Exploratory: SetFit against `tfidf`**, outside the protocol (which compares SetFit
  with the built-ins only), so no verdict. `tfidf`, trained on the same split as
  SetFit, is below `baseline` on the frozen benchmark (0.448, from 16 training calls)
  and above it on `wts-calls` (provisional; 0.763, from 72). SetFit's macro F1 exceeds
  `tfidf`'s by 0.236 [0.081, 0.435] on the frozen benchmark and by 0.198 [0.107, 0.304]
  on `wts-calls` (provisional): intervals the protocol did not plan, read as
  exploration only.
- **Selection noise.** Val is a weak guide: the selected frozen-benchmark point led val
  at 0.821 while another seed of the same point scored 0.658, and its test macro F1 is
  0.684. On `wts-calls` (provisional) the selected point went from 0.981 on val to
  0.960 on test.
- **Transfer**, a check with no verdict. The model selected on `wts-calls`
  (provisional) scores the frozen benchmark's gold-labelled test items at 0.687 [0.450,
  0.904] macro F1 (18/23 correct), level with the model trained on the frozen benchmark
  itself (0.684).
- **Calibration.** Isotonic fits lowered the out-of-fold Brier score of every model,
  least for the frozen benchmark's `tfidf` (0.232 to 0.229) and most for the
  `wts-calls` `tfidf` (provisional; 0.168 to 0.065); the SetFit models went from 0.109
  to 0.092 on the frozen benchmark and from 0.062 to 0.019 on `wts-calls`
  (provisional). On 6 to 18 scored items every interval is wide. Each version keeps its
  one calibration; a policy reads calibrated scores only when it says so
  (`score_kind`).
- **Bundles.** Both SetFit bundles are fp32: the multilingual model's int8 graph moved
  a val band label, so it was not kept (ADR-0031).
- **Reproducing.** A fresh database takes these runs back with `manage.py import_runs
  experiments` (the frozen benchmark's reproductions follow Phase 1's runs); the
  trained models' rows reproduce only from their bundles, kept in the gitignored
  `var/artifacts/`, or by training their seeded configurations again
  (`experiments/h1/README.md`, "Reproducing"). Each run records the scoring and domain
  trees of its commit (`code_fingerprint`): commit 137161e, after these runs, changed
  training's refusals and no scorer, so a later reproduction will record another
  fingerprint and the same rows.

## 2026-11-22, H2: a threshold chosen for expected loss against one chosen for accuracy

H2 asks whether, when a false stop costs more than a false continue, a two-way threshold
chosen on val for the least expected loss has a lower expected loss on test than a
threshold chosen on val for accuracy, under the same costs and on the same items. The
protocol (`experiments/h2/README.md`: the models, the primary analysis, the extension, the
analytic row, the verdict rule, ADR-0033's readings, the pinned settings and the
expectation) was committed with its eight configs before any H2 run. Every number below is
a run of a config under `experiments/h2/`, exported to `experiments/h2/results/`.
`experiments/h2/compare.py` reads those exports, computes each run's threshold block again
from its exported rows (as an import does) and writes
`experiments/h2/results/comparisons.json`; the tables between the markers are what
`compare.py --markdown` prints from it, and `tests/unit/test_thesis_numbers_h2.py` holds
the tables, the prose and every cited run to the exports.

- **The costs are assumptions** (open question 9): `C_FS : C_FC` of 1, 2, 5 and 10 to 1,
  a false continue costing 1, and in the extension a review cost of 0.1, 0.2 or 0.5. A
  loss is per stop-or-continue item, in units of a false continue.
- **Scores** are each model's calibrated scores (isotonic, ADR-0031): the built-ins'
  calibrations were fitted on the frozen benchmark's train split, the trained models' on
  their own val split, the split the thresholds are chosen on. A selection reads the
  model's H1 val run and scores nothing; its final run scores test through the worker's
  pipeline and applies what the selection froze.
- **Judged items.** Losses, false stops and false continues count the items whose gold
  label is INTERESTED or DISENGAGED; a guard's item keeps its decision under every policy
  and is counted apart; the gold-UNCERTAIN items each policy forced to a decision are
  reported apart. Intervals are 95%: Wilson for rates, a percentile bootstrap of 2,000
  resamples (seed 0) for losses and paired differences. "Candidates tied" counts the
  candidates tied with a choice on the objective that chose it (its val loss, or its val
  accuracy), itself included. Thresholds and bands show four places; every other figure is
  the four-place value its run stores, rounded to three places for display.
- `wts-calls` v0 is **provisional**: written and labelled by models, kept where two blind
  model labellers agreed; every number from it is provisional until two people annotate
  the version that replaces it.

<!-- h2-tables:begin (generated: experiments/h2/compare.py --markdown) -->
### `wts-synthetic` v1

`wts-synthetic` v1. Val: 17 items, 8 of them stop-or-continue (3 INTERESTED, 5 DISENGAGED), 2 of those decided by a guard. Test: 23 items, 10 stop-or-continue (4 INTERESTED, 6 DISENGAGED), 2 of those decided by a guard (under every policy: 0 false stops, 0 false continues, 0 reviews), and 13 gold UNCERTAIN. The committed runs read its test split 13 times, each a method's first look or a reproduction of one (a floor: a read with no committed export is not counted).

| Model | H1 val run read | Selection run | Final run | Candidate thresholds | Test rows equal H1's |
|---|---|---|---|---|---|
| `baseline` | `01a20135-c134-75fe-99a9-524e84544860` | `01a20297-9300-77b0-8cd1-ad7736995f4b` | `01a20297-9851-7409-b366-eab826cfdc8c` | 6 | yes |
| `zeroshot` direct | `01a20135-c7cc-70be-9ca7-b40e35c1c94e` | `01a20297-b802-7580-954f-0de580cf92fe` | `01a20297-c0d1-76a6-9a90-e3e738492b79` | 5 | yes |
| `h1-synthetic-tfidf` v1 | `01a20136-24fe-776b-8f52-00178e8ec1e5` | `01a20297-c5e6-7422-8a8e-cbff7408732c` | `01a20297-c645-73b9-89de-8cd4a28cbce7` | 5 | yes |
| `h1-synthetic-setfit` multilingual-i20-s1 | `01a20136-30b7-7303-9b2f-c31d0acb457e` | `01a20297-caad-75ed-a4dc-56235312a4f3` | `01a20297-d556-7493-b71a-646f10886cd6` | 5 | yes |

Primary analysis (two-way), `wts-synthetic` v1:

| Model | C_FS : C_FC | Chosen by | Threshold | Val loss (candidates tied) | Test loss [95%] | False stops | False continues | Gold UNCERTAIN forced | Loss minus accuracy [95%] | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| `baseline` | 1:1 | loss | 0.4496 | 0.000 (1) | 0.100 [0.000, 0.300] | 0/4: 0.000 [0.000, 0.490] | 1/6: 0.167 [0.030, 0.564] | 11/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` | 1:1 | accuracy | 0.4496 | 0.000 (1) | 0.100 [0.000, 0.300] | 0/4: 0.000 [0.000, 0.490] | 1/6: 0.167 [0.030, 0.564] | 11/13 |  |  |
| `baseline` | 2:1 | loss | 0.4496 | 0.000 (1) | 0.100 [0.000, 0.300] | 0/4: 0.000 [0.000, 0.490] | 1/6: 0.167 [0.030, 0.564] | 11/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` | 2:1 | accuracy | 0.4496 | 0.000 (1) | 0.100 [0.000, 0.300] | 0/4: 0.000 [0.000, 0.490] | 1/6: 0.167 [0.030, 0.564] | 11/13 |  |  |
| `baseline` | 5:1 | loss | 0.4496 | 0.000 (1) | 0.100 [0.000, 0.300] | 0/4: 0.000 [0.000, 0.490] | 1/6: 0.167 [0.030, 0.564] | 11/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` | 5:1 | accuracy | 0.4496 | 0.000 (1) | 0.100 [0.000, 0.300] | 0/4: 0.000 [0.000, 0.490] | 1/6: 0.167 [0.030, 0.564] | 11/13 |  |  |
| `baseline` | 10:1 | loss | 0.4496 | 0.000 (1) | 0.100 [0.000, 0.300] | 0/4: 0.000 [0.000, 0.490] | 1/6: 0.167 [0.030, 0.564] | 11/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` | 10:1 | accuracy | 0.4496 | 0.000 (1) | 0.100 [0.000, 0.300] | 0/4: 0.000 [0.000, 0.490] | 1/6: 0.167 [0.030, 0.564] | 11/13 |  |  |
| `zeroshot` direct | 1:1 | loss | 0.8446 | 0.000 (2) | 0.100 [0.000, 0.300] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 11/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct | 1:1 | accuracy | 0.8446 | 0.000 (2) | 0.100 [0.000, 0.300] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 11/13 |  |  |
| `zeroshot` direct | 2:1 | loss | 0.8446 | 0.000 (2) | 0.200 [0.000, 0.600] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 11/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct | 2:1 | accuracy | 0.8446 | 0.000 (2) | 0.200 [0.000, 0.600] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 11/13 |  |  |
| `zeroshot` direct | 5:1 | loss | 0.8446 | 0.000 (2) | 0.500 [0.000, 1.500] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 11/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct | 5:1 | accuracy | 0.8446 | 0.000 (2) | 0.500 [0.000, 1.500] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 11/13 |  |  |
| `zeroshot` direct | 10:1 | loss | 0.8446 | 0.000 (2) | 1.000 [0.000, 3.000] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 11/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct | 10:1 | accuracy | 0.8446 | 0.000 (2) | 1.000 [0.000, 3.000] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 11/13 |  |  |
| `h1-synthetic-tfidf` v1 | 1:1 | loss | 0.5625 | 0.125 (2) | 0.200 [0.000, 0.500] | 2/4: 0.500 [0.150, 0.850] | 0/6: 0.000 [0.000, 0.390] | 11/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-tfidf` v1 | 1:1 | accuracy | 0.5625 | 0.125 (2) | 0.200 [0.000, 0.500] | 2/4: 0.500 [0.150, 0.850] | 0/6: 0.000 [0.000, 0.390] | 11/13 |  |  |
| `h1-synthetic-tfidf` v1 | 2:1 | loss | 0.3333 | 0.125 (1) | 0.100 [0.000, 0.300] | 0/4: 0.000 [0.000, 0.490] | 1/6: 0.167 [0.030, 0.564] | 11/13 | -0.300 [-0.900, 0.200] | **inconclusive** |
| `h1-synthetic-tfidf` v1 | 2:1 | accuracy | 0.5625 | 0.250 (2) | 0.400 [0.000, 1.000] | 2/4: 0.500 [0.150, 0.850] | 0/6: 0.000 [0.000, 0.390] | 11/13 |  |  |
| `h1-synthetic-tfidf` v1 | 5:1 | loss | 0.3333 | 0.125 (1) | 0.100 [0.000, 0.300] | 0/4: 0.000 [0.000, 0.490] | 1/6: 0.167 [0.030, 0.564] | 11/13 | -0.900 [-2.400, 0.200] | **inconclusive** |
| `h1-synthetic-tfidf` v1 | 5:1 | accuracy | 0.5625 | 0.625 (2) | 1.000 [0.000, 2.500] | 2/4: 0.500 [0.150, 0.850] | 0/6: 0.000 [0.000, 0.390] | 11/13 |  |  |
| `h1-synthetic-tfidf` v1 | 10:1 | loss | 0.3333 | 0.125 (1) | 0.100 [0.000, 0.300] | 0/4: 0.000 [0.000, 0.490] | 1/6: 0.167 [0.030, 0.564] | 11/13 | -1.900 [-4.900, 0.200] | **inconclusive** |
| `h1-synthetic-tfidf` v1 | 10:1 | accuracy | 0.5625 | 1.250 (2) | 2.000 [0.000, 5.000] | 2/4: 0.500 [0.150, 0.850] | 0/6: 0.000 [0.000, 0.390] | 11/13 |  |  |
| `h1-synthetic-setfit` multilingual-i20-s1 | 1:1 | loss | 0.5417 | 0.000 (1) | 0.100 [0.000, 0.300] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 11/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-setfit` multilingual-i20-s1 | 1:1 | accuracy | 0.5417 | 0.000 (1) | 0.100 [0.000, 0.300] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 11/13 |  |  |
| `h1-synthetic-setfit` multilingual-i20-s1 | 2:1 | loss | 0.5417 | 0.000 (1) | 0.200 [0.000, 0.600] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 11/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-setfit` multilingual-i20-s1 | 2:1 | accuracy | 0.5417 | 0.000 (1) | 0.200 [0.000, 0.600] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 11/13 |  |  |
| `h1-synthetic-setfit` multilingual-i20-s1 | 5:1 | loss | 0.5417 | 0.000 (1) | 0.500 [0.000, 1.500] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 11/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-setfit` multilingual-i20-s1 | 5:1 | accuracy | 0.5417 | 0.000 (1) | 0.500 [0.000, 1.500] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 11/13 |  |  |
| `h1-synthetic-setfit` multilingual-i20-s1 | 10:1 | loss | 0.5417 | 0.000 (1) | 1.000 [0.000, 3.000] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 11/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-setfit` multilingual-i20-s1 | 10:1 | accuracy | 0.5417 | 0.000 (1) | 1.000 [0.000, 3.000] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 11/13 |  |  |

Extension (three-way), `wts-synthetic` v1:

| Model | C_FS : C_FC | Review cost | Band by loss | Test loss [95%]; reviews | Gold UNCERTAIN forced / reviewed | Band by accuracy | Test loss [95%]; reviews | Gold UNCERTAIN forced / reviewed | Loss minus accuracy [95%] | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| `baseline` | 1:1 | 0.1 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` | 1:1 | 0.2 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` | 1:1 | 0.5 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` | 2:1 | 0.1 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` | 2:1 | 0.2 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` | 2:1 | 0.5 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` | 5:1 | 0.1 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` | 5:1 | 0.2 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` | 5:1 | 0.5 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` | 10:1 | 0.1 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` | 10:1 | 0.2 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` | 10:1 | 0.5 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.4496 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct | 1:1 | 0.1 | 0.8446 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.8446 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct | 1:1 | 0.2 | 0.8446 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.8446 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct | 1:1 | 0.5 | 0.8446 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.8446 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct | 2:1 | 0.1 | 0.8446 | 0.200 [0.000, 0.600]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.8446 | 0.200 [0.000, 0.600]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct | 2:1 | 0.2 | 0.8446 | 0.200 [0.000, 0.600]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.8446 | 0.200 [0.000, 0.600]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct | 2:1 | 0.5 | 0.8446 | 0.200 [0.000, 0.600]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.8446 | 0.200 [0.000, 0.600]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct | 5:1 | 0.1 | 0.8446 | 0.500 [0.000, 1.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.8446 | 0.500 [0.000, 1.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct | 5:1 | 0.2 | 0.8446 | 0.500 [0.000, 1.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.8446 | 0.500 [0.000, 1.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct | 5:1 | 0.5 | 0.8446 | 0.500 [0.000, 1.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.8446 | 0.500 [0.000, 1.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct | 10:1 | 0.1 | 0.8446 | 1.000 [0.000, 3.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.8446 | 1.000 [0.000, 3.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct | 10:1 | 0.2 | 0.8446 | 1.000 [0.000, 3.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.8446 | 1.000 [0.000, 3.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct | 10:1 | 0.5 | 0.8446 | 1.000 [0.000, 3.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.8446 | 1.000 [0.000, 3.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-tfidf` v1 | 1:1 | 0.1 | [0.3333, 0.5625) | 0.030 [0.010, 0.060]; 3/10: 0.300 [0.108, 0.603] | 5/13 / 8/13 | 0.5625 | 0.200 [0.000, 0.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | -0.170 [-0.440, 0.020] | **inconclusive** |
| `h1-synthetic-tfidf` v1 | 1:1 | 0.2 | [0.3333, 0.5625) | 0.060 [0.020, 0.120]; 3/10: 0.300 [0.108, 0.603] | 5/13 / 8/13 | 0.5625 | 0.200 [0.000, 0.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | -0.140 [-0.380, 0.040] | **inconclusive** |
| `h1-synthetic-tfidf` v1 | 1:1 | 0.5 | 0.5625 | 0.200 [0.000, 0.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.5625 | 0.200 [0.000, 0.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-tfidf` v1 | 2:1 | 0.1 | [0.3333, 0.5625) | 0.030 [0.010, 0.060]; 3/10: 0.300 [0.108, 0.603] | 5/13 / 8/13 | 0.5625 | 0.400 [0.000, 1.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | -0.370 [-0.940, 0.020] | **inconclusive** |
| `h1-synthetic-tfidf` v1 | 2:1 | 0.2 | [0.3333, 0.5625) | 0.060 [0.020, 0.120]; 3/10: 0.300 [0.108, 0.603] | 5/13 / 8/13 | 0.5625 | 0.400 [0.000, 1.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | -0.340 [-0.880, 0.040] | **inconclusive** |
| `h1-synthetic-tfidf` v1 | 2:1 | 0.5 | [0.3333, 0.5625) | 0.150 [0.050, 0.300]; 3/10: 0.300 [0.108, 0.603] | 5/13 / 8/13 | 0.5625 | 0.400 [0.000, 1.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | -0.250 [-0.700, 0.100] | **inconclusive** |
| `h1-synthetic-tfidf` v1 | 5:1 | 0.1 | [0.3333, 0.5625) | 0.030 [0.010, 0.060]; 3/10: 0.300 [0.108, 0.603] | 5/13 / 8/13 | 0.5625 | 1.000 [0.000, 2.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | -0.970 [-2.440, 0.020] | **inconclusive** |
| `h1-synthetic-tfidf` v1 | 5:1 | 0.2 | [0.3333, 0.5625) | 0.060 [0.020, 0.120]; 3/10: 0.300 [0.108, 0.603] | 5/13 / 8/13 | 0.5625 | 1.000 [0.000, 2.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | -0.940 [-2.380, 0.040] | **inconclusive** |
| `h1-synthetic-tfidf` v1 | 5:1 | 0.5 | [0.3333, 0.5625) | 0.150 [0.050, 0.300]; 3/10: 0.300 [0.108, 0.603] | 5/13 / 8/13 | 0.5625 | 1.000 [0.000, 2.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | -0.850 [-2.200, 0.100] | **inconclusive** |
| `h1-synthetic-tfidf` v1 | 10:1 | 0.1 | [0.3333, 0.5625) | 0.030 [0.010, 0.060]; 3/10: 0.300 [0.108, 0.603] | 5/13 / 8/13 | 0.5625 | 2.000 [0.000, 5.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | -1.970 [-4.940, 0.020] | **inconclusive** |
| `h1-synthetic-tfidf` v1 | 10:1 | 0.2 | [0.3333, 0.5625) | 0.060 [0.020, 0.120]; 3/10: 0.300 [0.108, 0.603] | 5/13 / 8/13 | 0.5625 | 2.000 [0.000, 5.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | -1.940 [-4.880, 0.040] | **inconclusive** |
| `h1-synthetic-tfidf` v1 | 10:1 | 0.5 | [0.3333, 0.5625) | 0.150 [0.050, 0.300]; 3/10: 0.300 [0.108, 0.603] | 5/13 / 8/13 | 0.5625 | 2.000 [0.000, 5.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | -1.850 [-4.700, 0.100] | **inconclusive** |
| `h1-synthetic-setfit` multilingual-i20-s1 | 1:1 | 0.1 | 0.5417 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.5417 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-setfit` multilingual-i20-s1 | 1:1 | 0.2 | 0.5417 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.5417 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-setfit` multilingual-i20-s1 | 1:1 | 0.5 | 0.5417 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.5417 | 0.100 [0.000, 0.300]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-setfit` multilingual-i20-s1 | 2:1 | 0.1 | 0.5417 | 0.200 [0.000, 0.600]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.5417 | 0.200 [0.000, 0.600]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-setfit` multilingual-i20-s1 | 2:1 | 0.2 | 0.5417 | 0.200 [0.000, 0.600]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.5417 | 0.200 [0.000, 0.600]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-setfit` multilingual-i20-s1 | 2:1 | 0.5 | 0.5417 | 0.200 [0.000, 0.600]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.5417 | 0.200 [0.000, 0.600]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-setfit` multilingual-i20-s1 | 5:1 | 0.1 | 0.5417 | 0.500 [0.000, 1.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.5417 | 0.500 [0.000, 1.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-setfit` multilingual-i20-s1 | 5:1 | 0.2 | 0.5417 | 0.500 [0.000, 1.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.5417 | 0.500 [0.000, 1.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-setfit` multilingual-i20-s1 | 5:1 | 0.5 | 0.5417 | 0.500 [0.000, 1.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.5417 | 0.500 [0.000, 1.500]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-setfit` multilingual-i20-s1 | 10:1 | 0.1 | 0.5417 | 1.000 [0.000, 3.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.5417 | 1.000 [0.000, 3.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-setfit` multilingual-i20-s1 | 10:1 | 0.2 | 0.5417 | 1.000 [0.000, 3.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.5417 | 1.000 [0.000, 3.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-synthetic-setfit` multilingual-i20-s1 | 10:1 | 0.5 | 0.5417 | 1.000 [0.000, 3.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.5417 | 1.000 [0.000, 3.000]; 0/10: 0.000 [0.000, 0.278] | 11/13 / 2/13 | 0.000 [0.000, 0.000] | **inconclusive** |

The analytic row (a comparison, no verdict), `wts-synthetic` v1:

| Model | C_FS : C_FC | Analytic threshold | Test loss [95%] | False stops | False continues | Judged items at the threshold | Analytic minus accuracy-chosen [95%] |
|---|---|---|---|---|---|---|---|
| `baseline` | 1:1 | 0.5000 | 0.100 [0.000, 0.300] | 0/4: 0.000 [0.000, 0.490] | 1/6: 0.167 [0.030, 0.564] | 4 | 0.000 [0.000, 0.000] |
| `baseline` | 2:1 | 0.3333 | 0.100 [0.000, 0.300] | 0/4: 0.000 [0.000, 0.490] | 1/6: 0.167 [0.030, 0.564] | 0 | 0.000 [0.000, 0.000] |
| `baseline` | 5:1 | 0.1667 | 0.200 [0.000, 0.500] | 0/4: 0.000 [0.000, 0.490] | 2/6: 0.333 [0.097, 0.700] | 0 | 0.100 [0.000, 0.300] |
| `baseline` | 10:1 | 0.0909 | 0.200 [0.000, 0.500] | 0/4: 0.000 [0.000, 0.490] | 2/6: 0.333 [0.097, 0.700] | 0 | 0.100 [0.000, 0.300] |
| `zeroshot` direct | 1:1 | 0.5000 | 0.200 [0.000, 0.500] | 0/4: 0.000 [0.000, 0.490] | 2/6: 0.333 [0.097, 0.700] | 0 | 0.100 [-0.200, 0.400] |
| `zeroshot` direct | 2:1 | 0.3333 | 0.200 [0.000, 0.500] | 0/4: 0.000 [0.000, 0.490] | 2/6: 0.333 [0.097, 0.700] | 0 | 0.000 [-0.500, 0.400] |
| `zeroshot` direct | 5:1 | 0.1667 | 0.400 [0.100, 0.700] | 0/4: 0.000 [0.000, 0.490] | 4/6: 0.667 [0.300, 0.903] | 0 | -0.100 [-1.300, 0.700] |
| `zeroshot` direct | 10:1 | 0.0909 | 0.400 [0.100, 0.700] | 0/4: 0.000 [0.000, 0.490] | 4/6: 0.667 [0.300, 0.903] | 0 | -0.600 [-2.800, 0.700] |
| `h1-synthetic-tfidf` v1 | 1:1 | 0.5000 | 0.100 [0.000, 0.300] | 0/4: 0.000 [0.000, 0.490] | 1/6: 0.167 [0.030, 0.564] | 2 | -0.100 [-0.400, 0.200] |
| `h1-synthetic-tfidf` v1 | 2:1 | 0.3333 | 0.100 [0.000, 0.300] | 0/4: 0.000 [0.000, 0.490] | 1/6: 0.167 [0.030, 0.564] | 0 | -0.300 [-0.900, 0.200] |
| `h1-synthetic-tfidf` v1 | 5:1 | 0.1667 | 0.400 [0.100, 0.700] | 0/4: 0.000 [0.000, 0.490] | 4/6: 0.667 [0.300, 0.903] | 0 | -0.600 [-2.200, 0.600] |
| `h1-synthetic-tfidf` v1 | 10:1 | 0.0909 | 0.400 [0.100, 0.700] | 0/4: 0.000 [0.000, 0.490] | 4/6: 0.667 [0.300, 0.903] | 0 | -1.600 [-4.700, 0.600] |
| `h1-synthetic-setfit` multilingual-i20-s1 | 1:1 | 0.5000 | 0.100 [0.000, 0.300] | 1/4: 0.250 [0.046, 0.699] | 0/6: 0.000 [0.000, 0.390] | 0 | 0.000 [0.000, 0.000] |
| `h1-synthetic-setfit` multilingual-i20-s1 | 2:1 | 0.3333 | 0.200 [0.000, 0.500] | 0/4: 0.000 [0.000, 0.490] | 2/6: 0.333 [0.097, 0.700] | 0 | 0.000 [-0.500, 0.400] |
| `h1-synthetic-setfit` multilingual-i20-s1 | 5:1 | 0.1667 | 0.300 [0.000, 0.600] | 0/4: 0.000 [0.000, 0.490] | 3/6: 0.500 [0.188, 0.812] | 0 | -0.200 [-1.400, 0.600] |
| `h1-synthetic-setfit` multilingual-i20-s1 | 10:1 | 0.0909 | 0.300 [0.000, 0.600] | 0/4: 0.000 [0.000, 0.490] | 3/6: 0.500 [0.188, 0.812] | 0 | -0.700 [-2.900, 0.600] |

### `wts-calls` v0, **provisional**

`wts-calls` v0, **provisional**. Val: 48 items, 24 of them stop-or-continue (10 INTERESTED, 14 DISENGAGED), 6 of those decided by a guard. Test: 96 items, 51 stop-or-continue (21 INTERESTED, 30 DISENGAGED), 12 of those decided by a guard (under every policy: 0 false stops, 0 false continues, 0 reviews), and 45 gold UNCERTAIN. The committed runs read its test split 8 times, each a method's first look or a reproduction of one (a floor: a read with no committed export is not counted).

| Model | H1 val run read | Selection run | Final run | Candidate thresholds | Test rows equal H1's |
|---|---|---|---|---|---|
| `baseline` (provisional) | `01a20135-e4ab-72f8-97a6-319c7522fd7f` | `01a20297-efc8-76bd-b2f6-3be7f86e9ef8` | `01a20297-f3e1-7320-8e8c-b1c97d889bfe` | 6 | yes |
| `zeroshot` direct (provisional) | `01a20135-f4b9-71b0-9a85-7b4e0c04bc4f` | `01a20297-f931-7200-8a34-caf690187672` | `01a20298-0fb0-72e7-a78b-982996ca5e18` | 11 | yes |
| `h1-calls-tfidf` v1 (provisional) | `01a20136-4955-72d0-893e-d48f10928a30` | `01a20298-14bc-72f7-afd6-412d6fccaddf` | `01a20298-158a-70ca-aae4-83975dd3aa23` | 6 | yes |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | `01a20136-4bde-7272-b7b8-2d7a2bd25ad5` | `01a20298-1a19-7073-9ff9-ffaa1ecac057` | `01a20298-1d20-7356-825e-465db3dd5b98` | 4 | yes |

Primary analysis (two-way), `wts-calls` v0, **provisional**:

| Model | C_FS : C_FC | Chosen by | Threshold | Val loss (candidates tied) | Test loss [95%] | False stops | False continues | Gold UNCERTAIN forced | Loss minus accuracy [95%] | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| `baseline` (provisional) | 1:1 | loss | 0.8833 | 0.208 (2) | 0.216 [0.118, 0.333] | 10/21: 0.476 [0.283, 0.676] | 1/30: 0.033 [0.006, 0.167] | 33/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` (provisional) | 1:1 | accuracy | 0.8833 | 0.208 (2) | 0.216 [0.118, 0.333] | 10/21: 0.476 [0.283, 0.676] | 1/30: 0.033 [0.006, 0.167] | 33/45 |  |  |
| `baseline` (provisional) | 2:1 | loss | 0.3991 | 0.250 (1) | 0.333 [0.216, 0.471] | 0/21: 0.000 [0.000, 0.155] | 17/30: 0.567 [0.392, 0.726] | 33/45 | -0.078 [-0.372, 0.196] | **inconclusive** |
| `baseline` (provisional) | 2:1 | accuracy | 0.8833 | 0.375 (2) | 0.412 [0.196, 0.647] | 10/21: 0.476 [0.283, 0.676] | 1/30: 0.033 [0.006, 0.167] | 33/45 |  |  |
| `baseline` (provisional) | 5:1 | loss | 0.3991 | 0.250 (1) | 0.333 [0.216, 0.471] | 0/21: 0.000 [0.000, 0.155] | 17/30: 0.567 [0.392, 0.726] | 33/45 | -0.667 [-1.274, -0.098] | **supported** |
| `baseline` (provisional) | 5:1 | accuracy | 0.8833 | 0.875 (2) | 1.000 [0.490, 1.588] | 10/21: 0.476 [0.283, 0.676] | 1/30: 0.033 [0.006, 0.167] | 33/45 |  |  |
| `baseline` (provisional) | 10:1 | loss | 0.3991 | 0.250 (1) | 0.333 [0.216, 0.471] | 0/21: 0.000 [0.000, 0.155] | 17/30: 0.567 [0.392, 0.726] | 33/45 | -1.647 [-2.843, -0.569] | **supported** |
| `baseline` (provisional) | 10:1 | accuracy | 0.8833 | 1.708 (2) | 1.980 [0.980, 3.157] | 10/21: 0.476 [0.283, 0.676] | 1/30: 0.033 [0.006, 0.167] | 33/45 |  |  |
| `zeroshot` direct (provisional) | 1:1 | loss | 0.7797 | 0.125 (2) | 0.157 [0.059, 0.255] | 5/21: 0.238 [0.106, 0.451] | 3/30: 0.100 [0.035, 0.256] | 33/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct (provisional) | 1:1 | accuracy | 0.7797 | 0.125 (2) | 0.157 [0.059, 0.255] | 5/21: 0.238 [0.106, 0.451] | 3/30: 0.100 [0.035, 0.256] | 33/45 |  |  |
| `zeroshot` direct (provisional) | 2:1 | loss | 0.7797 | 0.208 (1) | 0.255 [0.098, 0.431] | 5/21: 0.238 [0.106, 0.451] | 3/30: 0.100 [0.035, 0.256] | 33/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct (provisional) | 2:1 | accuracy | 0.7797 | 0.208 (2) | 0.255 [0.098, 0.431] | 5/21: 0.238 [0.106, 0.451] | 3/30: 0.100 [0.035, 0.256] | 33/45 |  |  |
| `zeroshot` direct (provisional) | 5:1 | loss | 0.4167 | 0.292 (1) | 0.314 [0.196, 0.451] | 0/21: 0.000 [0.000, 0.155] | 16/30: 0.533 [0.361, 0.698] | 33/45 | -0.235 [-0.706, 0.176] | **inconclusive** |
| `zeroshot` direct (provisional) | 5:1 | accuracy | 0.7797 | 0.458 (2) | 0.549 [0.176, 0.981] | 5/21: 0.238 [0.106, 0.451] | 3/30: 0.100 [0.035, 0.256] | 33/45 |  |  |
| `zeroshot` direct (provisional) | 10:1 | loss | 0.4167 | 0.292 (1) | 0.314 [0.196, 0.451] | 0/21: 0.000 [0.000, 0.155] | 16/30: 0.533 [0.361, 0.698] | 33/45 | -0.726 [-1.647, 0.059] | **inconclusive** |
| `zeroshot` direct (provisional) | 10:1 | accuracy | 0.7797 | 0.875 (2) | 1.039 [0.275, 1.961] | 5/21: 0.238 [0.106, 0.451] | 3/30: 0.100 [0.035, 0.256] | 33/45 |  |  |
| `h1-calls-tfidf` v1 (provisional) | 1:1 | loss | 0.5625 | 0.042 (2) | 0.098 [0.020, 0.176] | 5/21: 0.238 [0.106, 0.451] | 0/30: 0.000 [0.000, 0.114] | 33/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-tfidf` v1 (provisional) | 1:1 | accuracy | 0.5625 | 0.042 (2) | 0.098 [0.020, 0.176] | 5/21: 0.238 [0.106, 0.451] | 0/30: 0.000 [0.000, 0.114] | 33/45 |  |  |
| `h1-calls-tfidf` v1 (provisional) | 2:1 | loss | 0.2500 | 0.042 (1) | 0.118 [0.020, 0.235] | 1/21: 0.048 [0.009, 0.227] | 4/30: 0.133 [0.053, 0.297] | 33/45 | -0.078 [-0.255, 0.078] | **inconclusive** |
| `h1-calls-tfidf` v1 (provisional) | 2:1 | accuracy | 0.5625 | 0.083 (2) | 0.196 [0.039, 0.353] | 5/21: 0.238 [0.106, 0.451] | 0/30: 0.000 [0.000, 0.114] | 33/45 |  |  |
| `h1-calls-tfidf` v1 (provisional) | 5:1 | loss | 0.2500 | 0.042 (1) | 0.176 [0.020, 0.412] | 1/21: 0.048 [0.009, 0.227] | 4/30: 0.133 [0.053, 0.297] | 33/45 | -0.314 [-0.706, 0.020] | **inconclusive** |
| `h1-calls-tfidf` v1 (provisional) | 5:1 | accuracy | 0.5625 | 0.208 (2) | 0.490 [0.098, 0.882] | 5/21: 0.238 [0.106, 0.451] | 0/30: 0.000 [0.000, 0.114] | 33/45 |  |  |
| `h1-calls-tfidf` v1 (provisional) | 10:1 | loss | 0.2500 | 0.042 (1) | 0.275 [0.020, 0.706] | 1/21: 0.048 [0.009, 0.227] | 4/30: 0.133 [0.053, 0.297] | 33/45 | -0.706 [-1.490, -0.078] | **supported** |
| `h1-calls-tfidf` v1 (provisional) | 10:1 | accuracy | 0.5625 | 0.417 (2) | 0.980 [0.196, 1.765] | 5/21: 0.238 [0.106, 0.451] | 0/30: 0.000 [0.000, 0.114] | 33/45 |  |  |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 1:1 | loss | 0.7353 | 0.000 (2) | 0.020 [0.000, 0.059] | 1/21: 0.048 [0.009, 0.227] | 0/30: 0.000 [0.000, 0.114] | 33/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 1:1 | accuracy | 0.7353 | 0.000 (2) | 0.020 [0.000, 0.059] | 1/21: 0.048 [0.009, 0.227] | 0/30: 0.000 [0.000, 0.114] | 33/45 |  |  |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 2:1 | loss | 0.7353 | 0.000 (2) | 0.039 [0.000, 0.118] | 1/21: 0.048 [0.009, 0.227] | 0/30: 0.000 [0.000, 0.114] | 33/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 2:1 | accuracy | 0.7353 | 0.000 (2) | 0.039 [0.000, 0.118] | 1/21: 0.048 [0.009, 0.227] | 0/30: 0.000 [0.000, 0.114] | 33/45 |  |  |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 5:1 | loss | 0.7353 | 0.000 (2) | 0.098 [0.000, 0.294] | 1/21: 0.048 [0.009, 0.227] | 0/30: 0.000 [0.000, 0.114] | 33/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 5:1 | accuracy | 0.7353 | 0.000 (2) | 0.098 [0.000, 0.294] | 1/21: 0.048 [0.009, 0.227] | 0/30: 0.000 [0.000, 0.114] | 33/45 |  |  |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 10:1 | loss | 0.7353 | 0.000 (2) | 0.196 [0.000, 0.588] | 1/21: 0.048 [0.009, 0.227] | 0/30: 0.000 [0.000, 0.114] | 33/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 10:1 | accuracy | 0.7353 | 0.000 (2) | 0.196 [0.000, 0.588] | 1/21: 0.048 [0.009, 0.227] | 0/30: 0.000 [0.000, 0.114] | 33/45 |  |  |

Extension (three-way), `wts-calls` v0, **provisional**:

| Model | C_FS : C_FC | Review cost | Band by loss | Test loss [95%]; reviews | Gold UNCERTAIN forced / reviewed | Band by accuracy | Test loss [95%]; reviews | Gold UNCERTAIN forced / reviewed | Loss minus accuracy [95%] | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| `baseline` (provisional) | 1:1 | 0.1 | [0.3991, 0.8833) | 0.071 [0.041, 0.116]; 26/51: 0.510 [0.377, 0.641] | 9/45 / 36/45 | 0.8833 | 0.216 [0.118, 0.333]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.145 [-0.253, -0.047] | **supported** |
| `baseline` (provisional) | 1:1 | 0.2 | [0.3991, 0.8833) | 0.122 [0.082, 0.169]; 26/51: 0.510 [0.377, 0.641] | 9/45 / 36/45 | 0.8833 | 0.216 [0.118, 0.333]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.094 [-0.196, 0.000] | **inconclusive** |
| `baseline` (provisional) | 1:1 | 0.5 | 0.8833 | 0.216 [0.118, 0.333]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.8833 | 0.216 [0.118, 0.333]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `baseline` (provisional) | 2:1 | 0.1 | [0.3991, 0.8833) | 0.071 [0.041, 0.116]; 26/51: 0.510 [0.377, 0.641] | 9/45 / 36/45 | 0.8833 | 0.412 [0.196, 0.647]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.341 [-0.567, -0.145] | **supported** |
| `baseline` (provisional) | 2:1 | 0.2 | [0.3991, 0.8833) | 0.122 [0.082, 0.169]; 26/51: 0.510 [0.377, 0.641] | 9/45 / 36/45 | 0.8833 | 0.412 [0.196, 0.647]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.290 [-0.506, -0.094] | **supported** |
| `baseline` (provisional) | 2:1 | 0.5 | [0.3991, 0.8833) | 0.275 [0.196, 0.353]; 26/51: 0.510 [0.377, 0.641] | 9/45 / 36/45 | 0.8833 | 0.412 [0.196, 0.647]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.137 [-0.333, 0.049] | **inconclusive** |
| `baseline` (provisional) | 5:1 | 0.1 | [0.3991, 0.8833) | 0.071 [0.041, 0.116]; 26/51: 0.510 [0.377, 0.641] | 9/45 / 36/45 | 0.8833 | 1.000 [0.490, 1.588]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.929 [-1.508, -0.439] | **supported** |
| `baseline` (provisional) | 5:1 | 0.2 | [0.3991, 0.8833) | 0.122 [0.082, 0.169]; 26/51: 0.510 [0.377, 0.641] | 9/45 / 36/45 | 0.8833 | 1.000 [0.490, 1.588]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.878 [-1.447, -0.388] | **supported** |
| `baseline` (provisional) | 5:1 | 0.5 | [0.3991, 0.8833) | 0.275 [0.196, 0.353]; 26/51: 0.510 [0.377, 0.641] | 9/45 / 36/45 | 0.8833 | 1.000 [0.490, 1.588]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.726 [-1.265, -0.235] | **supported** |
| `baseline` (provisional) | 10:1 | 0.1 | [0.3991, 0.8833) | 0.071 [0.041, 0.116]; 26/51: 0.510 [0.377, 0.641] | 9/45 / 36/45 | 0.8833 | 1.980 [0.980, 3.157]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -1.910 [-3.076, -0.929] | **supported** |
| `baseline` (provisional) | 10:1 | 0.2 | [0.3991, 0.8833) | 0.122 [0.082, 0.169]; 26/51: 0.510 [0.377, 0.641] | 9/45 / 36/45 | 0.8833 | 1.980 [0.980, 3.157]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -1.859 [-3.016, -0.878] | **supported** |
| `baseline` (provisional) | 10:1 | 0.5 | [0.3991, 0.8833) | 0.275 [0.196, 0.353]; 26/51: 0.510 [0.377, 0.641] | 9/45 / 36/45 | 0.8833 | 1.980 [0.980, 3.157]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -1.706 [-2.833, -0.726] | **supported** |
| `zeroshot` direct (provisional) | 1:1 | 0.1 | [0.4167, 0.9392) | 0.065 [0.035, 0.110]; 23/51: 0.451 [0.323, 0.586] | 5/45 / 40/45 | 0.7797 | 0.157 [0.059, 0.255]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.092 [-0.190, -0.010] | **supported** |
| `zeroshot` direct (provisional) | 1:1 | 0.2 | [0.4167, 0.9392) | 0.110 [0.071, 0.161]; 23/51: 0.451 [0.323, 0.586] | 5/45 / 40/45 | 0.7797 | 0.157 [0.059, 0.255]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.047 [-0.145, 0.035] | **inconclusive** |
| `zeroshot` direct (provisional) | 1:1 | 0.5 | 0.7797 | 0.157 [0.059, 0.255]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.7797 | 0.157 [0.059, 0.255]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `zeroshot` direct (provisional) | 2:1 | 0.1 | [0.4167, 0.9392) | 0.065 [0.035, 0.110]; 23/51: 0.451 [0.323, 0.586] | 5/45 / 40/45 | 0.7797 | 0.255 [0.098, 0.431]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.190 [-0.367, -0.039] | **supported** |
| `zeroshot` direct (provisional) | 2:1 | 0.2 | [0.4167, 0.9392) | 0.110 [0.071, 0.161]; 23/51: 0.451 [0.323, 0.586] | 5/45 / 40/45 | 0.7797 | 0.255 [0.098, 0.431]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.145 [-0.318, 0.004] | **inconclusive** |
| `zeroshot` direct (provisional) | 2:1 | 0.5 | [0.4167, 0.7797) | 0.235 [0.157, 0.324]; 18/51: 0.353 [0.236, 0.490] | 9/45 / 36/45 | 0.7797 | 0.255 [0.098, 0.431]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.020 [-0.176, 0.118] | **inconclusive** |
| `zeroshot` direct (provisional) | 5:1 | 0.1 | [0.4167, 0.9392) | 0.065 [0.035, 0.110]; 23/51: 0.451 [0.323, 0.586] | 5/45 / 40/45 | 0.7797 | 0.549 [0.176, 0.981]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.484 [-0.933, -0.108] | **supported** |
| `zeroshot` direct (provisional) | 5:1 | 0.2 | [0.4167, 0.9392) | 0.110 [0.071, 0.161]; 23/51: 0.451 [0.323, 0.586] | 5/45 / 40/45 | 0.7797 | 0.549 [0.176, 0.981]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.439 [-0.886, -0.071] | **supported** |
| `zeroshot` direct (provisional) | 5:1 | 0.5 | [0.4167, 0.7797) | 0.235 [0.157, 0.324]; 18/51: 0.353 [0.236, 0.490] | 9/45 / 36/45 | 0.7797 | 0.549 [0.176, 0.981]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.314 [-0.726, 0.039] | **inconclusive** |
| `zeroshot` direct (provisional) | 10:1 | 0.1 | [0.4167, 0.9392) | 0.065 [0.035, 0.110]; 23/51: 0.451 [0.323, 0.586] | 5/45 / 40/45 | 0.7797 | 1.039 [0.275, 1.961]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.975 [-1.914, -0.206] | **supported** |
| `zeroshot` direct (provisional) | 10:1 | 0.2 | [0.4167, 0.9392) | 0.110 [0.071, 0.161]; 23/51: 0.451 [0.323, 0.586] | 5/45 / 40/45 | 0.7797 | 1.039 [0.275, 1.961]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.929 [-1.863, -0.169] | **supported** |
| `zeroshot` direct (provisional) | 10:1 | 0.5 | [0.4167, 0.7797) | 0.235 [0.157, 0.324]; 18/51: 0.353 [0.236, 0.490] | 9/45 / 36/45 | 0.7797 | 1.039 [0.275, 1.961]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.804 [-1.677, -0.059] | **supported** |
| `h1-calls-tfidf` v1 (provisional) | 1:1 | 0.1 | [0.2500, 0.5625) | 0.035 [0.008, 0.080]; 8/51: 0.157 [0.082, 0.280] | 7/45 / 38/45 | 0.5625 | 0.098 [0.020, 0.176]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.063 [-0.133, -0.006] | **supported** |
| `h1-calls-tfidf` v1 (provisional) | 1:1 | 0.2 | [0.2500, 0.5625) | 0.051 [0.016, 0.098]; 8/51: 0.157 [0.082, 0.280] | 7/45 / 38/45 | 0.5625 | 0.098 [0.020, 0.176]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.047 [-0.110, 0.008] | **inconclusive** |
| `h1-calls-tfidf` v1 (provisional) | 1:1 | 0.5 | 0.5625 | 0.098 [0.020, 0.176]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.5625 | 0.098 [0.020, 0.176]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-tfidf` v1 (provisional) | 2:1 | 0.1 | [0.2500, 0.5625) | 0.055 [0.008, 0.139]; 8/51: 0.157 [0.082, 0.280] | 7/45 / 38/45 | 0.5625 | 0.196 [0.039, 0.353]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.141 [-0.290, -0.025] | **supported** |
| `h1-calls-tfidf` v1 (provisional) | 2:1 | 0.2 | [0.2500, 0.5625) | 0.071 [0.016, 0.161]; 8/51: 0.157 [0.082, 0.280] | 7/45 / 38/45 | 0.5625 | 0.196 [0.039, 0.353]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.126 [-0.267, -0.012] | **supported** |
| `h1-calls-tfidf` v1 (provisional) | 2:1 | 0.5 | [0.2500, 0.5625) | 0.118 [0.039, 0.216]; 8/51: 0.157 [0.082, 0.280] | 7/45 / 38/45 | 0.5625 | 0.196 [0.039, 0.353]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.078 [-0.196, 0.029] | **inconclusive** |
| `h1-calls-tfidf` v1 (provisional) | 5:1 | 0.1 | [0.2500, 0.5625) | 0.114 [0.008, 0.316]; 8/51: 0.157 [0.082, 0.280] | 7/45 / 38/45 | 0.5625 | 0.490 [0.098, 0.882]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.377 [-0.761, -0.084] | **supported** |
| `h1-calls-tfidf` v1 (provisional) | 5:1 | 0.2 | [0.2500, 0.5625) | 0.129 [0.016, 0.337]; 8/51: 0.157 [0.082, 0.280] | 7/45 / 38/45 | 0.5625 | 0.490 [0.098, 0.882]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.361 [-0.737, -0.071] | **supported** |
| `h1-calls-tfidf` v1 (provisional) | 5:1 | 0.5 | [0.2500, 0.5625) | 0.176 [0.039, 0.402]; 8/51: 0.157 [0.082, 0.280] | 7/45 / 38/45 | 0.5625 | 0.490 [0.098, 0.882]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.314 [-0.667, -0.029] | **supported** |
| `h1-calls-tfidf` v1 (provisional) | 10:1 | 0.1 | [0.2500, 0.5625) | 0.212 [0.008, 0.610]; 8/51: 0.157 [0.082, 0.280] | 7/45 / 38/45 | 0.5625 | 0.980 [0.196, 1.765]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.769 [-1.545, -0.182] | **supported** |
| `h1-calls-tfidf` v1 (provisional) | 10:1 | 0.2 | [0.2500, 0.5625) | 0.228 [0.016, 0.631]; 8/51: 0.157 [0.082, 0.280] | 7/45 / 38/45 | 0.5625 | 0.980 [0.196, 1.765]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.753 [-1.522, -0.169] | **supported** |
| `h1-calls-tfidf` v1 (provisional) | 10:1 | 0.5 | [0.2500, 0.5625) | 0.275 [0.039, 0.696]; 8/51: 0.157 [0.082, 0.280] | 7/45 / 38/45 | 0.5625 | 0.980 [0.196, 1.765]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | -0.706 [-1.451, -0.128] | **supported** |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 1:1 | 0.1 | 0.7353 | 0.020 [0.000, 0.059]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.7353 | 0.020 [0.000, 0.059]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 1:1 | 0.2 | 0.7353 | 0.020 [0.000, 0.059]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.7353 | 0.020 [0.000, 0.059]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 1:1 | 0.5 | 0.7353 | 0.020 [0.000, 0.059]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.7353 | 0.020 [0.000, 0.059]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 2:1 | 0.1 | 0.7353 | 0.039 [0.000, 0.118]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.7353 | 0.039 [0.000, 0.118]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 2:1 | 0.2 | 0.7353 | 0.039 [0.000, 0.118]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.7353 | 0.039 [0.000, 0.118]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 2:1 | 0.5 | 0.7353 | 0.039 [0.000, 0.118]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.7353 | 0.039 [0.000, 0.118]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 5:1 | 0.1 | 0.7353 | 0.098 [0.000, 0.294]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.7353 | 0.098 [0.000, 0.294]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 5:1 | 0.2 | 0.7353 | 0.098 [0.000, 0.294]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.7353 | 0.098 [0.000, 0.294]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 5:1 | 0.5 | 0.7353 | 0.098 [0.000, 0.294]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.7353 | 0.098 [0.000, 0.294]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 10:1 | 0.1 | 0.7353 | 0.196 [0.000, 0.588]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.7353 | 0.196 [0.000, 0.588]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 10:1 | 0.2 | 0.7353 | 0.196 [0.000, 0.588]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.7353 | 0.196 [0.000, 0.588]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.000 [0.000, 0.000] | **inconclusive** |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 10:1 | 0.5 | 0.7353 | 0.196 [0.000, 0.588]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.7353 | 0.196 [0.000, 0.588]; 0/51: 0.000 [0.000, 0.070] | 33/45 / 12/45 | 0.000 [0.000, 0.000] | **inconclusive** |

The analytic row (a comparison, no verdict), `wts-calls` v0, **provisional**:

| Model | C_FS : C_FC | Analytic threshold | Test loss [95%] | False stops | False continues | Judged items at the threshold | Analytic minus accuracy-chosen [95%] |
|---|---|---|---|---|---|---|---|
| `baseline` (provisional) | 1:1 | 0.5000 | 0.314 [0.176, 0.451] | 0/21: 0.000 [0.000, 0.155] | 16/30: 0.533 [0.361, 0.698] | 19 | 0.098 [-0.098, 0.294] |
| `baseline` (provisional) | 2:1 | 0.3333 | 0.353 [0.216, 0.490] | 0/21: 0.000 [0.000, 0.155] | 18/30: 0.600 [0.423, 0.754] | 0 | -0.059 [-0.353, 0.235] |
| `baseline` (provisional) | 5:1 | 0.1667 | 0.353 [0.216, 0.490] | 0/21: 0.000 [0.000, 0.155] | 18/30: 0.600 [0.423, 0.754] | 0 | -0.647 [-1.255, -0.059] |
| `baseline` (provisional) | 10:1 | 0.0909 | 0.353 [0.216, 0.490] | 0/21: 0.000 [0.000, 0.155] | 18/30: 0.600 [0.423, 0.754] | 0 | -1.627 [-2.824, -0.549] |
| `zeroshot` direct (provisional) | 1:1 | 0.5000 | 0.314 [0.196, 0.451] | 0/21: 0.000 [0.000, 0.155] | 16/30: 0.533 [0.361, 0.698] | 2 | 0.157 [0.000, 0.314] |
| `zeroshot` direct (provisional) | 2:1 | 0.3333 | 0.314 [0.196, 0.451] | 0/21: 0.000 [0.000, 0.155] | 16/30: 0.533 [0.361, 0.698] | 0 | 0.059 [-0.176, 0.275] |
| `zeroshot` direct (provisional) | 5:1 | 0.1667 | 0.353 [0.216, 0.490] | 0/21: 0.000 [0.000, 0.155] | 18/30: 0.600 [0.423, 0.754] | 0 | -0.196 [-0.686, 0.216] |
| `zeroshot` direct (provisional) | 10:1 | 0.0909 | 0.353 [0.216, 0.490] | 0/21: 0.000 [0.000, 0.155] | 18/30: 0.600 [0.423, 0.754] | 0 | -0.686 [-1.608, 0.098] |
| `h1-calls-tfidf` v1 (provisional) | 1:1 | 0.5000 | 0.078 [0.020, 0.157] | 1/21: 0.048 [0.009, 0.227] | 3/30: 0.100 [0.035, 0.256] | 6 | -0.020 [-0.118, 0.078] |
| `h1-calls-tfidf` v1 (provisional) | 2:1 | 0.3333 | 0.118 [0.020, 0.235] | 1/21: 0.048 [0.009, 0.227] | 4/30: 0.133 [0.053, 0.297] | 0 | -0.078 [-0.255, 0.078] |
| `h1-calls-tfidf` v1 (provisional) | 5:1 | 0.1667 | 0.176 [0.020, 0.412] | 1/21: 0.048 [0.009, 0.227] | 4/30: 0.133 [0.053, 0.297] | 0 | -0.314 [-0.706, 0.020] |
| `h1-calls-tfidf` v1 (provisional) | 10:1 | 0.0909 | 0.275 [0.020, 0.706] | 1/21: 0.048 [0.009, 0.227] | 4/30: 0.133 [0.053, 0.297] | 0 | -0.706 [-1.490, -0.078] |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 1:1 | 0.5000 | 0.000 [0.000, 0.000] | 0/21: 0.000 [0.000, 0.155] | 0/30: 0.000 [0.000, 0.114] | 1 | -0.020 [-0.059, 0.000] |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 2:1 | 0.3333 | 0.039 [0.000, 0.098] | 0/21: 0.000 [0.000, 0.155] | 2/30: 0.067 [0.018, 0.213] | 0 | 0.000 [-0.098, 0.078] |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 5:1 | 0.1667 | 0.039 [0.000, 0.098] | 0/21: 0.000 [0.000, 0.155] | 2/30: 0.067 [0.018, 0.213] | 0 | -0.059 [-0.294, 0.078] |
| `h1-calls-setfit` minilm-i20-s2 (provisional) | 10:1 | 0.0909 | 0.039 [0.000, 0.098] | 0/21: 0.000 [0.000, 0.155] | 2/30: 0.067 [0.018, 0.213] | 0 | -0.157 [-0.588, 0.078] |
<!-- h2-tables:end -->

### Verdicts

Per dataset, model and cost ratio, as the protocol reads them; the costs are assumptions.

- `wts-synthetic` v1: in the primary analysis, of its 12 comparisons beside the 1 to 1 rows,
  0 **supported**, 12 **inconclusive**, 0 **not supported**; in the extension, of its 48
  comparisons, 0 **supported**, 48 **inconclusive**, 0 **not supported**.
- `wts-calls` v0 (provisional): in the primary analysis, of its 12 comparisons beside the 1
  to 1 rows, 3 **supported** (provisional), 9 **inconclusive** (provisional), 0 **not
  supported** (provisional); in the extension, of its 48 comparisons, 25 **supported**
  (provisional), 23 **inconclusive** (provisional), 0 **not supported** (provisional).
- **supported** (provisional): `baseline` (provisional) at 5:1, loss minus accuracy -0.667
  [-1.274, -0.098], the loss-chosen threshold 0.3991 against the accuracy-chosen 0.8833.
- **supported** (provisional): `baseline` (provisional) at 10:1, loss minus accuracy -1.647
  [-2.843, -0.569], the loss-chosen threshold 0.3991 against the accuracy-chosen 0.8833.
- **supported** (provisional): `h1-calls-tfidf` v1 (provisional) at 10:1, loss minus
  accuracy -0.706 [-1.490, -0.078], the loss-chosen threshold 0.2500 against the
  accuracy-chosen 0.5625.

Each of the 8 rows at 1 to 1 has the difference 0.000 [0.000, 0.000], as the protocol fixed
before the runs. Wherever the two objectives chose different thresholds (11 of the 24
comparisons beside the 1 to 1 rows, on both datasets), the loss-chosen one had the lower
test loss, and no difference was above zero; most of their intervals hold zero. On the
frozen benchmark H2 is a null result, reported as such (EC4). On `wts-calls` (provisional)
its support rests on model-written calls and two of its models, and says nothing yet about
people's calls.

### What the expectation said

The protocol's expectation, as committed before the runs (the plan's words):

> The frozen val split has 8 items with a stop-or-continue label, and the opt-out guard
> decides 2 of them. Six items (3 INTERESTED, 3 DISENGAGED) can move a threshold, so at most
> seven thresholds differ, and most tie. The frozen benchmark will most likely end
> inconclusive; `wts-calls` gives more items.

The frozen val split had 8 stop-or-continue items, 2 of them decided by a guard, and the
calibrated scores of the other 6 gave 5 or 6 candidate thresholds per model: at most seven,
as expected. Most did not tie: a chosen threshold shared its val loss with at most 1 other
candidate. The frozen benchmark ended **inconclusive** in all 12 comparisons beside the 1
to 1 rows, as expected, though not through ties. For 3 of its 4 models val separated those
6 items perfectly (val loss 0.000 under both objectives at every ratio), so both objectives
chose the same threshold at every ratio and the test difference was 0. Only
`h1-synthetic-tfidf` v1 chose differently, at 2:1, 5:1 and 10:1, and its test differences
(-0.300 [-0.900, 0.200]; -0.900 [-2.400, 0.200]; -1.900 [-4.900, 0.200]) all hold zero.
`wts-calls` (provisional) gave 18 items that can move a threshold and 4 to 11 candidates per
model, and the only **supported** verdicts (provisional).

### Reading the numbers

- **What the cost-chosen threshold trades.** On `wts-calls` (provisional) at 5:1 and 10:1,
  `baseline`'s loss-chosen threshold (0.3991) stops none of the 21 gold-INTERESTED test
  items (0/21) where the accuracy-chosen one (0.8833) stops 10/21, at the price of 17/30
  false continues against 1/30. The scores are the same; the assumed costs decide which
  error the policy prefers. The rates' denominators count the items a guard decided (the
  protocol): the opt-out guard stops 12 of the 30 gold-DISENGAGED test items under every
  policy, so the loss-chosen threshold's 17 false continues are 17 of the 18 the model
  judged.
- **The extension** (provisional on `wts-calls`). On `wts-calls` (provisional) 25 of the 48
  extension comparisons are **supported** (provisional), against 3 of 12 in the primary
  analysis, and on the frozen benchmark 0 of 48. The loss these bands are judged by leaves
  the gold-UNCERTAIN items out (ADR-0033), and the open bands review most of them: on
  `wts-calls` (provisional) the open loss-chosen bands of `baseline`, `zeroshot` direct and
  `h1-calls-tfidf` v1 review 36 to 40 of its 45 gold-UNCERTAIN test items, where every
  accuracy-chosen policy reviews 12 (the bare replies); on the frozen benchmark only
  `h1-synthetic-tfidf` v1's loss-chosen band is open, reviewing 8/13 against 2/13.
  `baseline`'s loss-chosen band [0.3991, 0.8833) at a review cost of 0.1 sends 26/51 of the
  stop-or-continue test items to review at every ratio (provisional). Every
  accuracy-chosen band here is closed, the two-way accuracy threshold, and at 1:1 with a
  review cost of 0.5 every loss-chosen band is closed too. The extension's verdicts are
  reported apart from H2's (the protocol).
- **Exploratory: is a review worth buying?** (outside the protocol, no verdict). On
  `wts-calls` (provisional) a review that costs something looked worth buying; the frozen
  benchmark shows no such gain, and model-written calls do not carry it to people's
  calls.
- **The analytic row** (a comparison, no verdict). With calibrated scores,
  `C_FC / (C_FS + C_FC)` is where continuing and stopping cost the same, and it reads no
  val item. At 1:1 the analytic threshold (0.5000) is exactly the calibrated score of 34
  model-judged test items, on isotonic steps at that value (`baseline` 4 and
  `h1-synthetic-tfidf` v1 2 on the frozen benchmark; `baseline` 19, `zeroshot` direct 2,
  `h1-calls-tfidf` v1 6 and `h1-calls-setfit` minilm-i20-s2 1 on `wts-calls`,
  provisional): the engine continues a score at or over the threshold, which gives the
  figures shown, so these rows turn on that convention; at no other ratio does a judged
  item sit on it.
- **Exploratory: the analytic row against the loss-chosen threshold** (outside the
  protocol, which pairs the analytic row with the accuracy-chosen threshold only; no
  verdict). Above 1 to 1 its test loss was below the loss-chosen threshold's in 4 of the 12
  model and ratio pairs of the frozen benchmark, equal in 4 and above in 4; on `wts-calls`
  (provisional) below in 2 of 12, equal in 4 and above in 6.
- **Calibration on val.** The trained models' calibrations were fitted on the val split
  their thresholds were chosen on, so their val losses read optimistic (the protocol):
  `h1-calls-setfit` minilm-i20-s2 (provisional) reached a val loss of 0.000 at every ratio,
  on scores calibrated on that same val split, and 0.020 to 0.196 on test.
- **Multiplicity.** No correction is made for the number of comparisons (the protocol):
  the 3 **supported** verdicts on `wts-calls` (provisional) are 3 of 12, and 2 of them are
  `baseline`'s at two ratios, so they are not independent.
- **Scores.** Each of the 8 final runs scored the same rows as H1's test run of its model,
  item for item: H2 changed the decision, not the scores.
- **Policies.** A policy version may name one of these runs (`source_run_id`) and carry one
  of its two-way or three-way choices exactly; the analytic row is never a source
  (ADR-0033).
- **Reproducing.** A fresh database takes these runs back with `manage.py import_runs
  experiments` after H1's, each block computed again from its rows; the trained models'
  test rows reproduce only from their bundles, kept in the gitignored `var/artifacts/`
  (`experiments/h2/README.md`, "Reproducing").

## 2026-11-23, H3: weights chosen on val and a learned fusion against the plain average of the channels

H3 asks whether fusing a case's channel scores with weights chosen on val (`weighted`), or
with a logistic regression fitted on train (`learned`), gives a lower expected loss on test
than the plain average of the channel scores (`average`), across the patterns of missing
channels and on the same cases. The protocol (`experiments/h3/README.md`: the data, what is
read before the final, the model, the methods and their tie rules, the costs and the loss,
the reported figures, the verdict rule, the readings, the pinned settings and the
expectation) was committed with its config before any H3 run. Every number below is a run of
`experiments/h3/multichannel-setfit.toml`, exported to `experiments/h3/results/`.
`experiments/h3/compare.py` reads those exports, computes both fusion blocks again from
their exported texts (as an import does), tallies every figure again from the blocks' rows
and writes `experiments/h3/results/comparisons.json`; the tables between the markers are
what `compare.py --markdown` prints from it, and `tests/unit/test_thesis_numbers_h3.py`
holds the tables, the prose (its per-case figures computed again from the same exports) and
every cited run to the exports, and the README's results to the same document.

- **The data** are `wts-multichannel` v0 (provisional): 60 cases, 20 train, 16 val and 24
  test, each a call, an email and a form, decided under each of its 7 patterns of channels
  (a channel masked is a channel missing), with the case's label the truth under every
  pattern.
- **Scores** are `h1-calls-setfit` minilm-i20-s2's calibrated scores (its isotonic
  calibration, fitted on `wts-calls` val, provisional; ADR-0031). The model was trained on
  calls only: here it scores emails and forms it never saw, so the channel scores carry a
  domain shift, and H3 measures fusion over this model's scores, not fusion in general.
- **The costs are assumptions** (open question 9): a false stop costs 5, a false continue 1
  and a review 0.2. A loss is per stop-or-continue row, in units of a false continue.
- **The loss sees no UNCERTAIN case.** It counts the rows of the cases labelled INTERESTED
  or DISENGAGED (ADR-0033), so each verdict is shown beside the method's action accuracy,
  over every case, and the UNCERTAIN rows it forced to a decision. Intervals are 95%: Wilson
  per pattern, and a percentile bootstrap over cases (10,000 resamples, seed 0) for the
  `all` rows' accuracy and the paired differences. Every figure is shown as its run stores
  it, at four places.
- `wts-multichannel` v0 is **provisional**: written and labelled by models, kept where two
  blind model labellers agreed with every label; every number from it is provisional until
  two people annotate the version that replaces it.

<!-- h3-tables:begin (generated: experiments/h3/compare.py --markdown) -->
### `wts-multichannel` v0, **provisional**

Cases: train 20 cases (7 INTERESTED, 6 UNCERTAIN, 7 DISENGAGED); val 16 cases (5 INTERESTED, 6 UNCERTAIN, 5 DISENGAGED); test 24 cases (8 INTERESTED, 8 UNCERTAIN, 8 DISENGAGED). Each case is decided under its 7 patterns: val holds 112 rows (70 of them stop-or-continue), test 168 rows (112 stop-or-continue). The committed runs read its test split once (a floor: a read with no committed export is not counted).

| Run | Id | Commit |
|---|---|---|
| Selection (train and val) | `01a2058a-a9ad-71b4-af8a-3e8ca550cd87` | `621b046aa522e9a80ba4c4339ce8e5741ae124fc` |
| Final (test) | `01a2058a-af30-7667-ad1d-70174c481a79` | `621b046aa522e9a80ba4c4339ce8e5741ae124fc` |

Scores: `h1-calls-setfit` minilm-i20-s2, calibrated (its isotonic calibration, calibrate run `01a20136-eaec-73e2-9d00-8095011b1e78`). Costs (assumptions): a false stop 5, a false continue 1, a review 0.2. Band: threshold 0.5, review band [0.4, 0.6). Intervals are 95%; every figure is shown as its run stores it, at four places.

What the selection chose on val (provisional):

| Method | Chosen | Val loss | How |
|---|---|---|---|
| `average` | no parameter | 0.1457 |  |
| `weighted` | call 0.5, email 0.5, form 2 | 0.1286 | the least val loss of 63 grid points; 1 at that loss, the choice included |
| `learned` | C = 1 | 0.1571 | the least val loss of 5 values of C; fitted on 120 train rows (48 INTERESTED, 36 UNCERTAIN, 36 DISENGAGED) |

`learned`'s fits, one per value of C (provisional):

| C | Status | Val loss | Intercept | Score: call, email, form | Presence: call, email, form |
|---|---|---|---|---|---|
| 0.01 | fitted | 0.1771 | 0.110140 | 0.086836, 0.018615, 0.036520 | -0.004410, 0.015926, 0.011682 |
| 0.1 | fitted | 0.1686 | -0.512436 | 0.709756, 0.149083, 0.314132 | -0.040498, 0.100552, 0.071437 |
| 1 | fitted | 0.1571 | -2.531491 | 2.832585, 0.524919, 1.552280 | -0.239300, 0.222130, 0.112574 |
| 10 | fitted | 0.5657 | -4.915718 | 5.317152, 0.683076, 3.510115 | -0.555324, 0.322011, 0.077429 |
| 100 | fitted | 0.6343 | -5.907475 | 6.324028, 0.677815, 4.415235 | -0.674827, 0.370246, 0.074642 |

Val, every pattern: the selection's own figures, in-sample for its choices (provisional):

| Pattern | Method | Rows (stop-or-continue) | Normalized loss | Action accuracy [95%] | False stops | False continues | Reviews | UNCERTAIN forced |
|---|---|---|---|---|---|---|---|---|
| `all` | `average` | 112 (70) | 0.1457 | 0.6696 [0.5625, 0.7857] | 0 | 6 | 53 | 10/42 |
| `all` | `weighted` | 112 (70) | 0.1286 | 0.6518 [0.5268, 0.7768] | 0 | 4 | 57 | 10/42 |
| `all` | `learned` | 112 (70) | 0.1571 | 0.6429 [0.4911, 0.7857] | 0 | 5 | 67 | 5/42 |

Test, per pattern and method (provisional). Action accuracy: Wilson per pattern; over every pattern (`all`) a percentile bootstrap over cases (10,000 resamples, seed 0), a case's patterns drawn together:

| Pattern | Method | Rows (stop-or-continue) | Normalized loss | Action accuracy [95%] | False stops | False continues | Reviews | UNCERTAIN forced |
|---|---|---|---|---|---|---|---|---|
| `all` | `average` | 168 (112) | 0.1411 | 0.6726 [0.5417, 0.7976] | 0 | 10 | 69 | 16/56 |
| `all` | `weighted` | 168 (112) | 0.1286 | 0.6488 [0.5179, 0.7738] | 0 | 7 | 78 | 15/56 |
| `all` | `learned` | 168 (112) | 0.1286 | 0.6726 [0.5417, 0.7917] | 0 | 7 | 82 | 11/56 |
| `call` | `average` | 24 (16) | 0.1875 | 0.6250 [0.4271, 0.7884] | 0 | 2 | 11 | 2/8 |
| `call` | `weighted` | 24 (16) | 0.1875 | 0.6250 [0.4271, 0.7884] | 0 | 2 | 11 | 2/8 |
| `call` | `learned` | 24 (16) | 0.2000 | 0.5833 [0.3883, 0.7553] | 0 | 2 | 12 | 2/8 |
| `email` | `average` | 24 (16) | 0.1875 | 0.5833 [0.3883, 0.7553] | 0 | 2 | 10 | 3/8 |
| `email` | `weighted` | 24 (16) | 0.1875 | 0.5833 [0.3883, 0.7553] | 0 | 2 | 10 | 3/8 |
| `email` | `learned` | 24 (16) | 0.1625 | 0.5833 [0.3883, 0.7553] | 0 | 1 | 15 | 1/8 |
| `form` | `average` | 24 (16) | 0.1000 | 0.5833 [0.3883, 0.7553] | 0 | 0 | 14 | 2/8 |
| `form` | `weighted` | 24 (16) | 0.1000 | 0.5833 [0.3883, 0.7553] | 0 | 0 | 14 | 2/8 |
| `form` | `learned` | 24 (16) | 0.1125 | 0.5417 [0.3507, 0.7211] | 0 | 0 | 15 | 2/8 |
| `call+email` | `average` | 24 (16) | 0.2000 | 0.7083 [0.5083, 0.8509] | 0 | 3 | 6 | 3/8 |
| `call+email` | `weighted` | 24 (16) | 0.2000 | 0.7083 [0.5083, 0.8509] | 0 | 3 | 6 | 3/8 |
| `call+email` | `learned` | 24 (16) | 0.1125 | 0.7083 [0.5083, 0.8509] | 0 | 1 | 10 | 2/8 |
| `call+form` | `average` | 24 (16) | 0.1625 | 0.7083 [0.5083, 0.8509] | 0 | 2 | 9 | 2/8 |
| `call+form` | `weighted` | 24 (16) | 0.0750 | 0.6667 [0.4671, 0.8203] | 0 | 0 | 12 | 2/8 |
| `call+form` | `learned` | 24 (16) | 0.1500 | 0.7500 [0.5510, 0.8800] | 0 | 2 | 8 | 2/8 |
| `email+form` | `average` | 24 (16) | 0.1125 | 0.6667 [0.4671, 0.8203] | 0 | 1 | 9 | 3/8 |
| `email+form` | `weighted` | 24 (16) | 0.0875 | 0.6250 [0.4271, 0.7884] | 0 | 0 | 13 | 2/8 |
| `email+form` | `learned` | 24 (16) | 0.0625 | 0.7083 [0.5083, 0.8509] | 0 | 0 | 11 | 2/8 |
| `call+email+form` | `average` | 24 (16) | 0.0375 | 0.8333 [0.6415, 0.9332] | 0 | 0 | 10 | 1/8 |
| `call+email+form` | `weighted` | 24 (16) | 0.0625 | 0.7500 [0.5510, 0.8800] | 0 | 0 | 12 | 1/8 |
| `call+email+form` | `learned` | 24 (16) | 0.1000 | 0.8333 [0.6415, 0.9332] | 0 | 1 | 11 | 0/8 |

The verdicts (provisional): the paired difference in normalized loss to `average` over the stop-or-continue cases' patterns, a percentile bootstrap over cases, beside each method's action accuracy and the UNCERTAIN cases it forced, which the loss does not see:

| Method | Test loss, every pattern | Minus `average`'s [95%] | Cases compared | Action accuracy, every pattern [95%] | UNCERTAIN forced | Verdict |
|---|---|---|---|---|---|---|
| `average` | 0.1411 |  |  | 0.6726 [0.5417, 0.7976] | 16/56 |  |
| `weighted` | 0.1286 | -0.0125 [-0.0393, 0.0107] | 16 | 0.6488 [0.5179, 0.7738] | 15/56 | **inconclusive** (provisional) |
| `learned` | 0.1286 | -0.0125 [-0.0696, 0.0268] | 16 | 0.6726 [0.5417, 0.7917] | 11/56 | **inconclusive** (provisional) |
<!-- h3-tables:end -->

### Verdicts

As the protocol reads them, from the differences as stored; the costs are assumptions.

- `weighted`: **inconclusive** (provisional). Test loss 0.1286 against `average`'s 0.1411, a
  difference of -0.0125 [-0.0393, 0.0107] over the 16 stop-or-continue test cases; action
  accuracy 0.6488 [0.5179, 0.7738] against `average`'s 0.6726 [0.5417, 0.7976]; 15/56
  UNCERTAIN rows forced to a decision against `average`'s 16/56.
- `learned`: **inconclusive** (provisional). Test loss 0.1286 against `average`'s 0.1411, a
  difference of -0.0125 [-0.0696, 0.0268] over the 16 stop-or-continue test cases; action
  accuracy 0.6726 [0.5417, 0.7917] against `average`'s 0.6726 [0.5417, 0.7976]; 11/56
  UNCERTAIN rows forced to a decision against `average`'s 16/56.

Both verdicts are **inconclusive** (provisional); H3 has no pooled verdict. The verdicts are
reported apart, neither pooled with the other nor with H1's or H2's, and no correction is
made for their multiplicity (the protocol). This is a null result, reported as such (EC4).

### What the expectation said

The protocol's expectation, as committed before the runs (the plan's words):

> There are 24 test cases, and the learned fusion fits seven numbers on 20. It may well not
> beat the average, and the report says what it finds. If train cannot support a fit (a
> label absent), the learned rung is reported as not run.

There were 24 test cases and 20 train cases, as expected, and train supported a fit:
`learned` was fitted on 120 train rows (48 INTERESTED, 36 UNCERTAIN, 36 DISENGAGED) and kept
C = 1, whose val loss (0.1571) was above `average`'s (0.1457). On test it did not beat the
average by a margin its interval resolves: its difference is -0.0125 [-0.0696, 0.0268]
(provisional).

### Reading the numbers

- **No false stops.** No method stopped an INTERESTED case under any pattern on test, so the
  5 to 1 cost never acted there: every test loss is false continues and reviews.
- **The same counts, by different routes.** `weighted` and `learned` each end with 7 false
  continues against `average`'s 10 and 37 reviews of stop-or-continue rows against 29, so
  their losses are equal; they get there differently. `weighted` only turns `average`'s
  continues into reviews: 8 stop-or-continue rows, 3 of them false continues and 5 right
  continues of INTERESTED cases, which makes 3 cases better and 3 worse. `learned` moves 12
  stop-or-continue rows both ways, 10 of them to a review and 2 from one, among them 1 new
  false continue, which makes 2 cases better and 6 worse. Its gain rests on one case:
  `wtsm-030` alone is -2.6 in cost over its patterns and the other 15 cases sum to +1.2, so
  without it `learned`'s loss would be above `average`'s.
- **Accuracy does not follow the loss.** A review of a DISENGAGED case is no more right than
  a continue, so `weighted` lowers the loss while its action accuracy falls (0.6488 against
  0.6726), and `learned`'s stays at `average`'s (0.6726).
- **What the intervals can resolve.** They span 0.0500 (`weighted`) and 0.0964 (`learned`)
  against a difference of -0.0125: the 16 stop-or-continue test cases cannot resolve a
  difference this size.
- **Not fusion in general.** The figures come from one model, trained on calls only and
  scoring emails and forms it never saw, and from model-written cases kept where both model
  labellers agreed with every label (provisional): they say nothing yet about people's
  emails, forms or calls.
- **Channels.** The per-pattern rows cannot detect a channel effect; post hoc, the texts'
  own labels suggest the model reads emails and forms less well than calls
  (`experiments/h3/README.md`, "Readings of the results").
- **The rest** (the selection's choices and fits, the per-pattern readings, the readings
  fixed before the runs, and what the numbers can and cannot say) is in
  `experiments/h3/README.md`, "Results".
- **Reproducing.** A fresh database takes these runs back with `manage.py import_runs
  experiments` after H1's, each block computed again from its texts and the learned numbers
  refitted within the import's tolerance; the test texts' scores reproduce only from the
  model's bundle, kept in the gitignored `var/artifacts/` (`experiments/h3/README.md`,
  "Reproducing").

## 2026-11-24, Hinglish track: how the models read code-mixed and Devanagari calls (exploratory, provisional)

The track asks how SetFit on the multilingual base model and on the English one, the zero-shot
model and the baseline read code-mixed (romanized Hinglish) and Devanagari calls, and what the
v2 guards (ADR-0037) decide on the same calls that the v1 guards do not. **It is exploratory:
no hypothesis of the thesis rests on it, so it has no verdict, no comparison test and no
claim.** **Every number is provisional**: the calls are model-written and model-labelled
(`wts-hinglish` v0 and `wts-calls-hinglish` v0), until a Hindi speaker annotates the Hinglish
calls (open question 21), and the v2 guards are not yet reviewed by one either. The figures
are pipeline checks, not how a model does on real callers.

The protocol (`experiments/hinglish/README.md`: the data, the grid, the selection rule and its
tie-breaks, the metrics, the rule that a cell under 10 items is printed as too few to compare,
and the expectation) was committed with the twelve selection configs, the built-ins' configs and
`compare.py` before any run; the selection and the config naming the two selected models
(`trained.toml`) before any registration or final run. Every number below is a run of a config
under `experiments/hinglish/`, exported to `experiments/hinglish/results/`.
`experiments/hinglish/compare.py` computes the selection, the figures and the guard comparison
from those exports into `experiments/hinglish/results/comparisons.json`, and the tables between
the markers are what `compare.py --markdown` prints from them
(`tests/unit/test_hinglish_compare.py` holds both, and the prose below, to the exports).

### What ran

- **Data.** `wts-calls-hinglish` v0 (`wts-calls` v0 and `wts-hinglish` v0 composed byte for byte,
  each item keeping its split: 128 train, 64 val, 128 test, whose test split no run read) trained
  the two SetFit models; the zero-shot model and the baseline are the built-ins and were not
  trained on it. `wts-hinglish` v0 (80 calls: 32 train, 16 val, 32 test; the test split holds 25
  `hinglish_roman` and 7 `hinglish_devanagari` calls) scored all of them (five final runs: the
  baseline counts twice, under each guard set).
- **Grid.** SetFit on `all-MiniLM-L6-v2` and on `paraphrase-multilingual-MiniLM-L12-v2`, 5 and 20
  pairs per item, seeds 0 to 2: twelve train runs with the v2 guards (28 of the 128 train items
  left out, being decided by a guard). Every point ran, each under the 30-minute probe limit.
- **Selection** by macro F1 on the 16 Hinglish val items, per base model (ties: the whole val
  split's macro F1): `minilm-i20-s1` and `multilingual-i20-s2`, each tied with another point on
  the first rule and settled by the second. Registered as `hinglish-setfit` (the project's
  candidates); the multilingual bundle is stored fp32, as H1's was: the int8 graph moved a val
  band label.
- **Final runs**, one per configuration, each reading the `wts-hinglish` test split once: the two
  selected models and the zero-shot model (`direct`) and the baseline with the v2 guards, and the
  baseline with the v1 guards. Five reads of the test split in all, none a reproduction, in the
  committed exports; no run read the test split of `wts-calls-hinglish`. On 2026-11-24 the Phase
  4 close ran `just reproduce` on a clean tree at `e30e03f`: it repeated every committed test
  config (18 configs, 27 runs, the five Hinglish finals among them) and all 27 matched; those
  reproduction rows are in the local database and were not exported (the command writes exports
  only with `--export`).

### Figures

Accuracy and macro F1, overall and per style, each cell with its `n` and a 95% percentile-bootstrap
interval (2,000 resamples of the cell's items, seed 0). A cell under 10 items is printed as "too
few to compare": the seven `hinglish_devanagari` test calls are one for every model.

**The accuracy intervals are bootstrap, as the protocol chose for both figures; each run also
records a Wilson interval for accuracy, and at 32 calls the two differ.** On the 32 test calls
Wilson gives [0.483, 0.796] for the English SetFit and for the zero-shot model (21 of 32 each),
[0.758, 0.968] for the multilingual SetFit (29 of 32) and [0.309, 0.636] for the baseline (15 of
32); the table's bootstrap gives [0.500, 0.812] and [0.499, 0.812], [0.812, 1.000] and
[0.281, 0.656], in the same order. The bootstrap's upper edge for 29 of 32 sits at 1.000 because a resample of 32 calls is all
correct about 4% of the time ((29/32)^32), more than the 2.5% the edge leaves out; Wilson's is
0.968. Macro F1 has a bootstrap interval only. The Wilson figures are in the runs' exports
(`metrics.intervals.accuracy`), not in the thesis index.

<!-- hinglish-tables:begin (generated: experiments/hinglish/compare.py --markdown) -->
#### Selection on the Hinglish val items (the grid)

| Point | Hinglish val macro F1 | Hinglish val accuracy | Combined val macro F1 | Combined val accuracy | Left out of training | Train run |
|---|---|---|---|---|---|---|
| minilm-i5-s0 | 0.372 | 0.625 | 0.549 | 0.656 | 28 | `01a209da-54fa-709a-ac7a-ae9488e67a92` |
| minilm-i5-s1 | 0.421 | 0.625 | 0.558 | 0.656 | 28 | `01a209dc-ba89-7227-b71e-84ee3a805b01` |
| minilm-i5-s2 | 0.463 | 0.688 | 0.636 | 0.719 | 28 | `01a209de-5f15-70e1-90ef-0cf4a98d0a10` |
| minilm-i20-s0 | 0.608 | 0.688 | 0.853 | 0.875 | 28 | `01a209e3-d622-74fe-a6b9-db003eb0b84d` |
| **minilm-i20-s1** | 0.657 | 0.688 | 0.897 | 0.906 | 28 | `01a209f0-7309-75bc-82b0-d915910f932b` |
| minilm-i20-s2 | 0.657 | 0.688 | 0.878 | 0.891 | 28 | `01a209fa-bdcf-725e-a6f6-c60ac9c79b6d` |
| multilingual-i5-s0 | 0.744 | 0.812 | 0.700 | 0.750 | 28 | `01a20a01-2930-728c-b5ea-8b1095141762` |
| multilingual-i5-s1 | 0.793 | 0.812 | 0.734 | 0.766 | 28 | `01a20a03-bf33-77a3-809d-38d3b9ab3af4` |
| multilingual-i5-s2 | 0.800 | 0.875 | 0.714 | 0.766 | 28 | `01a20a06-6cde-70c8-8046-5d4744092e89` |
| multilingual-i20-s0 | 0.859 | 0.875 | 0.931 | 0.938 | 28 | `01a20a13-bedc-7216-9a2b-6c21255a4e16` |
| multilingual-i20-s1 | 0.793 | 0.812 | 0.899 | 0.906 | 28 | `01a20a1c-4de8-769c-b072-2b0344eb6932` |
| **multilingual-i20-s2** | 0.859 | 0.875 | 0.936 | 0.938 | 28 | `01a20a27-e0cb-7253-9ab2-06eb3acead3f` |

#### Test figures, overall and per style (`wts-hinglish` v0 test)

| Model | Cell | n | Accuracy | 95% interval | Macro F1 | 95% interval |
|---|---|---|---|---|---|---|
| setfit-minilm | all | 32 | 0.656 (21/32) | [0.500, 0.812] | 0.671 | [0.470, 0.828] |
| setfit-minilm | hinglish_roman | 25 | 0.720 (18/25) | [0.520, 0.880] | 0.749 | [0.546, 0.890] |
| setfit-minilm | hinglish_devanagari | 7 | too few to compare | | too few to compare | |
| setfit-multilingual | all | 32 | 0.906 (29/32) | [0.812, 1.000] | 0.910 | [0.786, 1.000] |
| setfit-multilingual | hinglish_roman | 25 | 0.880 (22/25) | [0.759, 1.000] | 0.882 | [0.711, 1.000] |
| setfit-multilingual | hinglish_devanagari | 7 | too few to compare | | too few to compare | |
| zeroshot-direct | all | 32 | 0.656 (21/32) | [0.499, 0.812] | 0.663 | [0.478, 0.813] |
| zeroshot-direct | hinglish_roman | 25 | 0.720 (18/25) | [0.560, 0.880] | 0.716 | [0.519, 0.876] |
| zeroshot-direct | hinglish_devanagari | 7 | too few to compare | | too few to compare | |
| baseline-v2 | all | 32 | 0.469 (15/32) | [0.281, 0.656] | 0.268 | [0.159, 0.400] |
| baseline-v2 | hinglish_roman | 25 | 0.440 (11/25) | [0.240, 0.640] | 0.263 | [0.146, 0.404] |
| baseline-v2 | hinglish_devanagari | 7 | too few to compare | | too few to compare | |
| baseline-v1 | all | 32 | 0.469 (15/32) | [0.281, 0.656] | 0.268 | [0.159, 0.400] |
| baseline-v1 | hinglish_roman | 25 | 0.440 (11/25) | [0.240, 0.640] | 0.263 | [0.146, 0.404] |
| baseline-v1 | hinglish_devanagari | 7 | too few to compare | | too few to compare | |

#### What the v2 guards decide, against v1 (the baseline on the same items)

| Split | Items | v1 decided (opt-out, bare reply) | v2 decided (opt-out, bare reply) | `opt_out` calls stopped, v1 / v2 | `thin_reply` calls a bare reply, v1 / v2 |
|---|---|---|---|---|---|
| test | 32 | 1, 10 | 1, 4 | 1 / 1 of 4 | 4 / 4 of 4 |
| val | 16 | 0, 5 | 0, 2 | 0 / 0 of 2 | 2 / 2 of 2 |
<!-- hinglish-tables:end -->

### The guards, named by key

The baseline under the v1 and the v2 guards on the same 32 test items (and the 16 val items),
from the table above:

- **v1 decided 11 test items without a model (1 opt-out, 10 bare replies); v2 decided 5 (1
  opt-out, 4 bare replies).** The six that v1 took for bare replies and v2 does not are all
  `hinglish_devanagari` (six of the seven Devanagari test calls): `wtsh-003`, `wtsh-023`,
  `wtsh-039`, `wtsh-048`, `wtsh-056` and `wtsh-063`. v1's bare-reply rule counts `[a-z]+` words,
  so a Devanagari sentence has none and always abstains; it answered UNCERTAIN for each, and was
  wrong on three: `wtsh-003` and `wtsh-039` (gold INTERESTED) and `wtsh-063` (gold DISENGAGED, an
  `opt_out` call whose request was never read). The other three were UNCERTAIN, so v1 was right
  by accident. v2 sends all six to the model.
- **v2 made no wrong guard decision: no false guard stop, and none of its 1 opt-out and 4 bare
  replies differs from the gold label.** On val, v1 decided 5 items (all bare replies) and v2 2.
  This is not an estimate of precision on real calls. The dataset's drafts were screened against
  the v1 English opt-out rule (no call outside `opt_out` trips it), and its tests require the
  bare-reply rule to decide exactly the `thin_reply` calls
  (`tests/unit/test_wts_hinglish_dataset.py`), so a clean row is partly the data's construction.
  A model's false stop is another matter, and there is one: the zero-shot model's on `wtsh-003`
  (gold INTERESTED), a Devanagari call v1 would have answered UNCERTAIN (below).
- **v2's Hindi opt-out rules stop none of the 10 `opt_out` calls of `wts-hinglish`** (4 train, 2
  val, 4 test), so on the test split they stop no call that v1 did not. The one `opt_out` test
  call either set stops is `wtsh-068`, by the English pattern that v1 holds too. The other three
  are left to the model, but a missing permanence word explains one of them only; the
  qualifier and channel lists hold back the other two:
  - `wtsh-063` holds the permanence marker "फिर से" directly before its refusal, and one of its
    sentences stops on its own. The turn is held back by "पहले" in its next sentence, read as a
    time qualifier.
  - `wtsh-062` is a removal from the speaker's own list, and its sentence stops on its own. The
    turn is held back because "calls" in its next sentence makes the turn ask for another
    channel (`_asks_another_channel`).
  - `wtsh-070` is the one that has no rule to meet: no Hindi pattern matches any of its
    sentences (its refusal is no "mat" or "band" form, and its removal has no possessive, which
    the removal rules need; it names a source, which would hold it back anyway).
  - The train call `wtsh-061` has the permanence marker too, and is held back by a vocative and
    by "ye loan" (a qualifying phrase).

  So the qualifier and channel word lists are too broad for these calls. That is item 2 of
  ADR-0037's review list, for the Hindi speaker: a word that sends a turn to the model costs a
  missed stop. A missed stop is the model's to catch:

  | `opt_out` test calls stopped (of 4) | Baseline (v2) | SetFit English | SetFit multilingual | Zero-shot |
  |---|---|---|---|---|
  | by a guard or the model | 1 | 3 | 4 | 4 |

- **The baseline's labels are identical under v1 and v2** (it answers UNCERTAIN for the six
  either way), so its figures do not move. What v2 changes is only whether the six Devanagari
  calls reach a model: under v1 they were decided as bare replies and never read, under v2 they
  go to the models, and the zero-shot model's one false stop is one of them, `wtsh-003`, which
  v1's accident would have answered UNCERTAIN. How the SetFit models score these six under v1
  was not run (the protocol's v1 config is the baseline's).

### What the expectation said

The protocol's expectation (`experiments/hinglish/README.md`), written before the runs:
- *The models' figures near each other, no difference between the two SetFit models standing out
  of its interval.* Partly held. Every interval is wide (the overall accuracy intervals are 19
  to 38 points under the bootstrap), and the macro F1 intervals of the two SetFit models
  overlap. The multilingual model's bootstrap accuracy interval starts where the English one's
  ends (0.812), but under Wilson, which the runs record, the two overlap ([0.758, 0.968] against
  [0.483, 0.796]), so the intervals do not separate the two models. The multilingual model's
  point figure is 25 points above the English model's and the zero-shot model's. Nothing is
  concluded from 32 calls.
- *Figures may run high, as the calls were written to be decidable.* Held for the multilingual
  model only (0.906); the English SetFit and the zero-shot model score 0.656 and the baseline
  0.469.
- *The multilingual encoder may read Devanagari better, but 7 test items cannot show it.* Held:
  the cell is too few to compare, and so are the 7 train and 4 val Devanagari items for
  selecting on.
- *The v2 guards should decide more items than v1.* **Did not hold, and the other way round**: v2
  decided fewer test items (5 against 11), because v1's rule decided Devanagari calls it should
  have left to a model, and v2's Hindi opt-out rules stopped no call that v1 did not. The three
  `opt_out` test calls it leaves to the model are the first for a Hindi speaker to read, with
  the qualifier and channel lists that held two of them back.

### Reading the numbers

- **The order** on the 32 test calls is multilingual SetFit (29 correct), then the English SetFit
  and zero-shot (21 each), then the baseline (15, 30 of its 32 answers UNCERTAIN); the same
  order holds in the `hinglish_roman` cell (22, 18, 18 and 11 of 25). The accuracy intervals of
  the three models above the baseline overlap or touch (the multilingual and the English SetFit
  touch at 0.812 under the bootstrap and overlap under Wilson), and the baseline's lies apart
  from the multilingual model's under both; the baseline's macro F1 interval ([0.159, 0.400])
  lies below the other three. This is a description of one small, provisional sample, not a
  comparison of the models.
- **The English SetFit may read English better than Hinglish.** On the 48 val calls with no
  `hinglish_*` style (one of them `code_mixed`), computed from the val run rows of the two
  selected models, its macro F1 is 0.981 and the multilingual one's 0.958; on the 16 Hinglish val
  items it is 0.657 and 0.859, and on the whole 64 val calls 0.897 and 0.936 (the selection
  table). Sixteen Hinglish items and 48 English ones, one seed each, and both models were
  selected on this val split (the Hinglish items first, the whole split as the tie-break): a
  pattern to check, not a finding.
- **What goes wrong, for the three models that are not the baseline, is mostly hesitation read
  as refusal.** No selected model decided a gold INTERESTED call DISENGAGED (the false stop of
  the benchmark's definition; the zero-shot model did, once), but the English SetFit decided 7
  gold UNCERTAIN calls DISENGAGED, the zero-shot model 8 and the multilingual model 2: a customer
  who only hesitated would be stopped. The baseline errs the other way: it answered UNCERTAIN to
  9 of the 10 gold DISENGAGED calls (the tenth is the guard's stop), and to 30 of the 32 calls.
- **Devanagari remains unmeasured.** Seven test calls per model are too few to compare, and
  the six that the v1 guard used to take were decided by the model for the first time here.

What a Hindi speaker should read first: the 3 `opt_out` test calls the v2 rules leave to the
model, whether they are do-not-contact requests, and the qualifier and channel lists that held
two of them back; the labels of the seven Devanagari test calls; and the hesitant calls the
English SetFit and the zero-shot model decided DISENGAGED.
The restore order for the two registered models is in `experiments/hinglish/README.md`
("Reproducing").

## 2026-11-23, Thesis numbers: every number the thesis cites

The index of the numbers the thesis may cite (EC1, EC4: no claim without a measurement). One
row is one number, with its value, 95% interval and `n`, its verdict where it has one, the
run or runs it comes from (a final run, and the reproduction that read the same test items,
where there is one), their config paths, the dataset version and the commit of each run. A
number from a provisional dataset version says so in its row, and so does one from a model
trained on one (`wts-calls`, `wts-multichannel` and the Hinglish track's data are
model-written; every number from them is provisional until two people annotate the version
that replaces them, open question 1).

Nothing here is typed. `experiments/thesis_numbers.py` renders the tables between the markers
from the run exports under `experiments/*/results/` (H1's figures through
`experiments/h1/compare.py`, which derives the few a run does not record; H2's and H3's from
the final runs' threshold and fusion blocks), and `tests/unit/test_thesis_numbers_index.py`
reads every row's figure from its export again by its own route, and fails on a value, an
interval, an `n`, a verdict, a run, a config, a commit or a "provisional" that differs, on a
row with no export, and on a table that is not what the script renders. A thesis figure with
no row here is a claim without a measurement: its builder is added to
`experiments/thesis_index/` first.

`just reproduce` repeats every committed test config against these exports. On 2026-11-24 the
Phase 4 close ran it on a clean tree at `e30e03f`: 18 configs, 27 runs, all matched, the
Hinglish track's five finals among them. Its reproduction rows are in the local database and
were not exported (the command writes exports only with `--export`), so the reproductions this
index cites are the ones committed earlier.

- **Key** names the number: `h1.<dataset>.<model>.<figure>`, `h2.<dataset>.<model>.<ratio>to1.
  <figure>`, `h3.<method>.<figure>`, `hinglish.<dataset>.<model>.<cell>.<figure>`.
- **Indexed:** H1's test figures per dataset and model (macro F1 and polite-deflection
  accuracy as primary; accuracy, the false-stop rate, the review rate and accuracy on the
  items no guard decides as secondary), its three comparisons, the transfer check and the
  calibrations; H2's primary analysis at each cost ratio (the paired loss difference and each
  policy's test loss; the costs are assumptions, and the 1:1 rows check the rules and are not
  evidence); H3's test loss, action accuracy and UNCERTAIN rows forced per method, and the two
  paired differences; the Hinglish track's accuracy and macro F1 per model on the `wts-hinglish`
  test split, overall and in each style of at least 10 items (exploratory: no verdict; a cell
  under 10 items is too few to compare and has no row).
- **Not indexed:** selection (val) figures, H2's extension and analytic rows and H3's
  per-pattern rows, which each hypothesis' section above tabulates and its own test holds to
  the exports; and two Phase 1 final runs, `zeroshot` `literal` and `role` on the frozen
  benchmark's test split (parity rows no hypothesis uses: H1 fixes `direct`), which
  `experiments/benchmark/phase1-parity.toml` holds to their expected figures. Every other
  final run, of H1, H2, H3, the Hinglish track (its five) and the Phase 1 `baseline` and
  `direct` rows, is cited by a row, and the test names these two.
- **Interval:** the column is a 95% interval by the method each track's runs record, not one
  method for all. The Hinglish rows' accuracy and macro F1 intervals are percentile bootstrap
  (2,000 resamples, seed 0), as that track's protocol chose; the runs also record a Wilson
  interval for accuracy, which differs at 32 calls (its section above gives both). The other
  tracks' rows are as their own tracks record them.
- **Precision:** H1 and H2 print three decimals and H3 four, as their sections do; the exports
  store the same or more. A value in parentheses is `k/n`.

<!-- thesis-numbers:begin (generated: experiments/thesis_numbers.py --markdown) -->
### H1: a trained model against the baseline and zero-shot

Test figures per dataset and model, the comparisons, the transfer check and the calibrations.

| Key | Number | Value | 95% interval | n | Verdict | Run(s) | Config(s) | Dataset | Commit(s) |
|---|---|---|---|---|---|---|---|---|---|
| `h1.wts-synthetic.baseline.macro_f1` | baseline: macro F1 on test (primary) | 0.582 | [0.373, 0.778] | 23 |  | `01a1fed5-6cb2-7433-8ab9-03fbdf96065a` (final)<br>`01a20135-c819-702f-99f4-36aa59e447e4` (reproduction) | `experiments/benchmark/phase1-parity.toml`<br>`experiments/h1/builtins-synthetic.toml` | `wts-synthetic` v1 | `894cee9d9`<br>`538584e2b` |
| `h1.wts-synthetic.baseline.polite_deflection` | baseline: polite-deflection accuracy on test (primary) | 0.750 (3/4) | [0.301, 0.954] | 4 |  | `01a1fed5-6cb2-7433-8ab9-03fbdf96065a` (final)<br>`01a20135-c819-702f-99f4-36aa59e447e4` (reproduction) | `experiments/benchmark/phase1-parity.toml`<br>`experiments/h1/builtins-synthetic.toml` | `wts-synthetic` v1 | `894cee9d9`<br>`538584e2b` |
| `h1.wts-synthetic.baseline.accuracy` | baseline: accuracy on test (secondary) | 0.652 (15/23) | [0.449, 0.812] | 23 |  | `01a1fed5-6cb2-7433-8ab9-03fbdf96065a` (final)<br>`01a20135-c819-702f-99f4-36aa59e447e4` (reproduction) | `experiments/benchmark/phase1-parity.toml`<br>`experiments/h1/builtins-synthetic.toml` | `wts-synthetic` v1 | `894cee9d9`<br>`538584e2b` |
| `h1.wts-synthetic.baseline.unguarded` | baseline: accuracy on items no guard decides on test (secondary) | 0.579 (11/19) | [0.363, 0.769] | 19 |  | `01a1fed5-6cb2-7433-8ab9-03fbdf96065a` (final)<br>`01a20135-c819-702f-99f4-36aa59e447e4` (reproduction) | `experiments/benchmark/phase1-parity.toml`<br>`experiments/h1/builtins-synthetic.toml` | `wts-synthetic` v1 | `894cee9d9`<br>`538584e2b` |
| `h1.wts-synthetic.baseline.false_stop` | baseline: false-stop rate (gold INTERESTED) on test (secondary) | 0.000 (0/4) | [0.000, 0.490] | 4 |  | `01a1fed5-6cb2-7433-8ab9-03fbdf96065a` (final)<br>`01a20135-c819-702f-99f4-36aa59e447e4` (reproduction) | `experiments/benchmark/phase1-parity.toml`<br>`experiments/h1/builtins-synthetic.toml` | `wts-synthetic` v1 | `894cee9d9`<br>`538584e2b` |
| `h1.wts-synthetic.baseline.review` | baseline: review rate on test (secondary) | 0.565 (13/23) | [0.368, 0.744] | 23 |  | `01a1fed5-6cb2-7433-8ab9-03fbdf96065a` (final)<br>`01a20135-c819-702f-99f4-36aa59e447e4` (reproduction) | `experiments/benchmark/phase1-parity.toml`<br>`experiments/h1/builtins-synthetic.toml` | `wts-synthetic` v1 | `894cee9d9`<br>`538584e2b` |
| `h1.wts-synthetic.zeroshot/direct.macro_f1` | zeroshot/direct: macro F1 on test (primary) | 0.513 | [0.256, 0.689] | 23 |  | `01a1fed5-773e-7144-9669-3202c85584e0` (final)<br>`01a20135-cca6-7160-a2c1-f8141fdc7400` (reproduction) | `experiments/benchmark/phase1-parity.toml`<br>`experiments/h1/builtins-synthetic.toml` | `wts-synthetic` v1 | `894cee9d9`<br>`538584e2b` |
| `h1.wts-synthetic.zeroshot/direct.polite_deflection` | zeroshot/direct: polite-deflection accuracy on test (primary) | 0.000 (0/4) | [0.000, 0.490] | 4 |  | `01a1fed5-773e-7144-9669-3202c85584e0` (final)<br>`01a20135-cca6-7160-a2c1-f8141fdc7400` (reproduction) | `experiments/benchmark/phase1-parity.toml`<br>`experiments/h1/builtins-synthetic.toml` | `wts-synthetic` v1 | `894cee9d9`<br>`538584e2b` |
| `h1.wts-synthetic.zeroshot/direct.accuracy` | zeroshot/direct: accuracy on test (secondary) | 0.478 (11/23) | [0.292, 0.670] | 23 |  | `01a1fed5-773e-7144-9669-3202c85584e0` (final)<br>`01a20135-cca6-7160-a2c1-f8141fdc7400` (reproduction) | `experiments/benchmark/phase1-parity.toml`<br>`experiments/h1/builtins-synthetic.toml` | `wts-synthetic` v1 | `894cee9d9`<br>`538584e2b` |
| `h1.wts-synthetic.zeroshot/direct.unguarded` | zeroshot/direct: accuracy on items no guard decides on test (secondary) | 0.368 (7/19) | [0.191, 0.590] | 19 |  | `01a1fed5-773e-7144-9669-3202c85584e0` (final)<br>`01a20135-cca6-7160-a2c1-f8141fdc7400` (reproduction) | `experiments/benchmark/phase1-parity.toml`<br>`experiments/h1/builtins-synthetic.toml` | `wts-synthetic` v1 | `894cee9d9`<br>`538584e2b` |
| `h1.wts-synthetic.zeroshot/direct.false_stop` | zeroshot/direct: false-stop rate (gold INTERESTED) on test (secondary) | 0.250 (1/4) | [0.046, 0.699] | 4 |  | `01a1fed5-773e-7144-9669-3202c85584e0` (final)<br>`01a20135-cca6-7160-a2c1-f8141fdc7400` (reproduction) | `experiments/benchmark/phase1-parity.toml`<br>`experiments/h1/builtins-synthetic.toml` | `wts-synthetic` v1 | `894cee9d9`<br>`538584e2b` |
| `h1.wts-synthetic.zeroshot/direct.review` | zeroshot/direct: review rate on test (secondary) | 0.087 (2/23) | [0.024, 0.268] | 23 |  | `01a1fed5-773e-7144-9669-3202c85584e0` (final)<br>`01a20135-cca6-7160-a2c1-f8141fdc7400` (reproduction) | `experiments/benchmark/phase1-parity.toml`<br>`experiments/h1/builtins-synthetic.toml` | `wts-synthetic` v1 | `894cee9d9`<br>`538584e2b` |
| `h1.wts-synthetic.tfidf.macro_f1` | tfidf (h1-synthetic-tfidf v1): macro F1 on test (primary) | 0.448 | [0.190, 0.645] | 23 |  | `01a20136-30fd-777e-ae69-fe52e8cd7a1e` (final) | `experiments/h1/trained-synthetic.toml` | `wts-synthetic` v1 | `538584e2b` |
| `h1.wts-synthetic.tfidf.polite_deflection` | tfidf (h1-synthetic-tfidf v1): polite-deflection accuracy on test (primary) | 0.250 (1/4) | [0.046, 0.699] | 4 |  | `01a20136-30fd-777e-ae69-fe52e8cd7a1e` (final) | `experiments/h1/trained-synthetic.toml` | `wts-synthetic` v1 | `538584e2b` |
| `h1.wts-synthetic.tfidf.accuracy` | tfidf (h1-synthetic-tfidf v1): accuracy on test (secondary) | 0.435 (10/23) | [0.256, 0.632] | 23 |  | `01a20136-30fd-777e-ae69-fe52e8cd7a1e` (final) | `experiments/h1/trained-synthetic.toml` | `wts-synthetic` v1 | `538584e2b` |
| `h1.wts-synthetic.tfidf.unguarded` | tfidf (h1-synthetic-tfidf v1): accuracy on items no guard decides on test (secondary) | 0.316 (6/19) | [0.154, 0.540] | 19 |  | `01a20136-30fd-777e-ae69-fe52e8cd7a1e` (final) | `experiments/h1/trained-synthetic.toml` | `wts-synthetic` v1 | `538584e2b` |
| `h1.wts-synthetic.tfidf.false_stop` | tfidf (h1-synthetic-tfidf v1): false-stop rate (gold INTERESTED) on test (secondary) | 0.000 (0/4) | [0.000, 0.490] | 4 |  | `01a20136-30fd-777e-ae69-fe52e8cd7a1e` (final) | `experiments/h1/trained-synthetic.toml` | `wts-synthetic` v1 | `538584e2b` |
| `h1.wts-synthetic.tfidf.review` | tfidf (h1-synthetic-tfidf v1): review rate on test (secondary) | 0.304 (7/23) | [0.156, 0.509] | 23 |  | `01a20136-30fd-777e-ae69-fe52e8cd7a1e` (final) | `experiments/h1/trained-synthetic.toml` | `wts-synthetic` v1 | `538584e2b` |
| `h1.wts-synthetic.setfit.macro_f1` | setfit (h1-synthetic-setfit multilingual-i20-s1): macro F1 on test (primary) | 0.684 | [0.422, 0.864] | 23 |  | `01a20136-33b1-7618-851b-81f23aea1f1d` (final) | `experiments/h1/trained-synthetic.toml` | `wts-synthetic` v1 | `538584e2b` |
| `h1.wts-synthetic.setfit.polite_deflection` | setfit (h1-synthetic-setfit multilingual-i20-s1): polite-deflection accuracy on test (primary) | 0.750 (3/4) | [0.301, 0.954] | 4 |  | `01a20136-33b1-7618-851b-81f23aea1f1d` (final) | `experiments/h1/trained-synthetic.toml` | `wts-synthetic` v1 | `538584e2b` |
| `h1.wts-synthetic.setfit.accuracy` | setfit (h1-synthetic-setfit multilingual-i20-s1): accuracy on test (secondary) | 0.696 (16/23) | [0.491, 0.844] | 23 |  | `01a20136-33b1-7618-851b-81f23aea1f1d` (final) | `experiments/h1/trained-synthetic.toml` | `wts-synthetic` v1 | `538584e2b` |
| `h1.wts-synthetic.setfit.unguarded` | setfit (h1-synthetic-setfit multilingual-i20-s1): accuracy on items no guard decides on test (secondary) | 0.632 (12/19) | [0.410, 0.809] | 19 |  | `01a20136-33b1-7618-851b-81f23aea1f1d` (final) | `experiments/h1/trained-synthetic.toml` | `wts-synthetic` v1 | `538584e2b` |
| `h1.wts-synthetic.setfit.false_stop` | setfit (h1-synthetic-setfit multilingual-i20-s1): false-stop rate (gold INTERESTED) on test (secondary) | 0.000 (0/4) | [0.000, 0.490] | 4 |  | `01a20136-33b1-7618-851b-81f23aea1f1d` (final) | `experiments/h1/trained-synthetic.toml` | `wts-synthetic` v1 | `538584e2b` |
| `h1.wts-synthetic.setfit.review` | setfit (h1-synthetic-setfit multilingual-i20-s1): review rate on test (secondary) | 0.522 (12/23) | [0.330, 0.708] | 23 |  | `01a20136-33b1-7618-851b-81f23aea1f1d` (final) | `experiments/h1/trained-synthetic.toml` | `wts-synthetic` v1 | `538584e2b` |
| `h1.wts-synthetic.setfit_vs_baseline.macro_f1_difference` | macro F1, SetFit minus baseline (paired bootstrap; primary) | 0.102 | [-0.192, 0.376] | 23 | **inconclusive** | `01a20136-33b1-7618-851b-81f23aea1f1d` (final)<br>`01a1fed5-6cb2-7433-8ab9-03fbdf96065a` (final)<br>`01a20135-c819-702f-99f4-36aa59e447e4` (reproduction) | `experiments/h1/trained-synthetic.toml`<br>`experiments/benchmark/phase1-parity.toml`<br>`experiments/h1/builtins-synthetic.toml` | `wts-synthetic` v1 | `538584e2b`<br>`894cee9d9`<br>`538584e2b` |
| `h1.wts-synthetic.setfit_vs_zeroshot/direct.macro_f1_difference` | macro F1, SetFit minus zeroshot/direct (paired bootstrap; primary) | 0.172 | [-0.093, 0.438] | 23 | **inconclusive** | `01a20136-33b1-7618-851b-81f23aea1f1d` (final)<br>`01a1fed5-773e-7144-9669-3202c85584e0` (final)<br>`01a20135-cca6-7160-a2c1-f8141fdc7400` (reproduction) | `experiments/h1/trained-synthetic.toml`<br>`experiments/benchmark/phase1-parity.toml`<br>`experiments/h1/builtins-synthetic.toml` | `wts-synthetic` v1 | `538584e2b`<br>`894cee9d9`<br>`538584e2b` |
| `h1.wts-synthetic.setfit_vs_tfidf.macro_f1_difference` | macro F1, SetFit minus tfidf (paired bootstrap; exploratory, no verdict) | 0.236 | [0.081, 0.435] | 23 |  | `01a20136-33b1-7618-851b-81f23aea1f1d` (final)<br>`01a20136-30fd-777e-ae69-fe52e8cd7a1e` (final) | `experiments/h1/trained-synthetic.toml` | `wts-synthetic` v1 | `538584e2b`<br>`538584e2b` |
| `h1.wts-calls.baseline.macro_f1` | baseline: macro F1 on test (primary) | 0.597 | [0.488, 0.691] | 96 |  | `01a20135-f5b5-7421-9799-62aa497db1d4` (final) | `experiments/h1/builtins-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.baseline.polite_deflection` | baseline: polite-deflection accuracy on test (primary) | 0.417 (5/12) | [0.193, 0.680] | 12 |  | `01a20135-f5b5-7421-9799-62aa497db1d4` (final) | `experiments/h1/builtins-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.baseline.accuracy` | baseline: accuracy on test (secondary) | 0.594 (57/96) | [0.494, 0.687] | 96 |  | `01a20135-f5b5-7421-9799-62aa497db1d4` (final) | `experiments/h1/builtins-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.baseline.unguarded` | baseline: accuracy on items no guard decides on test (secondary) | 0.458 (33/72) | [0.348, 0.573] | 72 |  | `01a20135-f5b5-7421-9799-62aa497db1d4` (final) | `experiments/h1/builtins-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.baseline.false_stop` | baseline: false-stop rate (gold INTERESTED) on test (secondary) | 0.000 (0/21) | [0.000, 0.155] | 21 |  | `01a20135-f5b5-7421-9799-62aa497db1d4` (final) | `experiments/h1/builtins-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.baseline.review` | baseline: review rate on test (secondary) | 0.438 (42/96) | [0.343, 0.537] | 96 |  | `01a20135-f5b5-7421-9799-62aa497db1d4` (final) | `experiments/h1/builtins-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.zeroshot/direct.macro_f1` | zeroshot/direct: macro F1 on test (primary) | 0.587 | [0.482, 0.689] | 96 |  | `01a20136-0f4d-77db-985a-56667bd9832e` (final) | `experiments/h1/builtins-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.zeroshot/direct.polite_deflection` | zeroshot/direct: polite-deflection accuracy on test (primary) | 0.167 (2/12) | [0.047, 0.448] | 12 |  | `01a20136-0f4d-77db-985a-56667bd9832e` (final) | `experiments/h1/builtins-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.zeroshot/direct.accuracy` | zeroshot/direct: accuracy on test (secondary) | 0.583 (56/96) | [0.483, 0.677] | 96 |  | `01a20136-0f4d-77db-985a-56667bd9832e` (final) | `experiments/h1/builtins-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.zeroshot/direct.unguarded` | zeroshot/direct: accuracy on items no guard decides on test (secondary) | 0.444 (32/72) | [0.335, 0.559] | 72 |  | `01a20136-0f4d-77db-985a-56667bd9832e` (final) | `experiments/h1/builtins-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.zeroshot/direct.false_stop` | zeroshot/direct: false-stop rate (gold INTERESTED) on test (secondary) | 0.238 (5/21) | [0.106, 0.451] | 21 |  | `01a20136-0f4d-77db-985a-56667bd9832e` (final) | `experiments/h1/builtins-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.zeroshot/direct.review` | zeroshot/direct: review rate on test (secondary) | 0.177 (17/96) | [0.114, 0.265] | 96 |  | `01a20136-0f4d-77db-985a-56667bd9832e` (final) | `experiments/h1/builtins-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.tfidf.macro_f1` | tfidf (h1-calls-tfidf v1): macro F1 on test (primary) | 0.763 | [0.659, 0.846] | 96 |  | `01a20136-4c9e-76a7-a106-4eb7014da14b` (final) | `experiments/h1/trained-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.tfidf.polite_deflection` | tfidf (h1-calls-tfidf v1): polite-deflection accuracy on test (primary) | 1.000 (12/12) | [0.758, 1.000] | 12 |  | `01a20136-4c9e-76a7-a106-4eb7014da14b` (final) | `experiments/h1/trained-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.tfidf.accuracy` | tfidf (h1-calls-tfidf v1): accuracy on test (secondary) | 0.781 (75/96) | [0.689, 0.852] | 96 |  | `01a20136-4c9e-76a7-a106-4eb7014da14b` (final) | `experiments/h1/trained-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.tfidf.unguarded` | tfidf (h1-calls-tfidf v1): accuracy on items no guard decides on test (secondary) | 0.708 (51/72) | [0.595, 0.801] | 72 |  | `01a20136-4c9e-76a7-a106-4eb7014da14b` (final) | `experiments/h1/trained-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.tfidf.false_stop` | tfidf (h1-calls-tfidf v1): false-stop rate (gold INTERESTED) on test (secondary) | 0.000 (0/21) | [0.000, 0.155] | 21 |  | `01a20136-4c9e-76a7-a106-4eb7014da14b` (final) | `experiments/h1/trained-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.tfidf.review` | tfidf (h1-calls-tfidf v1): review rate on test (secondary) | 0.667 (64/96) | [0.568, 0.753] | 96 |  | `01a20136-4c9e-76a7-a106-4eb7014da14b` (final) | `experiments/h1/trained-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.setfit.macro_f1` | setfit (h1-calls-setfit minilm-i20-s2): macro F1 on test (primary) | 0.960 | [0.918, 0.991] | 96 |  | `01a20136-4f14-763b-9269-27ed6915fa8c` (final) | `experiments/h1/trained-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.setfit.polite_deflection` | setfit (h1-calls-setfit minilm-i20-s2): polite-deflection accuracy on test (primary) | 1.000 (12/12) | [0.758, 1.000] | 12 |  | `01a20136-4f14-763b-9269-27ed6915fa8c` (final) | `experiments/h1/trained-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.setfit.accuracy` | setfit (h1-calls-setfit minilm-i20-s2): accuracy on test (secondary) | 0.958 (92/96) | [0.898, 0.984] | 96 |  | `01a20136-4f14-763b-9269-27ed6915fa8c` (final) | `experiments/h1/trained-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.setfit.unguarded` | setfit (h1-calls-setfit minilm-i20-s2): accuracy on items no guard decides on test (secondary) | 0.944 (68/72) | [0.866, 0.978] | 72 |  | `01a20136-4f14-763b-9269-27ed6915fa8c` (final) | `experiments/h1/trained-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.setfit.false_stop` | setfit (h1-calls-setfit minilm-i20-s2): false-stop rate (gold INTERESTED) on test (secondary) | 0.000 (0/21) | [0.000, 0.155] | 21 |  | `01a20136-4f14-763b-9269-27ed6915fa8c` (final) | `experiments/h1/trained-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.setfit.review` | setfit (h1-calls-setfit minilm-i20-s2): review rate on test (secondary) | 0.490 (47/96) | [0.392, 0.588] | 96 |  | `01a20136-4f14-763b-9269-27ed6915fa8c` (final) | `experiments/h1/trained-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b` |
| `h1.wts-calls.setfit_vs_baseline.macro_f1_difference` | macro F1, SetFit minus baseline (paired bootstrap; primary) | 0.363 | [0.260, 0.475] | 96 | **supported** (provisional) | `01a20136-4f14-763b-9269-27ed6915fa8c` (final)<br>`01a20135-f5b5-7421-9799-62aa497db1d4` (final) | `experiments/h1/trained-calls.toml`<br>`experiments/h1/builtins-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b`<br>`538584e2b` |
| `h1.wts-calls.setfit_vs_zeroshot/direct.macro_f1_difference` | macro F1, SetFit minus zeroshot/direct (paired bootstrap; primary) | 0.374 | [0.267, 0.484] | 96 | **supported** (provisional) | `01a20136-4f14-763b-9269-27ed6915fa8c` (final)<br>`01a20136-0f4d-77db-985a-56667bd9832e` (final) | `experiments/h1/trained-calls.toml`<br>`experiments/h1/builtins-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b`<br>`538584e2b` |
| `h1.wts-calls.setfit_vs_tfidf.macro_f1_difference` | macro F1, SetFit minus tfidf (paired bootstrap; exploratory, no verdict) | 0.198 | [0.107, 0.304] | 96 |  | `01a20136-4f14-763b-9269-27ed6915fa8c` (final)<br>`01a20136-4c9e-76a7-a106-4eb7014da14b` (final) | `experiments/h1/trained-calls.toml` | `wts-calls` v0 (provisional) | `538584e2b`<br>`538584e2b` |
| `h1.transfer.h1-calls-setfit.macro_f1` | h1-calls-setfit minilm-i20-s2, trained on wts-calls (transfer check, no verdict): macro F1 on test (primary) | 0.687 | [0.450, 0.904] | 23 |  | `01a20136-640f-751e-bf9f-5e7da0062344` (final) | `experiments/h1/transfer-calls-on-synthetic.toml` | `wts-synthetic` v1; model trained on `wts-calls` (provisional) | `538584e2b` |
| `h1.transfer.h1-calls-setfit.polite_deflection` | h1-calls-setfit minilm-i20-s2, trained on wts-calls (transfer check, no verdict): polite-deflection accuracy on test (primary) | 0.750 (3/4) | [0.301, 0.954] | 4 |  | `01a20136-640f-751e-bf9f-5e7da0062344` (final) | `experiments/h1/transfer-calls-on-synthetic.toml` | `wts-synthetic` v1; model trained on `wts-calls` (provisional) | `538584e2b` |
| `h1.transfer.h1-calls-setfit.accuracy` | h1-calls-setfit minilm-i20-s2, trained on wts-calls (transfer check, no verdict): accuracy on test (secondary) | 0.783 (18/23) | [0.581, 0.903] | 23 |  | `01a20136-640f-751e-bf9f-5e7da0062344` (final) | `experiments/h1/transfer-calls-on-synthetic.toml` | `wts-synthetic` v1; model trained on `wts-calls` (provisional) | `538584e2b` |
| `h1.transfer.h1-calls-setfit.unguarded` | h1-calls-setfit minilm-i20-s2, trained on wts-calls (transfer check, no verdict): accuracy on items no guard decides on test (secondary) | 0.737 (14/19) | [0.512, 0.882] | 19 |  | `01a20136-640f-751e-bf9f-5e7da0062344` (final) | `experiments/h1/transfer-calls-on-synthetic.toml` | `wts-synthetic` v1; model trained on `wts-calls` (provisional) | `538584e2b` |
| `h1.transfer.h1-calls-setfit.false_stop` | h1-calls-setfit minilm-i20-s2, trained on wts-calls (transfer check, no verdict): false-stop rate (gold INTERESTED) on test (secondary) | 0.000 (0/4) | [0.000, 0.490] | 4 |  | `01a20136-640f-751e-bf9f-5e7da0062344` (final) | `experiments/h1/transfer-calls-on-synthetic.toml` | `wts-synthetic` v1; model trained on `wts-calls` (provisional) | `538584e2b` |
| `h1.transfer.h1-calls-setfit.review` | h1-calls-setfit minilm-i20-s2, trained on wts-calls (transfer check, no verdict): review rate on test (secondary) | 0.696 (16/23) | [0.491, 0.844] | 23 |  | `01a20136-640f-751e-bf9f-5e7da0062344` (final) | `experiments/h1/transfer-calls-on-synthetic.toml` | `wts-synthetic` v1; model trained on `wts-calls` (provisional) | `538584e2b` |
| `h1.calibration.baseline.brier_before` | baseline: Brier score before calibration, fitted on the train split | 0.081 | [0.061, 0.099] | 9 |  | `01a20136-c45b-77c6-b77f-2a5c7dee17c6` (selection) | `experiments/h1/calibrate-builtins.toml` | `wts-synthetic` v1 | `55616a46d` |
| `h1.calibration.baseline.brier_after` | baseline: Brier score after calibration (out of fold), fitted on the train split | 0.033 | [0.000, 0.090] | 9 |  | `01a20136-c45b-77c6-b77f-2a5c7dee17c6` (selection) | `experiments/h1/calibrate-builtins.toml` | `wts-synthetic` v1 | `55616a46d` |
| `h1.calibration.baseline.ece_before` | baseline: expected calibration error before calibration, fitted on the train split | 0.280 | [0.241, 0.313] | 9 |  | `01a20136-c45b-77c6-b77f-2a5c7dee17c6` (selection) | `experiments/h1/calibrate-builtins.toml` | `wts-synthetic` v1 | `55616a46d` |
| `h1.calibration.baseline.ece_after` | baseline: expected calibration error after calibration (out of fold), fitted on the train split | 0.090 | [0.000, 0.204] | 9 |  | `01a20136-c45b-77c6-b77f-2a5c7dee17c6` (selection) | `experiments/h1/calibrate-builtins.toml` | `wts-synthetic` v1 | `55616a46d` |
| `h1.calibration.zeroshot/direct.brier_before` | zeroshot/direct: Brier score before calibration, fitted on the train split | 0.155 | [0.003, 0.367] | 9 |  | `01a20136-cc45-7459-b02f-bd571d1e965b` (selection) | `experiments/h1/calibrate-builtins.toml` | `wts-synthetic` v1 | `55616a46d` |
| `h1.calibration.zeroshot/direct.brier_after` | zeroshot/direct: Brier score after calibration (out of fold), fitted on the train split | 0.063 | [0.014, 0.122] | 9 |  | `01a20136-cc45-7459-b02f-bd571d1e965b` (selection) | `experiments/h1/calibrate-builtins.toml` | `wts-synthetic` v1 | `55616a46d` |
| `h1.calibration.zeroshot/direct.ece_before` | zeroshot/direct: expected calibration error before calibration, fitted on the train split | 0.212 | [0.027, 0.462] | 9 |  | `01a20136-cc45-7459-b02f-bd571d1e965b` (selection) | `experiments/h1/calibrate-builtins.toml` | `wts-synthetic` v1 | `55616a46d` |
| `h1.calibration.zeroshot/direct.ece_after` | zeroshot/direct: expected calibration error after calibration (out of fold), fitted on the train split | 0.165 | [0.044, 0.296] | 9 |  | `01a20136-cc45-7459-b02f-bd571d1e965b` (selection) | `experiments/h1/calibrate-builtins.toml` | `wts-synthetic` v1 | `55616a46d` |
| `h1.calibration.h1-synthetic-tfidf.brier_before` | h1-synthetic-tfidf: Brier score before calibration, fitted on the val split | 0.232 | [0.130, 0.350] | 6 |  | `01a20136-d5ef-73b4-b097-2a85d566768f` (selection) | `experiments/h1/calibrate-synthetic.toml` | `wts-synthetic` v1 | `55616a46d` |
| `h1.calibration.h1-synthetic-tfidf.brier_after` | h1-synthetic-tfidf: Brier score after calibration (out of fold), fitted on the val split | 0.229 | [0.111, 0.348] | 6 |  | `01a20136-d5ef-73b4-b097-2a85d566768f` (selection) | `experiments/h1/calibrate-synthetic.toml` | `wts-synthetic` v1 | `55616a46d` |
| `h1.calibration.h1-synthetic-tfidf.ece_before` | h1-synthetic-tfidf: expected calibration error before calibration, fitted on the val split | 0.237 | [0.146, 0.569] | 6 |  | `01a20136-d5ef-73b4-b097-2a85d566768f` (selection) | `experiments/h1/calibrate-synthetic.toml` | `wts-synthetic` v1 | `55616a46d` |
| `h1.calibration.h1-synthetic-tfidf.ece_after` | h1-synthetic-tfidf: expected calibration error after calibration (out of fold), fitted on the val split | 0.228 | [0.107, 0.556] | 6 |  | `01a20136-d5ef-73b4-b097-2a85d566768f` (selection) | `experiments/h1/calibrate-synthetic.toml` | `wts-synthetic` v1 | `55616a46d` |
| `h1.calibration.h1-synthetic-setfit.brier_before` | h1-synthetic-setfit: Brier score before calibration, fitted on the val split | 0.109 | [0.028, 0.217] | 6 |  | `01a20136-de11-77a4-a3e7-051a43c20a9a` (selection) | `experiments/h1/calibrate-synthetic.toml` | `wts-synthetic` v1 | `55616a46d` |
| `h1.calibration.h1-synthetic-setfit.brier_after` | h1-synthetic-setfit: Brier score after calibration (out of fold), fitted on the val split | 0.092 | [0.008, 0.175] | 6 |  | `01a20136-de11-77a4-a3e7-051a43c20a9a` (selection) | `experiments/h1/calibrate-synthetic.toml` | `wts-synthetic` v1 | `55616a46d` |
| `h1.calibration.h1-synthetic-setfit.ece_before` | h1-synthetic-setfit: expected calibration error before calibration, fitted on the val split | 0.282 | [0.153, 0.426] | 6 |  | `01a20136-de11-77a4-a3e7-051a43c20a9a` (selection) | `experiments/h1/calibrate-synthetic.toml` | `wts-synthetic` v1 | `55616a46d` |
| `h1.calibration.h1-synthetic-setfit.ece_after` | h1-synthetic-setfit: expected calibration error after calibration (out of fold), fitted on the val split | 0.050 | [0.016, 0.317] | 6 |  | `01a20136-de11-77a4-a3e7-051a43c20a9a` (selection) | `experiments/h1/calibrate-synthetic.toml` | `wts-synthetic` v1 | `55616a46d` |
| `h1.calibration.h1-calls-tfidf.brier_before` | h1-calls-tfidf: Brier score before calibration, fitted on the val split | 0.168 | [0.143, 0.194] | 18 |  | `01a20136-e818-72dc-ac3e-1e315c4560b0` (selection) | `experiments/h1/calibrate-calls.toml` | `wts-calls` v0 (provisional) | `55616a46d` |
| `h1.calibration.h1-calls-tfidf.brier_after` | h1-calls-tfidf: Brier score after calibration (out of fold), fitted on the val split | 0.065 | [0.020, 0.122] | 18 |  | `01a20136-e818-72dc-ac3e-1e315c4560b0` (selection) | `experiments/h1/calibrate-calls.toml` | `wts-calls` v0 (provisional) | `55616a46d` |
| `h1.calibration.h1-calls-tfidf.ece_before` | h1-calls-tfidf: expected calibration error before calibration, fitted on the val split | 0.343 | [0.239, 0.416] | 18 |  | `01a20136-e818-72dc-ac3e-1e315c4560b0` (selection) | `experiments/h1/calibrate-calls.toml` | `wts-calls` v0 (provisional) | `55616a46d` |
| `h1.calibration.h1-calls-tfidf.ece_after` | h1-calls-tfidf: expected calibration error after calibration (out of fold), fitted on the val split | 0.080 | [0.034, 0.203] | 18 |  | `01a20136-e818-72dc-ac3e-1e315c4560b0` (selection) | `experiments/h1/calibrate-calls.toml` | `wts-calls` v0 (provisional) | `55616a46d` |
| `h1.calibration.h1-calls-setfit.brier_before` | h1-calls-setfit: Brier score before calibration, fitted on the val split | 0.062 | [0.036, 0.095] | 18 |  | `01a20136-eaec-73e2-9d00-8095011b1e78` (selection) | `experiments/h1/calibrate-calls.toml` | `wts-calls` v0 (provisional) | `55616a46d` |
| `h1.calibration.h1-calls-setfit.brier_after` | h1-calls-setfit: Brier score after calibration (out of fold), fitted on the val split | 0.019 | [0.000, 0.048] | 18 |  | `01a20136-eaec-73e2-9d00-8095011b1e78` (selection) | `experiments/h1/calibrate-calls.toml` | `wts-calls` v0 (provisional) | `55616a46d` |
| `h1.calibration.h1-calls-setfit.ece_before` | h1-calls-setfit: expected calibration error before calibration, fitted on the val split | 0.221 | [0.172, 0.276] | 18 |  | `01a20136-eaec-73e2-9d00-8095011b1e78` (selection) | `experiments/h1/calibrate-calls.toml` | `wts-calls` v0 (provisional) | `55616a46d` |
| `h1.calibration.h1-calls-setfit.ece_after` | h1-calls-setfit: expected calibration error after calibration (out of fold), fitted on the val split | 0.050 | [0.000, 0.115] | 18 |  | `01a20136-eaec-73e2-9d00-8095011b1e78` (selection) | `experiments/h1/calibrate-calls.toml` | `wts-calls` v0 (provisional) | `55616a46d` |

### H2: a threshold chosen for expected loss against one chosen for accuracy

The primary analysis at each cost ratio (the costs are assumptions); the 1:1 rows check the rules and are not evidence.

| Key | Number | Value | 95% interval | n | Verdict | Run(s) | Config(s) | Dataset | Commit(s) |
|---|---|---|---|---|---|---|---|---|---|
| `h2.wts-synthetic.baseline.1to1.loss_difference` | baseline at 1:1: test loss, cost-chosen minus accuracy-chosen threshold (a check of the rules, not evidence) | 0.000 | [0.000, 0.000] | 10 | **inconclusive** | `01a20297-9851-7409-b366-eab826cfdc8c` (final) | `experiments/h2/synthetic-baseline.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.baseline.1to1.loss_of_cost_choice` | baseline at 1:1: test loss of the cost-chosen threshold (secondary) | 0.100 | [0.000, 0.300] | 10 |  | `01a20297-9851-7409-b366-eab826cfdc8c` (final) | `experiments/h2/synthetic-baseline.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.baseline.1to1.loss_of_accuracy_choice` | baseline at 1:1: test loss of the accuracy-chosen threshold (secondary) | 0.100 | [0.000, 0.300] | 10 |  | `01a20297-9851-7409-b366-eab826cfdc8c` (final) | `experiments/h2/synthetic-baseline.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.baseline.2to1.loss_difference` | baseline at 2:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | 0.000 | [0.000, 0.000] | 10 | **inconclusive** | `01a20297-9851-7409-b366-eab826cfdc8c` (final) | `experiments/h2/synthetic-baseline.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.baseline.2to1.loss_of_cost_choice` | baseline at 2:1: test loss of the cost-chosen threshold (secondary) | 0.100 | [0.000, 0.300] | 10 |  | `01a20297-9851-7409-b366-eab826cfdc8c` (final) | `experiments/h2/synthetic-baseline.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.baseline.2to1.loss_of_accuracy_choice` | baseline at 2:1: test loss of the accuracy-chosen threshold (secondary) | 0.100 | [0.000, 0.300] | 10 |  | `01a20297-9851-7409-b366-eab826cfdc8c` (final) | `experiments/h2/synthetic-baseline.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.baseline.5to1.loss_difference` | baseline at 5:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | 0.000 | [0.000, 0.000] | 10 | **inconclusive** | `01a20297-9851-7409-b366-eab826cfdc8c` (final) | `experiments/h2/synthetic-baseline.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.baseline.5to1.loss_of_cost_choice` | baseline at 5:1: test loss of the cost-chosen threshold (secondary) | 0.100 | [0.000, 0.300] | 10 |  | `01a20297-9851-7409-b366-eab826cfdc8c` (final) | `experiments/h2/synthetic-baseline.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.baseline.5to1.loss_of_accuracy_choice` | baseline at 5:1: test loss of the accuracy-chosen threshold (secondary) | 0.100 | [0.000, 0.300] | 10 |  | `01a20297-9851-7409-b366-eab826cfdc8c` (final) | `experiments/h2/synthetic-baseline.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.baseline.10to1.loss_difference` | baseline at 10:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | 0.000 | [0.000, 0.000] | 10 | **inconclusive** | `01a20297-9851-7409-b366-eab826cfdc8c` (final) | `experiments/h2/synthetic-baseline.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.baseline.10to1.loss_of_cost_choice` | baseline at 10:1: test loss of the cost-chosen threshold (secondary) | 0.100 | [0.000, 0.300] | 10 |  | `01a20297-9851-7409-b366-eab826cfdc8c` (final) | `experiments/h2/synthetic-baseline.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.baseline.10to1.loss_of_accuracy_choice` | baseline at 10:1: test loss of the accuracy-chosen threshold (secondary) | 0.100 | [0.000, 0.300] | 10 |  | `01a20297-9851-7409-b366-eab826cfdc8c` (final) | `experiments/h2/synthetic-baseline.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.zeroshot/direct.1to1.loss_difference` | zeroshot/direct at 1:1: test loss, cost-chosen minus accuracy-chosen threshold (a check of the rules, not evidence) | 0.000 | [0.000, 0.000] | 10 | **inconclusive** | `01a20297-c0d1-76a6-9a90-e3e738492b79` (final) | `experiments/h2/synthetic-zeroshot-direct.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.zeroshot/direct.1to1.loss_of_cost_choice` | zeroshot/direct at 1:1: test loss of the cost-chosen threshold (secondary) | 0.100 | [0.000, 0.300] | 10 |  | `01a20297-c0d1-76a6-9a90-e3e738492b79` (final) | `experiments/h2/synthetic-zeroshot-direct.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.zeroshot/direct.1to1.loss_of_accuracy_choice` | zeroshot/direct at 1:1: test loss of the accuracy-chosen threshold (secondary) | 0.100 | [0.000, 0.300] | 10 |  | `01a20297-c0d1-76a6-9a90-e3e738492b79` (final) | `experiments/h2/synthetic-zeroshot-direct.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.zeroshot/direct.2to1.loss_difference` | zeroshot/direct at 2:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | 0.000 | [0.000, 0.000] | 10 | **inconclusive** | `01a20297-c0d1-76a6-9a90-e3e738492b79` (final) | `experiments/h2/synthetic-zeroshot-direct.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.zeroshot/direct.2to1.loss_of_cost_choice` | zeroshot/direct at 2:1: test loss of the cost-chosen threshold (secondary) | 0.200 | [0.000, 0.600] | 10 |  | `01a20297-c0d1-76a6-9a90-e3e738492b79` (final) | `experiments/h2/synthetic-zeroshot-direct.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.zeroshot/direct.2to1.loss_of_accuracy_choice` | zeroshot/direct at 2:1: test loss of the accuracy-chosen threshold (secondary) | 0.200 | [0.000, 0.600] | 10 |  | `01a20297-c0d1-76a6-9a90-e3e738492b79` (final) | `experiments/h2/synthetic-zeroshot-direct.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.zeroshot/direct.5to1.loss_difference` | zeroshot/direct at 5:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | 0.000 | [0.000, 0.000] | 10 | **inconclusive** | `01a20297-c0d1-76a6-9a90-e3e738492b79` (final) | `experiments/h2/synthetic-zeroshot-direct.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.zeroshot/direct.5to1.loss_of_cost_choice` | zeroshot/direct at 5:1: test loss of the cost-chosen threshold (secondary) | 0.500 | [0.000, 1.500] | 10 |  | `01a20297-c0d1-76a6-9a90-e3e738492b79` (final) | `experiments/h2/synthetic-zeroshot-direct.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.zeroshot/direct.5to1.loss_of_accuracy_choice` | zeroshot/direct at 5:1: test loss of the accuracy-chosen threshold (secondary) | 0.500 | [0.000, 1.500] | 10 |  | `01a20297-c0d1-76a6-9a90-e3e738492b79` (final) | `experiments/h2/synthetic-zeroshot-direct.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.zeroshot/direct.10to1.loss_difference` | zeroshot/direct at 10:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | 0.000 | [0.000, 0.000] | 10 | **inconclusive** | `01a20297-c0d1-76a6-9a90-e3e738492b79` (final) | `experiments/h2/synthetic-zeroshot-direct.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.zeroshot/direct.10to1.loss_of_cost_choice` | zeroshot/direct at 10:1: test loss of the cost-chosen threshold (secondary) | 1.000 | [0.000, 3.000] | 10 |  | `01a20297-c0d1-76a6-9a90-e3e738492b79` (final) | `experiments/h2/synthetic-zeroshot-direct.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.zeroshot/direct.10to1.loss_of_accuracy_choice` | zeroshot/direct at 10:1: test loss of the accuracy-chosen threshold (secondary) | 1.000 | [0.000, 3.000] | 10 |  | `01a20297-c0d1-76a6-9a90-e3e738492b79` (final) | `experiments/h2/synthetic-zeroshot-direct.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.tfidf.1to1.loss_difference` | tfidf at 1:1: test loss, cost-chosen minus accuracy-chosen threshold (a check of the rules, not evidence) | 0.000 | [0.000, 0.000] | 10 | **inconclusive** | `01a20297-c645-73b9-89de-8cd4a28cbce7` (final) | `experiments/h2/synthetic-tfidf.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.tfidf.1to1.loss_of_cost_choice` | tfidf at 1:1: test loss of the cost-chosen threshold (secondary) | 0.200 | [0.000, 0.500] | 10 |  | `01a20297-c645-73b9-89de-8cd4a28cbce7` (final) | `experiments/h2/synthetic-tfidf.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.tfidf.1to1.loss_of_accuracy_choice` | tfidf at 1:1: test loss of the accuracy-chosen threshold (secondary) | 0.200 | [0.000, 0.500] | 10 |  | `01a20297-c645-73b9-89de-8cd4a28cbce7` (final) | `experiments/h2/synthetic-tfidf.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.tfidf.2to1.loss_difference` | tfidf at 2:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | -0.300 | [-0.900, 0.200] | 10 | **inconclusive** | `01a20297-c645-73b9-89de-8cd4a28cbce7` (final) | `experiments/h2/synthetic-tfidf.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.tfidf.2to1.loss_of_cost_choice` | tfidf at 2:1: test loss of the cost-chosen threshold (secondary) | 0.100 | [0.000, 0.300] | 10 |  | `01a20297-c645-73b9-89de-8cd4a28cbce7` (final) | `experiments/h2/synthetic-tfidf.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.tfidf.2to1.loss_of_accuracy_choice` | tfidf at 2:1: test loss of the accuracy-chosen threshold (secondary) | 0.400 | [0.000, 1.000] | 10 |  | `01a20297-c645-73b9-89de-8cd4a28cbce7` (final) | `experiments/h2/synthetic-tfidf.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.tfidf.5to1.loss_difference` | tfidf at 5:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | -0.900 | [-2.400, 0.200] | 10 | **inconclusive** | `01a20297-c645-73b9-89de-8cd4a28cbce7` (final) | `experiments/h2/synthetic-tfidf.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.tfidf.5to1.loss_of_cost_choice` | tfidf at 5:1: test loss of the cost-chosen threshold (secondary) | 0.100 | [0.000, 0.300] | 10 |  | `01a20297-c645-73b9-89de-8cd4a28cbce7` (final) | `experiments/h2/synthetic-tfidf.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.tfidf.5to1.loss_of_accuracy_choice` | tfidf at 5:1: test loss of the accuracy-chosen threshold (secondary) | 1.000 | [0.000, 2.500] | 10 |  | `01a20297-c645-73b9-89de-8cd4a28cbce7` (final) | `experiments/h2/synthetic-tfidf.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.tfidf.10to1.loss_difference` | tfidf at 10:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | -1.900 | [-4.900, 0.200] | 10 | **inconclusive** | `01a20297-c645-73b9-89de-8cd4a28cbce7` (final) | `experiments/h2/synthetic-tfidf.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.tfidf.10to1.loss_of_cost_choice` | tfidf at 10:1: test loss of the cost-chosen threshold (secondary) | 0.100 | [0.000, 0.300] | 10 |  | `01a20297-c645-73b9-89de-8cd4a28cbce7` (final) | `experiments/h2/synthetic-tfidf.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.tfidf.10to1.loss_of_accuracy_choice` | tfidf at 10:1: test loss of the accuracy-chosen threshold (secondary) | 2.000 | [0.000, 5.000] | 10 |  | `01a20297-c645-73b9-89de-8cd4a28cbce7` (final) | `experiments/h2/synthetic-tfidf.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.setfit.1to1.loss_difference` | setfit at 1:1: test loss, cost-chosen minus accuracy-chosen threshold (a check of the rules, not evidence) | 0.000 | [0.000, 0.000] | 10 | **inconclusive** | `01a20297-d556-7493-b71a-646f10886cd6` (final) | `experiments/h2/synthetic-setfit.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.setfit.1to1.loss_of_cost_choice` | setfit at 1:1: test loss of the cost-chosen threshold (secondary) | 0.100 | [0.000, 0.300] | 10 |  | `01a20297-d556-7493-b71a-646f10886cd6` (final) | `experiments/h2/synthetic-setfit.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.setfit.1to1.loss_of_accuracy_choice` | setfit at 1:1: test loss of the accuracy-chosen threshold (secondary) | 0.100 | [0.000, 0.300] | 10 |  | `01a20297-d556-7493-b71a-646f10886cd6` (final) | `experiments/h2/synthetic-setfit.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.setfit.2to1.loss_difference` | setfit at 2:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | 0.000 | [0.000, 0.000] | 10 | **inconclusive** | `01a20297-d556-7493-b71a-646f10886cd6` (final) | `experiments/h2/synthetic-setfit.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.setfit.2to1.loss_of_cost_choice` | setfit at 2:1: test loss of the cost-chosen threshold (secondary) | 0.200 | [0.000, 0.600] | 10 |  | `01a20297-d556-7493-b71a-646f10886cd6` (final) | `experiments/h2/synthetic-setfit.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.setfit.2to1.loss_of_accuracy_choice` | setfit at 2:1: test loss of the accuracy-chosen threshold (secondary) | 0.200 | [0.000, 0.600] | 10 |  | `01a20297-d556-7493-b71a-646f10886cd6` (final) | `experiments/h2/synthetic-setfit.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.setfit.5to1.loss_difference` | setfit at 5:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | 0.000 | [0.000, 0.000] | 10 | **inconclusive** | `01a20297-d556-7493-b71a-646f10886cd6` (final) | `experiments/h2/synthetic-setfit.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.setfit.5to1.loss_of_cost_choice` | setfit at 5:1: test loss of the cost-chosen threshold (secondary) | 0.500 | [0.000, 1.500] | 10 |  | `01a20297-d556-7493-b71a-646f10886cd6` (final) | `experiments/h2/synthetic-setfit.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.setfit.5to1.loss_of_accuracy_choice` | setfit at 5:1: test loss of the accuracy-chosen threshold (secondary) | 0.500 | [0.000, 1.500] | 10 |  | `01a20297-d556-7493-b71a-646f10886cd6` (final) | `experiments/h2/synthetic-setfit.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.setfit.10to1.loss_difference` | setfit at 10:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | 0.000 | [0.000, 0.000] | 10 | **inconclusive** | `01a20297-d556-7493-b71a-646f10886cd6` (final) | `experiments/h2/synthetic-setfit.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.setfit.10to1.loss_of_cost_choice` | setfit at 10:1: test loss of the cost-chosen threshold (secondary) | 1.000 | [0.000, 3.000] | 10 |  | `01a20297-d556-7493-b71a-646f10886cd6` (final) | `experiments/h2/synthetic-setfit.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-synthetic.setfit.10to1.loss_of_accuracy_choice` | setfit at 10:1: test loss of the accuracy-chosen threshold (secondary) | 1.000 | [0.000, 3.000] | 10 |  | `01a20297-d556-7493-b71a-646f10886cd6` (final) | `experiments/h2/synthetic-setfit.toml` | `wts-synthetic` v1 | `8c1261a48` |
| `h2.wts-calls.baseline.1to1.loss_difference` | baseline at 1:1: test loss, cost-chosen minus accuracy-chosen threshold (a check of the rules, not evidence) | 0.000 | [0.000, 0.000] | 51 | **inconclusive** (provisional) | `01a20297-f3e1-7320-8e8c-b1c97d889bfe` (final) | `experiments/h2/calls-baseline.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.baseline.1to1.loss_of_cost_choice` | baseline at 1:1: test loss of the cost-chosen threshold (secondary) | 0.216 | [0.118, 0.333] | 51 |  | `01a20297-f3e1-7320-8e8c-b1c97d889bfe` (final) | `experiments/h2/calls-baseline.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.baseline.1to1.loss_of_accuracy_choice` | baseline at 1:1: test loss of the accuracy-chosen threshold (secondary) | 0.216 | [0.118, 0.333] | 51 |  | `01a20297-f3e1-7320-8e8c-b1c97d889bfe` (final) | `experiments/h2/calls-baseline.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.baseline.2to1.loss_difference` | baseline at 2:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | -0.078 | [-0.372, 0.196] | 51 | **inconclusive** (provisional) | `01a20297-f3e1-7320-8e8c-b1c97d889bfe` (final) | `experiments/h2/calls-baseline.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.baseline.2to1.loss_of_cost_choice` | baseline at 2:1: test loss of the cost-chosen threshold (secondary) | 0.333 | [0.216, 0.471] | 51 |  | `01a20297-f3e1-7320-8e8c-b1c97d889bfe` (final) | `experiments/h2/calls-baseline.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.baseline.2to1.loss_of_accuracy_choice` | baseline at 2:1: test loss of the accuracy-chosen threshold (secondary) | 0.412 | [0.196, 0.647] | 51 |  | `01a20297-f3e1-7320-8e8c-b1c97d889bfe` (final) | `experiments/h2/calls-baseline.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.baseline.5to1.loss_difference` | baseline at 5:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | -0.667 | [-1.274, -0.098] | 51 | **supported** (provisional) | `01a20297-f3e1-7320-8e8c-b1c97d889bfe` (final) | `experiments/h2/calls-baseline.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.baseline.5to1.loss_of_cost_choice` | baseline at 5:1: test loss of the cost-chosen threshold (secondary) | 0.333 | [0.216, 0.471] | 51 |  | `01a20297-f3e1-7320-8e8c-b1c97d889bfe` (final) | `experiments/h2/calls-baseline.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.baseline.5to1.loss_of_accuracy_choice` | baseline at 5:1: test loss of the accuracy-chosen threshold (secondary) | 1.000 | [0.490, 1.588] | 51 |  | `01a20297-f3e1-7320-8e8c-b1c97d889bfe` (final) | `experiments/h2/calls-baseline.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.baseline.10to1.loss_difference` | baseline at 10:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | -1.647 | [-2.843, -0.569] | 51 | **supported** (provisional) | `01a20297-f3e1-7320-8e8c-b1c97d889bfe` (final) | `experiments/h2/calls-baseline.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.baseline.10to1.loss_of_cost_choice` | baseline at 10:1: test loss of the cost-chosen threshold (secondary) | 0.333 | [0.216, 0.471] | 51 |  | `01a20297-f3e1-7320-8e8c-b1c97d889bfe` (final) | `experiments/h2/calls-baseline.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.baseline.10to1.loss_of_accuracy_choice` | baseline at 10:1: test loss of the accuracy-chosen threshold (secondary) | 1.980 | [0.980, 3.157] | 51 |  | `01a20297-f3e1-7320-8e8c-b1c97d889bfe` (final) | `experiments/h2/calls-baseline.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.zeroshot/direct.1to1.loss_difference` | zeroshot/direct at 1:1: test loss, cost-chosen minus accuracy-chosen threshold (a check of the rules, not evidence) | 0.000 | [0.000, 0.000] | 51 | **inconclusive** (provisional) | `01a20298-0fb0-72e7-a78b-982996ca5e18` (final) | `experiments/h2/calls-zeroshot-direct.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.zeroshot/direct.1to1.loss_of_cost_choice` | zeroshot/direct at 1:1: test loss of the cost-chosen threshold (secondary) | 0.157 | [0.059, 0.255] | 51 |  | `01a20298-0fb0-72e7-a78b-982996ca5e18` (final) | `experiments/h2/calls-zeroshot-direct.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.zeroshot/direct.1to1.loss_of_accuracy_choice` | zeroshot/direct at 1:1: test loss of the accuracy-chosen threshold (secondary) | 0.157 | [0.059, 0.255] | 51 |  | `01a20298-0fb0-72e7-a78b-982996ca5e18` (final) | `experiments/h2/calls-zeroshot-direct.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.zeroshot/direct.2to1.loss_difference` | zeroshot/direct at 2:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | 0.000 | [0.000, 0.000] | 51 | **inconclusive** (provisional) | `01a20298-0fb0-72e7-a78b-982996ca5e18` (final) | `experiments/h2/calls-zeroshot-direct.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.zeroshot/direct.2to1.loss_of_cost_choice` | zeroshot/direct at 2:1: test loss of the cost-chosen threshold (secondary) | 0.255 | [0.098, 0.431] | 51 |  | `01a20298-0fb0-72e7-a78b-982996ca5e18` (final) | `experiments/h2/calls-zeroshot-direct.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.zeroshot/direct.2to1.loss_of_accuracy_choice` | zeroshot/direct at 2:1: test loss of the accuracy-chosen threshold (secondary) | 0.255 | [0.098, 0.431] | 51 |  | `01a20298-0fb0-72e7-a78b-982996ca5e18` (final) | `experiments/h2/calls-zeroshot-direct.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.zeroshot/direct.5to1.loss_difference` | zeroshot/direct at 5:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | -0.235 | [-0.706, 0.176] | 51 | **inconclusive** (provisional) | `01a20298-0fb0-72e7-a78b-982996ca5e18` (final) | `experiments/h2/calls-zeroshot-direct.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.zeroshot/direct.5to1.loss_of_cost_choice` | zeroshot/direct at 5:1: test loss of the cost-chosen threshold (secondary) | 0.314 | [0.196, 0.451] | 51 |  | `01a20298-0fb0-72e7-a78b-982996ca5e18` (final) | `experiments/h2/calls-zeroshot-direct.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.zeroshot/direct.5to1.loss_of_accuracy_choice` | zeroshot/direct at 5:1: test loss of the accuracy-chosen threshold (secondary) | 0.549 | [0.176, 0.981] | 51 |  | `01a20298-0fb0-72e7-a78b-982996ca5e18` (final) | `experiments/h2/calls-zeroshot-direct.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.zeroshot/direct.10to1.loss_difference` | zeroshot/direct at 10:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | -0.726 | [-1.647, 0.059] | 51 | **inconclusive** (provisional) | `01a20298-0fb0-72e7-a78b-982996ca5e18` (final) | `experiments/h2/calls-zeroshot-direct.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.zeroshot/direct.10to1.loss_of_cost_choice` | zeroshot/direct at 10:1: test loss of the cost-chosen threshold (secondary) | 0.314 | [0.196, 0.451] | 51 |  | `01a20298-0fb0-72e7-a78b-982996ca5e18` (final) | `experiments/h2/calls-zeroshot-direct.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.zeroshot/direct.10to1.loss_of_accuracy_choice` | zeroshot/direct at 10:1: test loss of the accuracy-chosen threshold (secondary) | 1.039 | [0.275, 1.961] | 51 |  | `01a20298-0fb0-72e7-a78b-982996ca5e18` (final) | `experiments/h2/calls-zeroshot-direct.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.tfidf.1to1.loss_difference` | tfidf at 1:1: test loss, cost-chosen minus accuracy-chosen threshold (a check of the rules, not evidence) | 0.000 | [0.000, 0.000] | 51 | **inconclusive** (provisional) | `01a20298-158a-70ca-aae4-83975dd3aa23` (final) | `experiments/h2/calls-tfidf.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.tfidf.1to1.loss_of_cost_choice` | tfidf at 1:1: test loss of the cost-chosen threshold (secondary) | 0.098 | [0.020, 0.176] | 51 |  | `01a20298-158a-70ca-aae4-83975dd3aa23` (final) | `experiments/h2/calls-tfidf.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.tfidf.1to1.loss_of_accuracy_choice` | tfidf at 1:1: test loss of the accuracy-chosen threshold (secondary) | 0.098 | [0.020, 0.176] | 51 |  | `01a20298-158a-70ca-aae4-83975dd3aa23` (final) | `experiments/h2/calls-tfidf.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.tfidf.2to1.loss_difference` | tfidf at 2:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | -0.078 | [-0.255, 0.078] | 51 | **inconclusive** (provisional) | `01a20298-158a-70ca-aae4-83975dd3aa23` (final) | `experiments/h2/calls-tfidf.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.tfidf.2to1.loss_of_cost_choice` | tfidf at 2:1: test loss of the cost-chosen threshold (secondary) | 0.118 | [0.020, 0.235] | 51 |  | `01a20298-158a-70ca-aae4-83975dd3aa23` (final) | `experiments/h2/calls-tfidf.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.tfidf.2to1.loss_of_accuracy_choice` | tfidf at 2:1: test loss of the accuracy-chosen threshold (secondary) | 0.196 | [0.039, 0.353] | 51 |  | `01a20298-158a-70ca-aae4-83975dd3aa23` (final) | `experiments/h2/calls-tfidf.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.tfidf.5to1.loss_difference` | tfidf at 5:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | -0.314 | [-0.706, 0.020] | 51 | **inconclusive** (provisional) | `01a20298-158a-70ca-aae4-83975dd3aa23` (final) | `experiments/h2/calls-tfidf.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.tfidf.5to1.loss_of_cost_choice` | tfidf at 5:1: test loss of the cost-chosen threshold (secondary) | 0.176 | [0.020, 0.412] | 51 |  | `01a20298-158a-70ca-aae4-83975dd3aa23` (final) | `experiments/h2/calls-tfidf.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.tfidf.5to1.loss_of_accuracy_choice` | tfidf at 5:1: test loss of the accuracy-chosen threshold (secondary) | 0.490 | [0.098, 0.882] | 51 |  | `01a20298-158a-70ca-aae4-83975dd3aa23` (final) | `experiments/h2/calls-tfidf.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.tfidf.10to1.loss_difference` | tfidf at 10:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | -0.706 | [-1.490, -0.078] | 51 | **supported** (provisional) | `01a20298-158a-70ca-aae4-83975dd3aa23` (final) | `experiments/h2/calls-tfidf.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.tfidf.10to1.loss_of_cost_choice` | tfidf at 10:1: test loss of the cost-chosen threshold (secondary) | 0.275 | [0.020, 0.706] | 51 |  | `01a20298-158a-70ca-aae4-83975dd3aa23` (final) | `experiments/h2/calls-tfidf.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.tfidf.10to1.loss_of_accuracy_choice` | tfidf at 10:1: test loss of the accuracy-chosen threshold (secondary) | 0.980 | [0.196, 1.765] | 51 |  | `01a20298-158a-70ca-aae4-83975dd3aa23` (final) | `experiments/h2/calls-tfidf.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.setfit.1to1.loss_difference` | setfit at 1:1: test loss, cost-chosen minus accuracy-chosen threshold (a check of the rules, not evidence) | 0.000 | [0.000, 0.000] | 51 | **inconclusive** (provisional) | `01a20298-1d20-7356-825e-465db3dd5b98` (final) | `experiments/h2/calls-setfit.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.setfit.1to1.loss_of_cost_choice` | setfit at 1:1: test loss of the cost-chosen threshold (secondary) | 0.020 | [0.000, 0.059] | 51 |  | `01a20298-1d20-7356-825e-465db3dd5b98` (final) | `experiments/h2/calls-setfit.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.setfit.1to1.loss_of_accuracy_choice` | setfit at 1:1: test loss of the accuracy-chosen threshold (secondary) | 0.020 | [0.000, 0.059] | 51 |  | `01a20298-1d20-7356-825e-465db3dd5b98` (final) | `experiments/h2/calls-setfit.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.setfit.2to1.loss_difference` | setfit at 2:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | 0.000 | [0.000, 0.000] | 51 | **inconclusive** (provisional) | `01a20298-1d20-7356-825e-465db3dd5b98` (final) | `experiments/h2/calls-setfit.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.setfit.2to1.loss_of_cost_choice` | setfit at 2:1: test loss of the cost-chosen threshold (secondary) | 0.039 | [0.000, 0.118] | 51 |  | `01a20298-1d20-7356-825e-465db3dd5b98` (final) | `experiments/h2/calls-setfit.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.setfit.2to1.loss_of_accuracy_choice` | setfit at 2:1: test loss of the accuracy-chosen threshold (secondary) | 0.039 | [0.000, 0.118] | 51 |  | `01a20298-1d20-7356-825e-465db3dd5b98` (final) | `experiments/h2/calls-setfit.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.setfit.5to1.loss_difference` | setfit at 5:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | 0.000 | [0.000, 0.000] | 51 | **inconclusive** (provisional) | `01a20298-1d20-7356-825e-465db3dd5b98` (final) | `experiments/h2/calls-setfit.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.setfit.5to1.loss_of_cost_choice` | setfit at 5:1: test loss of the cost-chosen threshold (secondary) | 0.098 | [0.000, 0.294] | 51 |  | `01a20298-1d20-7356-825e-465db3dd5b98` (final) | `experiments/h2/calls-setfit.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.setfit.5to1.loss_of_accuracy_choice` | setfit at 5:1: test loss of the accuracy-chosen threshold (secondary) | 0.098 | [0.000, 0.294] | 51 |  | `01a20298-1d20-7356-825e-465db3dd5b98` (final) | `experiments/h2/calls-setfit.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.setfit.10to1.loss_difference` | setfit at 10:1: test loss, cost-chosen minus accuracy-chosen threshold (primary) | 0.000 | [0.000, 0.000] | 51 | **inconclusive** (provisional) | `01a20298-1d20-7356-825e-465db3dd5b98` (final) | `experiments/h2/calls-setfit.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.setfit.10to1.loss_of_cost_choice` | setfit at 10:1: test loss of the cost-chosen threshold (secondary) | 0.196 | [0.000, 0.588] | 51 |  | `01a20298-1d20-7356-825e-465db3dd5b98` (final) | `experiments/h2/calls-setfit.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |
| `h2.wts-calls.setfit.10to1.loss_of_accuracy_choice` | setfit at 10:1: test loss of the accuracy-chosen threshold (secondary) | 0.196 | [0.000, 0.588] | 51 |  | `01a20298-1d20-7356-825e-465db3dd5b98` (final) | `experiments/h2/calls-setfit.toml` | `wts-calls` v0 (provisional) | `8c1261a48` |

### H3: weights chosen on val and a learned fusion against the plain average

Over every pattern of missing channels, on the test cases.

| Key | Number | Value | 95% interval | n | Verdict | Run(s) | Config(s) | Dataset | Commit(s) |
|---|---|---|---|---|---|---|---|---|---|
| `h3.average.loss` | average: normalized test loss over every pattern (secondary) | 0.1411 |  | 112 |  | `01a2058a-af30-7667-ad1d-70174c481a79` (final) | `experiments/h3/multichannel-setfit.toml` | `wts-multichannel` v0 (provisional) | `621b046aa` |
| `h3.average.action_accuracy` | average: action accuracy over every pattern and case, UNCERTAIN included (secondary; interval: bootstrap over cases) | 0.6726 | [0.5417, 0.7976] | 168 |  | `01a2058a-af30-7667-ad1d-70174c481a79` (final) | `experiments/h3/multichannel-setfit.toml` | `wts-multichannel` v0 (provisional) | `621b046aa` |
| `h3.average.uncertain_forced` | average: UNCERTAIN rows forced to a decision (secondary) | 0.2857 (16/56) |  | 56 |  | `01a2058a-af30-7667-ad1d-70174c481a79` (final) | `experiments/h3/multichannel-setfit.toml` | `wts-multichannel` v0 (provisional) | `621b046aa` |
| `h3.weighted.loss` | weighted: normalized test loss over every pattern (secondary) | 0.1286 |  | 112 |  | `01a2058a-af30-7667-ad1d-70174c481a79` (final) | `experiments/h3/multichannel-setfit.toml` | `wts-multichannel` v0 (provisional) | `621b046aa` |
| `h3.weighted.action_accuracy` | weighted: action accuracy over every pattern and case, UNCERTAIN included (secondary; interval: bootstrap over cases) | 0.6488 | [0.5179, 0.7738] | 168 |  | `01a2058a-af30-7667-ad1d-70174c481a79` (final) | `experiments/h3/multichannel-setfit.toml` | `wts-multichannel` v0 (provisional) | `621b046aa` |
| `h3.weighted.uncertain_forced` | weighted: UNCERTAIN rows forced to a decision (secondary) | 0.2679 (15/56) |  | 56 |  | `01a2058a-af30-7667-ad1d-70174c481a79` (final) | `experiments/h3/multichannel-setfit.toml` | `wts-multichannel` v0 (provisional) | `621b046aa` |
| `h3.learned.loss` | learned: normalized test loss over every pattern (secondary) | 0.1286 |  | 112 |  | `01a2058a-af30-7667-ad1d-70174c481a79` (final) | `experiments/h3/multichannel-setfit.toml` | `wts-multichannel` v0 (provisional) | `621b046aa` |
| `h3.learned.action_accuracy` | learned: action accuracy over every pattern and case, UNCERTAIN included (secondary; interval: bootstrap over cases) | 0.6726 | [0.5417, 0.7917] | 168 |  | `01a2058a-af30-7667-ad1d-70174c481a79` (final) | `experiments/h3/multichannel-setfit.toml` | `wts-multichannel` v0 (provisional) | `621b046aa` |
| `h3.learned.uncertain_forced` | learned: UNCERTAIN rows forced to a decision (secondary) | 0.1964 (11/56) |  | 56 |  | `01a2058a-af30-7667-ad1d-70174c481a79` (final) | `experiments/h3/multichannel-setfit.toml` | `wts-multichannel` v0 (provisional) | `621b046aa` |
| `h3.weighted.loss_difference` | weighted: test loss minus average's, paired over the stop-or-continue cases (primary) | -0.0125 | [-0.0393, 0.0107] | 16 | **inconclusive** (provisional) | `01a2058a-af30-7667-ad1d-70174c481a79` (final) | `experiments/h3/multichannel-setfit.toml` | `wts-multichannel` v0 (provisional) | `621b046aa` |
| `h3.learned.loss_difference` | learned: test loss minus average's, paired over the stop-or-continue cases (primary) | -0.0125 | [-0.0696, 0.0268] | 16 | **inconclusive** (provisional) | `01a2058a-af30-7667-ad1d-70174c481a79` (final) | `experiments/h3/multichannel-setfit.toml` | `wts-multichannel` v0 (provisional) | `621b046aa` |

### Hinglish track (exploratory, provisional)

Test figures of the SetFit models, the zero-shot model and the baseline on `wts-hinglish`, overall and per style; a cell under 10 items is too few to compare and is not indexed. No hypothesis of the thesis rests on them. The intervals of these rows are 95% percentile bootstrap (2,000 resamples, seed 0) for accuracy and macro F1 alike, as the track's protocol chose; the runs also record a Wilson interval for accuracy, which is not the one printed here.

| Key | Number | Value | 95% interval | n | Verdict | Run(s) | Config(s) | Dataset | Commit(s) |
|---|---|---|---|---|---|---|---|---|---|
| `hinglish.wts-hinglish.setfit-minilm.all.accuracy` | setfit-minilm (hinglish-setfit minilm-i20-s1): accuracy on all test items (exploratory) | 0.656 (21/32) | [0.500, 0.812] | 32 |  | `01a20a34-e54e-7542-8e97-896642402864` (final) | `experiments/hinglish/trained.toml` | `wts-hinglish` v0 (provisional); model trained on `wts-calls-hinglish` (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.setfit-minilm.all.macro_f1` | setfit-minilm (hinglish-setfit minilm-i20-s1): macro F1 on all test items (exploratory) | 0.671 | [0.470, 0.828] | 32 |  | `01a20a34-e54e-7542-8e97-896642402864` (final) | `experiments/hinglish/trained.toml` | `wts-hinglish` v0 (provisional); model trained on `wts-calls-hinglish` (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.setfit-minilm.hinglish_roman.accuracy` | setfit-minilm (hinglish-setfit minilm-i20-s1): accuracy on the `hinglish_roman` test items (exploratory) | 0.720 (18/25) | [0.520, 0.880] | 25 |  | `01a20a34-e54e-7542-8e97-896642402864` (final) | `experiments/hinglish/trained.toml` | `wts-hinglish` v0 (provisional); model trained on `wts-calls-hinglish` (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.setfit-minilm.hinglish_roman.macro_f1` | setfit-minilm (hinglish-setfit minilm-i20-s1): macro F1 on the `hinglish_roman` test items (exploratory) | 0.749 | [0.546, 0.890] | 25 |  | `01a20a34-e54e-7542-8e97-896642402864` (final) | `experiments/hinglish/trained.toml` | `wts-hinglish` v0 (provisional); model trained on `wts-calls-hinglish` (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.setfit-multilingual.all.accuracy` | setfit-multilingual (hinglish-setfit multilingual-i20-s2): accuracy on all test items (exploratory) | 0.906 (29/32) | [0.812, 1.000] | 32 |  | `01a20a34-e798-70d4-936a-1d42b7cf8c46` (final) | `experiments/hinglish/trained.toml` | `wts-hinglish` v0 (provisional); model trained on `wts-calls-hinglish` (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.setfit-multilingual.all.macro_f1` | setfit-multilingual (hinglish-setfit multilingual-i20-s2): macro F1 on all test items (exploratory) | 0.910 | [0.786, 1.000] | 32 |  | `01a20a34-e798-70d4-936a-1d42b7cf8c46` (final) | `experiments/hinglish/trained.toml` | `wts-hinglish` v0 (provisional); model trained on `wts-calls-hinglish` (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.setfit-multilingual.hinglish_roman.accuracy` | setfit-multilingual (hinglish-setfit multilingual-i20-s2): accuracy on the `hinglish_roman` test items (exploratory) | 0.880 (22/25) | [0.759, 1.000] | 25 |  | `01a20a34-e798-70d4-936a-1d42b7cf8c46` (final) | `experiments/hinglish/trained.toml` | `wts-hinglish` v0 (provisional); model trained on `wts-calls-hinglish` (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.setfit-multilingual.hinglish_roman.macro_f1` | setfit-multilingual (hinglish-setfit multilingual-i20-s2): macro F1 on the `hinglish_roman` test items (exploratory) | 0.882 | [0.711, 1.000] | 25 |  | `01a20a34-e798-70d4-936a-1d42b7cf8c46` (final) | `experiments/hinglish/trained.toml` | `wts-hinglish` v0 (provisional); model trained on `wts-calls-hinglish` (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.zeroshot-direct.all.accuracy` | zeroshot-direct: accuracy on all test items (exploratory) | 0.656 (21/32) | [0.499, 0.812] | 32 |  | `01a20a34-b41b-766c-8b3a-2b77cc967b9e` (final) | `experiments/hinglish/builtins-v2.toml` | `wts-hinglish` v0 (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.zeroshot-direct.all.macro_f1` | zeroshot-direct: macro F1 on all test items (exploratory) | 0.663 | [0.478, 0.813] | 32 |  | `01a20a34-b41b-766c-8b3a-2b77cc967b9e` (final) | `experiments/hinglish/builtins-v2.toml` | `wts-hinglish` v0 (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.zeroshot-direct.hinglish_roman.accuracy` | zeroshot-direct: accuracy on the `hinglish_roman` test items (exploratory) | 0.720 (18/25) | [0.560, 0.880] | 25 |  | `01a20a34-b41b-766c-8b3a-2b77cc967b9e` (final) | `experiments/hinglish/builtins-v2.toml` | `wts-hinglish` v0 (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.zeroshot-direct.hinglish_roman.macro_f1` | zeroshot-direct: macro F1 on the `hinglish_roman` test items (exploratory) | 0.716 | [0.519, 0.876] | 25 |  | `01a20a34-b41b-766c-8b3a-2b77cc967b9e` (final) | `experiments/hinglish/builtins-v2.toml` | `wts-hinglish` v0 (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.baseline-v2.all.accuracy` | baseline-v2 (guards v2): accuracy on all test items (exploratory) | 0.469 (15/32) | [0.281, 0.656] | 32 |  | `01a20a34-acc7-7178-81d4-a1ef9d9187d4` (final) | `experiments/hinglish/builtins-v2.toml` | `wts-hinglish` v0 (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.baseline-v2.all.macro_f1` | baseline-v2 (guards v2): macro F1 on all test items (exploratory) | 0.268 | [0.159, 0.400] | 32 |  | `01a20a34-acc7-7178-81d4-a1ef9d9187d4` (final) | `experiments/hinglish/builtins-v2.toml` | `wts-hinglish` v0 (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.baseline-v2.hinglish_roman.accuracy` | baseline-v2 (guards v2): accuracy on the `hinglish_roman` test items (exploratory) | 0.440 (11/25) | [0.240, 0.640] | 25 |  | `01a20a34-acc7-7178-81d4-a1ef9d9187d4` (final) | `experiments/hinglish/builtins-v2.toml` | `wts-hinglish` v0 (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.baseline-v2.hinglish_roman.macro_f1` | baseline-v2 (guards v2): macro F1 on the `hinglish_roman` test items (exploratory) | 0.263 | [0.146, 0.404] | 25 |  | `01a20a34-acc7-7178-81d4-a1ef9d9187d4` (final) | `experiments/hinglish/builtins-v2.toml` | `wts-hinglish` v0 (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.baseline-v1.all.accuracy` | baseline-v1 (guards v1): accuracy on all test items (exploratory) | 0.469 (15/32) | [0.281, 0.656] | 32 |  | `01a20a34-c7dd-7474-9472-9d552b28e722` (final) | `experiments/hinglish/baseline-v1.toml` | `wts-hinglish` v0 (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.baseline-v1.all.macro_f1` | baseline-v1 (guards v1): macro F1 on all test items (exploratory) | 0.268 | [0.159, 0.400] | 32 |  | `01a20a34-c7dd-7474-9472-9d552b28e722` (final) | `experiments/hinglish/baseline-v1.toml` | `wts-hinglish` v0 (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.baseline-v1.hinglish_roman.accuracy` | baseline-v1 (guards v1): accuracy on the `hinglish_roman` test items (exploratory) | 0.440 (11/25) | [0.240, 0.640] | 25 |  | `01a20a34-c7dd-7474-9472-9d552b28e722` (final) | `experiments/hinglish/baseline-v1.toml` | `wts-hinglish` v0 (provisional) | `fabb68d3e` |
| `hinglish.wts-hinglish.baseline-v1.hinglish_roman.macro_f1` | baseline-v1 (guards v1): macro F1 on the `hinglish_roman` test items (exploratory) | 0.263 | [0.146, 0.404] | 25 |  | `01a20a34-c7dd-7474-9472-9d552b28e722` (final) | `experiments/hinglish/baseline-v1.toml` | `wts-hinglish` v0 (provisional) | `fabb68d3e` |
<!-- thesis-numbers:end -->
