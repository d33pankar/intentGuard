# ADR-0023: Exports

Status: accepted · Date: 2026-11-01

## Context
Analysts and integrators need the decisions, the customer-campaign status rows
(ADR-0021) and the contact attempts (ADR-0020) outside the product: in a
spreadsheet, a warehouse, or back into another IntentGuard organization. The
roadmap asks that "exports round-trip through the importer" (EC4c) and the
Phase 2 plan settled what that means (question 11): the contact-attempt export
re-imports through the 2.4 importer with zero changes, and the other two parse
back losslessly; there is no importer for decisions or status, because
decisions come only from the engine and from reviewers. Exports take data out
of the system, names included, so who may export, how much, and what is
recorded about it had to be decided.

## Decision
- **Three downloads, one shape.** `GET /exports/decisions`,
  `GET /exports/customer-status` and `GET /exports/contact-attempts`
  (`exports_decisions`, `exports_customer_status`,
  `exports_contact_attempts`) return a file (`Content-Disposition:
  attachment; filename="intentguard-<kind>-<org slug>-<UTC stamp>.<format>"`)
  in `?format=csv` (default, `text/csv; charset=utf-8`) or `?format=jsonl`
  (`application/jsonl`). The OpenAPI document declares both contents as binary
  strings (`openapi_extra`), so the generated client types the result as a
  blob and the web calls the SDK with `parseAs: "blob"`; there is no
  hand-written fetch (ADR-0005). The file goes out with `Cache-Control:
  private, no-store`. The endpoints live in a new app,
  `intentguard.exports`, a sibling of `reviews` directly below `api | worker`
  in the import-linter layers, with selectors (what an export contains), one
  service (`download`) and the thin API.
- **Built in memory under a cap.** An export is a list of plain rows built
  from the slices' own selectors (`decisions.selectors.
  versions_with_communication`, `dashboard.selectors.results` for
  `current_only`, `dashboard.selectors.customer_status_of`,
  `contacts.selectors.attempts_of`), in a deterministic order (decisions and
  attempts oldest first, status rows newest activity first, ties by id), with
  the relations each row needs loaded in bounded queries. A queryset with
  more than 50,000 rows is a 422 `export_too_large` that asks for narrower
  filters, refused before any row is loaded (the probe reads one primary key
  past the cap); the rows of one within it are read in chunks of 2,000, so at
  most a chunk of ORM instances is alive beside the plain rows. Larger
  exports are Phase 3 jobs that write to object storage. The response is a
  plain `HttpResponse`, not a streaming one: under ASGI Django drains a sync
  iterator into a list anyway, and an async view is reserved for long-poll,
  SSE and fan-out (06).
- **One codec, shared with the importer.** `core/tabular.py` writes both
  formats: CSV with the format's header, a null as an empty cell, booleans as
  `true`/`false`, numbers untouched, and every text cell that starts with a
  formula character (`=`, `+`, `-`, `@`, a tab, a carriage return) or with the
  guard itself prefixed with `'`, which the reader strips (the 2.4 guard); and
  JSON Lines, one object per row with the format's columns in order, which is
  the lossless form (null stays null, numbers stay numbers, text is never
  guarded, since nothing evaluates it). Timestamps are RFC 3339 in UTC with a
  `Z` suffix.
- **The round trip.** The contact-attempt export is exactly import format v1:
  `event_id`, `occurred_at`, `channel`, `outcome`, `mid`, `phone`, `email`,
  `full_name`, `product_code`, `campaign_id`, `duration_seconds`, `agent_ref`,
  with `mid` set to the effective customer (the survivor, after a merge) and
  `phone`, `email` and `full_name` empty. Re-importing it through
  `record_attempts` classifies every row as a duplicate (the replay lookup
  covers the merge group), writes nothing, and leaves the attempt, customer,
  identifier, conflict and audit tables byte-identical apart from the
  download's own event (`tests/integration/test_export_roundtrip.py`). The
  decision export (`decision_id`, `mid` effective, `decided_mid`,
  `product_code`, `campaign_id`, `campaign_name`, `window_id`, `version`,
  `status`, `resolution`, `to_stop`, `aggregate_score`, `policy_version`,
  `source`, `author`, `reason`, `communication_id`, `decided_at`) and the
  status export (`mid`, `full_name`, `product_code`, `campaign_id`,
  `campaign_name`, `status`, `resolution`, the attempt counts and times,
  `communications_total`, `decision_version`, `decided_at`) parse back to the
  selector's rows through the same codec, field by field, in both formats.
- **Filters.** Decisions: `campaign_id`, `from`, `to` on `decided_at`, and
  `current_only` (the newest version per customer, campaign and window across
  the merge group, as `decisions_current` holds it); without it every version,
  each naming the communication whose assessment produced it (a human version
  copies the inputs of the one it judged, so it names the same one). Status:
  `campaign_id`, `product_id`, `status`, as the list takes them. Attempts:
  `campaign_id`, `from`, `to` on `occurred_at`. `from` is inclusive and `to`
  exclusive; a time without an offset is read as UTC, and one whose UTC
  equivalent falls outside the years 1 to 9999 is a 422.
- **Who may export.** The new permission `data.export` is held by owners,
  admins and analysts. API keys may be issued with it, but it is not a default
  scope: an integrator exports only when someone chose to let it. Reviewers
  and researchers do not export.
- **Exports are audited reads.** Each download writes one `export.downloaded`
  event (subject type `export`, label the kind; context: kind, format, the
  filters given with ids as text and times as RFC 3339, and the row count,
  never a row's content) in its own transaction before the file is returned,
  so a download that fails to send still shows in the trail. A refused export
  (403, 422, 429) writes nothing. The `export` throttle rate (10 per hour per
  caller by default) bounds how much leaves per member or key.
- **No customer identifiers, text or notes.** No export carries a customer's
  phone or email, transcript text or a review note (`author` on a decision
  version is the reviewer's email, which `DecisionOut` already shows to every
  reader). The status export carries the customer's name, which the
  permission, the throttle and the audit rows bound; slice 2.8 drops it while
  masking is on.

## Consequences
- EC4c holds by a table-fingerprint test in both formats, and EC1 is
  re-checked by the same test (the re-import is a replay).
- A name is personal data and now leaves the system in a file. Owners can see
  every download in the audit trail, with its filters and row count; nothing in
  the trail says which customers were in it, by design (payloads never hold
  personal data), so the trail answers "who exported what kind, when, how much"
  and not "who saw this customer".
- The cap bounds a request's memory and time, not tightly. The review
  measured about 190 MB of process memory and some twenty seconds to hydrate
  50,000 decision versions as ORM instances all at once, which is why the rows
  are read in chunks and the cap is probed first (a refused export costs one
  primary-key query). The plain rows and the rendered file still live in
  memory, tens of megabytes at the cap, and the throttle bounds how many
  build at once. A tenant with more rows than that per campaign filters by
  time window or waits for the Phase 3 jobs.
- The status export shows the view's rows, keyed on the survivor: a merged
  customer's attempts and decisions count under the survivor and its own MID
  never appears. The decision export keeps both: `mid` is where the pair lives
  now, `decided_mid` who the version was recorded for.
- `write_jsonl` is the first JSONL writer in the codec; the importer's JSONL
  reader converts its values to the text a CSV cell would hold, so a JSONL
  export re-imports exactly as the CSV does. A JSONL line is a `\n` line: the
  writer escapes U+2028, U+2029 and U+0085 (which `str.splitlines` would cut
  on, and which a contact record may hold) and the reader splits on `\n` only.
