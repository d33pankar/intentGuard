# 02 - Product and Feature Set

## What IntentGuard is

An outreach-decision tool. Campaign teams keep contacting customers until they
buy or say no; most customers do neither, they deflect politely. IntentGuard
reads each communication, estimates interest, and recommends one of three
product-level states per customer and campaign:

| State | Meaning | Produced by |
|---|---|---|
| `Interested` | Evidence supports continuing outreach | Decision policy on model output |
| `Not interested` | Evidence supports stopping | Decision policy, or the deterministic opt-out rule |
| `Not contacted` | No qualifying contact exists yet | Contact history, never a model |

plus an explicit **needs review** state when the evidence is thin or
contradictory. IntentGuard recommends; it never performs a contact or
suppression action itself.

It is also the research vehicle for an M.Tech thesis (IIT Patna) with four
hypotheses: fine-tuned intent models beat baselines on polite deflection (H1),
cost-sensitive thresholds reduce decision loss (H2), channel fusion beats
averaging when channels are missing (H3), and asynchronous batch processing
improves resilience with measurable latency/throughput/cost trade-offs locally
vs in the cloud (H4). The product plan and the research plan share one
codebase; the roadmap marks which phase feeds which hypothesis.

## Who uses it

| Persona | Needs | Main screens |
|---|---|---|
| Campaign analyst | Upload or drop transcripts, see decisions per customer, filter and export | Ingest, Dashboard, Customer |
| Reviewer | Work the queue of `REQUIRES_REVIEW` and identity conflicts, record a verdict with a reason | Review queue, Communication detail |
| Researcher / ML engineer | Grow the benchmark, run evals, compare models, promote a model version | Datasets, Experiments, Models |
| Org admin | Users and roles, API keys, decision policy (thresholds, cost matrix), retention | Settings |
| Integrator | Push communications and contact attempts from other systems, poll job status, pull decisions | API + SDK, Batches |

## Domain vocabulary (used consistently in schema, API and UI)

- **Organization**: the tenant. Every record belongs to one.
- **Product**: catalogue item being sold (e.g. a credit card).
- **Campaign**: an outreach effort for a product with its own decision policy
  and aggregation windows. Phase 1 auto-creates one default campaign per
  product so the UI can stay product-centric.
- **Customer**: a person, keyed by a system-assigned **MID** (`MID-000001`),
  with up to five phones and five emails as **identifiers**.
- **Contact attempt**: one dial/email/visit with an outcome (connected,
  no answer, declined, ...). Drives `Not contacted` and first/last-contact.
- **Communication**: one piece of content on a **channel** (`call`, `email`,
  `feedback`) tied to a customer and campaign, with an event time and an
  idempotency key.
- **Assessment**: one model's output for one communication (label, score,
  evidence, model version). Append-only.
- **Decision**: the versioned WTS outcome for (customer, campaign, window),
  listing exactly which assessments contributed and under which policy
  version. Append-only.
- **Review**: a human verdict on a decision or an identity conflict; becomes a
  labelled example.
- **Model version**: a registered scorer (kind, artifact, config, metrics,
  status).
- **Batch / job**: a unit of asynchronous work with status, attempts and a
  summary.

## Feature inventory

Legend for "Today": ✅ works · 🟡 partial · ❌ missing. "Phase" refers to
`05-roadmap.md`.

### Ingestion

| Feature | Today | Phase | Notes |
|---|---|---|---|
| Upload one `.txt` transcript from the UI | ✅ | 1 | Keep the drag-drop + field completion flow |
| Header block (`Key: value`) and in-text field extraction | ✅ | 1 | Same aliases and formats; extraction is a convenience, server re-validates |
| Mandatory-field gate before scoring | ✅ | 1 | Becomes a per-org validation policy; `standard` by default, `strict` per organization (open question 3, amended by question 20 of `09-phase-2-plan.md`) |
| JSON single-communication API | ❌ | 1 | `POST /v1/communications` with text or file |
| Idempotent submissions (`interaction_ref` + channel + customer + campaign) | ❌ | 1 | Duplicate returns the existing record |
| Contact attempts (API, CSV/JSONL) | ❌ | 2 | Unique event ids; replay-safe |
| Batch files (JSONL, CSV, zip of txt) via API | ❌ | 3 | Partial acceptance with per-record errors |
| Scheduled pickup from storage (local folder, S3) | ❌ | 3 | Hourly by default; processed-file manifest |
| Email (`.eml`, mailbox) and feedback-form channels | ❌ | 4 | Needed for fusion (H3) |
| Raw artifact storage with retention policy | ❌ | 1 (store) / 2 (retention jobs) | Object store adapter: local folder or S3 (LocalStack locally, ADR-0013) |
| PII masking option on stored text | ❌ | 2 | Extract identifiers first, then mask |
| Streaming segments (live scoring) | ❌ | 6 | WebSocket/SSE, score timeline |
| Audio + ASR + telephony | ❌ | 6 | Consent and authorization required |

