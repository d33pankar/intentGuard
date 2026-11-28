# 07 - Open Questions (all answered 2026-10-29)

Every question was answered on 2026-10-29. The table records the decision
that the scaffold implements; the original defaults are kept for context.

| # | Question | Decision | Note |
|---|---|---|---|
| 1 | Greenfield mechanics | New repository at `github.com/karprabha/intentguard` (not an orphan branch) | The prototype repo stays untouched as reference |
| 2 | Organizations (multi-tenancy) from day one? | Yes: `org_id` on every tenant table from the first migration | - |
| 3 | Seven mandatory header fields as a hard gate? | Org-level validation policy; `standard` by default (one valid phone number or email address is enough), `strict` (every header field, as in the prototype) per organization. Amended 2026-10-31 by question 20 of `09-phase-2-plan.md`; the 2026-10-29 answer said strict by default | "Recommended and standard way". `standard` because a customer is identified by one valid identifier, so a call with an incomplete header is still scored instead of refused |
| 4 | Job queue | Procrastinate (Postgres-native) behind a task port | - |
| 5 | Python version | 3.14 | - |
| 6 | Products and campaigns | Both; a default campaign per product; product-centric UI in Phase 1 | - |
| 7 | Store transcript text by default? | Yes, under an org retention setting (default 90 days), masking off, nightly purge | - |
| 8 | LLM scorer | Provider-agnostic and highly scalable: Anthropic, OpenAI, Google and any OpenAI-compatible local endpoint, with bring-your-own-key per organization; off until an org opts in | Drives the `org_credentials` table and the adapter design in Phase 4 |
| 9 | Hosting | Run everything locally first; infrastructure provider decided later | Compose + two images keep every option open |
| 10 | Observability backend | Standard, vendor-neutral: OpenTelemetry SDK with OTLP export; local Grafana LGTM container; any OTLP backend later | No vendor SDK in the code |
| 11 | First users and roles | Analyst, reviewer and admin from the thesis team; you as researcher | - |
| 12 | Default model for a new organization | Baseline; zero-shot selectable per upload and campaign | - |
| 13 | Thesis deadline constraining the roadmap? | No | Phases run in order; Phase 4 may still run in parallel if a second person joins |
| 14 | English-only UI, Hinglish in scope? | English UI; Hinglish is a Phase 4 research track | - |
| 15 | Design | shadcn/ui with palette 2 from the team's palette sheet ("Bold · High Contrast · Technical": #01184B, #02579D, #027FD0, #010102) mapped to shadcn tokens; light theme only, no dark mode | Components never hardcode colours; brand tokens are also exposed as Tailwind colours |
| 16 | `to_stop` name and semantics | Unchanged | - |
| 17 | Backend framework | Django 6.1 + Django Ninja, as argued in `08-backend-framework-decision.md` | Confirmed |

## Assumptions that still hold

- `IntentGuard_Project_Specification_and_Agent_Guide (1).md` (kept as
  `docs/reference/project-spec-v1.md`) is a source of domain intent and
  research hypotheses, not a contract.
- The frozen benchmark and its test split stay the only accepted source of
  model numbers; the 62 items were copied byte-for-byte (checksums verified
  on 2026-10-29).
- Nothing in this plan triggers a real contact or suppression action.
- The old code is not ported file by file; its rules are re-implemented
  test-first from the "Keep" table in `01-current-state-audit.md`.
