# 01 - Current State Audit

Snapshot: commit `1c32c03` on `main`, 2026-10-18. 54 files; ~3,400 lines of
Python under `app/`, one 958-line HTML file for the UI, 73 tests (per the
progress report; not re-run for this audit), a 62-item frozen benchmark.

## What exists and works

- `POST /v1/score`: upload a `.txt` call transcript plus seven header fields,
  resolve or create the customer (MID), score with a selectable model, map to
  a WTS decision, persist an append-only event, return structured evidence.
- `POST /v1/extract`: best-effort extraction of the seven fields from a
  `Key: value` header block or in-text cues.
- Two scorers behind one interface: TF-IDF + logistic regression (22 training
  sentences) and a Hugging Face NLI zero-shot model with three prompt styles.
- Deterministic guards shared by all scorers: explicit opt-out phrases,
  bare yes/no abstention, customer-only scoring when turns are labelled.
- Decision policy: review band 0.4-0.6, `DECIDED` vs `REQUIRES_REVIEW`,
  `Interested` / `Not interested` / null, `to_stop`.
- Read-only dashboard endpoints: per-product KPIs, resolution counts, score
  histogram, 14-day activity, latest result per customer.
- Benchmark: `datasets/synthetic/` with a stratified train/val/test manifest,
  leakage tests, and `scripts/eval_benchmark.py` reporting accuracy, macro F1,
  confusion matrix, false-stop / false-continue counts, review rate.
- First honest numbers on the frozen test split (23 items): baseline
  accuracy 0.65, zero-shot 0.48. Zero-shot is over-decisive on deferrals.

## Keep (re-implement, test-first)

These are product knowledge, not code. They transfer unchanged to v2.

| Rule / asset | Where it lives today |
|---|---|
| Three labels `INTERESTED` / `UNCERTAIN` / `DISENGAGED`; score is a score, not a probability | `app/inference/interface.py` |
| Review band maps to `REQUIRES_REVIEW` with null resolution; never force a decision | `app/decisions/policy.py` |
| `Not contacted` is a contact-history state, never a model output; errors never produce a decision | `README.md`, policy docstrings |
| Explicit opt-out is a deterministic rule that overrides any model | `app/inference/signals.py` |
| Bare yes/no (fewer than three substantive words) abstains with `insufficient_signal` | `app/inference/signals.py` |
| Score only the customer's turns when labels exist; report `scored_scope` | `app/ingestion/speakers.py` |
| Strip the header block before scoring; header-only file is rejected | `app/ingestion/extract.py` |
| Identity: MID is system-assigned; exact phone/email match; conflict is a 409 with nothing recorded; at most five identifiers per type, first-seen order | `app/identity/resolve.py` |
| Append-only scoring history; dashboard reads latest-per-customer | `app/db/models.py`, views |
| Structured evidence: verdict, cue hits with speaker and quote, weak-cue footnotes, opening/closing excerpt, prompt shown for NLI | `app/inference/signals.py` |
| Prompt styles (`direct`, `literal`, `role`) as named, versioned configurations recorded on every result | `app/inference/zeroshot.py` |
| Benchmark annotation contract, scenario taxonomy, frozen test split, no tuning on test | `datasets/README.md`, `manifest.json` |
| Eval metrics: false-stop is the costly error; report per-scenario and the polite-deflection subset | `scripts/eval_benchmark.py` |
| The 22-sentence baseline corpus and the 12 polite-deflection probes (as regression fixtures) | `app/inference/baseline.py` |
| Field extraction aliases, date formats, phone/email normalization rules | `app/ingestion/extract.py`, `app/identity/resolve.py` |

## Debt (why we are not refactoring in place)

Numbered for reference from the other documents.

1. **Runtime DDL and table-per-product.** `fact_class_for()` in
   `app/db/models.py` creates ORM classes with `type()` and runs `CREATE TABLE`
   / `CREATE VIEW` inside request handlers, including read paths. Adding a
   product changes the schema. This is the single biggest structural problem.
2. **No migrations.** `Base.metadata.create_all` plus seeding at startup; the
   spec explicitly asks for Alembic. Schema history is unrecoverable.
3. **String-built SQL.** `product_metrics` and `product_results` in
   `app/api/routes.py` interpolate table and view names and a date literal
   into f-strings. Identifiers are slug-sanitised, so it is not injectable
   today, but it is one refactor away from being so.
4. **SQLite fallback masks Postgres.** Tests only ever run on in-memory
   SQLite, so Postgres-specific behaviour (window views, timezone handling,
   FK ordering, concurrency) is untested. Production has a silent fallback
   to a local file database if `DATABASE_URL` is unset.
5. **Booleans inferred from free text.** Opt-out counts use
   `evidence LIKE 'Explicit opt-out%'`. Structured evidence exists in the API
   response but is not persisted, so historical rows cannot be re-rendered.
6. **Global mutable state.** Module-level engine and settings, scorer
   singletons, a pipeline cache and the `FACT_TABLES` dict are all mutated at
   runtime. `list_models()` instantiates scorers four times per model per call.
7. **Model weights in the API process.** Torch on CPU inside the request
   path; the spec warns against this, and it blocks horizontal scaling.
8. **Identity allocation is race-prone.** MID is derived from an autoincrement
   id after a flush, with a second flush to store it; identifiers are globally
   unique with no tenant dimension.
9. **UI is a single HTML string served by FastAPI.** No components, no build,
   no tests, no type checking; charts and forms are hand-written.
10. **Packaging hacks.** `pip install --target=./.deps`, `PYTHONPATH` in the
    Makefile, exact pins without a lockfile, no formatter, linter, type
    checker, Docker or CI.
11. **No auth, tenancy or rate limiting.** `/v1/score` is an unauthenticated
    write endpoint that creates customers.
12. **Legacy semantics baked in.** `product_a` means "historical channel",
    `product_b` is the default target; a one-off SQLite-to-Postgres migration
    script remains in `scripts/`.
13. **Error contract is prose.** Routes raise `HTTPException` with sentence
    strings; there is no stable error schema or codes; broad `except Exception`
    hides causes.
14. **Decisions are not versioned.** Threshold and review band are read from
    settings at call time and not recorded with the decision; the spec asks for
    policy name/version on every decision.
15. **Time handling.** `call_date` is validated against server-local
    `date.today()`; there is no timezone-aware event time on communications.
16. **Seven mandatory fields, including postal address, gate scoring.** This is
    a business rule, not debt, but it is hard-coded and should become a
    per-organization validation policy (see `07-open-questions.md`).

## Verdict

The domain thinking is good and the benchmark is a real asset. The code is a
prototype that grew by accretion. Rebuilding on a proper foundation is cheaper
than untangling items 1-11 in place, and the rebuild can keep behavioural
parity because the rules above are small and well documented.