### Identity and customers

| Feature | Today | Phase | Notes |
|---|---|---|---|
| System-assigned MID, exact phone/email matching, conflict flagging | ✅ | 1 | Per-org sequence; conflicts go to the review queue instead of only a 409 |
| ≤5 identifiers per type, first-seen order | ✅ | 1 | |
| Customer page with history across campaigns | ❌ | 1 | |
| Merge/split customers after a reviewed conflict | ❌ | 2 | Audited |
| First/last successful contact, attempt counts per campaign | ❌ | 2 | Rebuildable from contact history |
| `Not contacted` derived from contact history | ❌ | 2 | SQL view, never stored as a model output |

### Scoring

| Feature | Today | Phase | Notes |
|---|---|---|---|
| Pluggable scorer registry, lazy loading | ✅ | 1 | Moves to the worker; API lists models from the registry table |
| TF-IDF + LR baseline, frozen corpus | ✅ | 1 | Kept as the reference baseline |
| HF NLI zero-shot with prompt styles | ✅ | 1 | ONNX Runtime on CPU; styles are versioned configs |
| Opt-out rule, bare-reply abstention, customer-only scope | ✅ | 1 | Shared guard pipeline before any model |
| Structured evidence persisted (not just text) | 🟡 | 1 | JSONB; UI re-renders history |
| Score calibration (Platt/isotonic on val) | ❌ | 4 | Makes `interest_score` a probability where documented |
| Fine-tuned classifier (SetFit few-shot, then full fine-tune) | ❌ | 4 | H1; multilingual base for Hinglish |
| Optional LLM scorer with rationale, provider-agnostic (Anthropic, OpenAI, Google, OpenAI-compatible local endpoints) with bring-your-own-key per organization | ❌ | 4 | Off by default; org-level consent; encrypted org credentials; batch backfills where the provider offers them |
| Shadow scoring / model comparison on the same communications | ❌ | 4 | Supports thesis experiments and safe rollouts |
| Model registry with versioned artifacts and metrics | ❌ | 4 | Promote candidate to active per org/campaign |
| Model drift and review-rate monitoring | ❌ | 5 | |

### Decisions

| Feature | Today | Phase | Notes |
|---|---|---|---|
| Threshold + review band policy | ✅ | 1 | Policy is a versioned record per campaign; decisions reference it |
| Decision history, versions, contributing assessments | ❌ | 1 | Append-only from day one |
| Cost matrix and cost-sensitive threshold selection on val | ❌ | 4 | H2 |
| Multi-channel fusion (average, weighted, learned) with missing-channel handling and cutoff/readiness | ❌ | 4 | H3 |
| Late-arriving data creates a new decision version | ❌ | 4 | |

### Review and feedback

| Feature | Today | Phase | Notes |
|---|---|---|---|
| Review queue for `REQUIRES_REVIEW` and identity conflicts | ❌ | 2 | Assign, decide, note; SLA view |
| Reviewer verdicts become labelled examples | ❌ | 2 (store) / 4 (use) | The data flywheel for H1 |
| Override a decision with reason (audited) | ❌ | 2 | |
| Annotation tool for benchmark growth with agreement stats | ❌ | 4 | Two-annotator flow, Cohen's kappa |

### Dashboard and reporting

| Feature | Today | Phase | Notes |
|---|---|---|---|
| KPIs, resolution breakdown, score histogram, 14-day activity, results table | ✅ | 1 | Server-side pagination, filters, sorting |
| Per-campaign and per-product views | 🟡 | 1 | |
| Export decisions (CSV/JSONL) | ❌ | 2 | |
| Batch/job monitoring screen | ❌ | 3 | |
| Model comparison and eval reports in the UI | ❌ | 4 | |

### Platform

| Feature | Today | Phase | Notes |
|---|---|---|---|
| Accounts, organizations, roles (owner, admin, analyst, reviewer, researcher) | ❌ | 1 | |
| Internal admin for ops, support and research (Django admin) | ❌ | 1 | Staff-only; every model registered; job tables included |
| Session auth for the web app (django-allauth headless), API keys for integrations | ❌ | 1 | |
| Rate limiting, request size limits | 🟡 | 1 | |
| Stable error schema, pagination, idempotency keys | ❌ | 1 | |
| OpenAPI + generated TypeScript client | ❌ | 0 | |
| Python SDK generated from OpenAPI | ❌ | 5 | |
| Webhooks on decision change | ❌ | 5 | Notification only; never a contact action |
| Audit log of state changes | ❌ | 2 | |
| SSO (OIDC) | ❌ | 5 | allauth providers |

### Operations

| Feature | Today | Phase | Notes |
|---|---|---|---|
| Migrations | ❌ | 0 | Django migrations from the first table; drift check in CI |
| Docker Compose dev environment | ❌ | 0 | |
| CI (lint, types, tests on Postgres, e2e, contract drift, image build) | ❌ | 0 | |
| Structured logs, traces, metrics | 🟡 | 0 | No transcript text in logs |
| Health/readiness per component | ✅ | 0 | |
| Job tracking, retries, dead-letter, resilience tests | ❌ | 3 | H4 |
| AWS deployment with cost report | ❌ | 5 | Needs explicit cost approval |
| Backups, retention and deletion jobs | ❌ | 2/5 | |

### Research tooling

| Feature | Today | Phase | Notes |
|---|---|---|---|
| Frozen benchmark + manifest + leakage tests | ✅ | 1 | Copied byte-for-byte |
| `eval` CLI with the current metrics | ✅ | 1 | Writes an experiment run record |
| Experiment registry (config, data version, metrics, artifacts) | ❌ | 4 | Plain tables + object store; MLflow optional |
| Local vs cloud benchmark harness (latency, throughput, recovery, cost) | ❌ | 5 | H4 |

## Ideas worth adding (beyond the spec)

1. **Review-to-label flywheel.** Every reviewer verdict is stored as a labelled
   example with provenance (synthetic vs real, consent). This is how the
   benchmark grows past 62 items and how H1 gets a training set.
2. **Shadow scoring.** Score each communication with the active model and any
   number of candidate models; show disagreement on the dashboard. Safe model
   rollout and free experiment data.
3. **Calibration layer.** Without calibration the cost-sensitive threshold
   (H2) is operating on arbitrary scores. A small isotonic step per model
   version, fitted on val, fixes that and is cheap.
4. **LLM scorer as a plugin, bring your own key.** One scorer interface, one
   adapter per provider (Anthropic, OpenAI, Google, and any OpenAI-compatible
   endpoint for local models), returning label, score and a grounded
   rationale through structured outputs. Each organization stores its own
   credentials, encrypted, and chooses the provider and model; the default
   Anthropic pairing is `claude-opus-5-5` with `claude-haiku-5-5` for cheap
   backfills. Gated by an org setting because transcripts leave the system.
5. **Annotation tool** inside the app (two annotators, agreement stats). The
   spec asks for reported annotation disagreement; the tool makes it routine.
6. **Policy versioning in the UI.** Admins edit thresholds, review band and
   cost matrix per campaign; every change is a new policy version; decisions
   say which version produced them.
7. **Hinglish / code-mixed support** as an explicit research track: the
   benchmark already has `varied_style` items; choose multilingual base models
   (mDeBERTa, multilingual-e5) and report per-language-style accuracy.
8. **Retention by design.** Org-level retention days, nightly purge of raw
   text and artifacts, hash kept for idempotency, masking option.

## Non-goals through Phase 5

- No automatic suppression or contact actions. Recommendations only.
- No training of a language model from scratch; fine-tuning only.
- No telephony, audio or live transcription before Phase 6.
- No microservices. One API image, one worker image, one web image.
- No claims from synthetic data about real-world conversion.
