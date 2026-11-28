# ADR-0024: Retention and masking

Status: accepted · Date: 2026-11-01

## Context
The roadmap's Phase 2 exit criterion EC5 says that after an organization's
retention window no transcript text survives: not the stored text, not the
raw upload, and not the quotes the evidence keeps, while the hashes, the
assessments, the decisions, the reviews, the labelled examples and the
contact history remain. Until this slice the nightly purge nulled the text
and deleted the object row by row, with no audit row, no batching and no
retry, and the evidence quotes lived inside `communications_assessment.
evidence`, an append-only row a trigger protects from any UPDATE. Some
organizations also want phones and emails out of stored text altogether.
The product owner settled the open questions (09, questions 12 to 16): the
window counts from receipt, the 90-day default applies to new organizations
only, quotes count as text, consented labelled examples keep label and hash
only, local pre-2.8 rows are not redacted, masking covers phones and emails
in new ingests only with the masked bytes replacing the upload, customer
master data waits for Phase 5 and resolved conflict submissions are scrubbed
here.

## Decision
- **Evidence text lives off the append-only row.** From schema 2 an
  assessment stores only the structure of its evidence (verdict, guard,
  prompt, and each cue's word, speaker and strength) in the column that keeps
  its name, `evidence` (model field `evidence_structure`, renamed in the model
  state only). The quotes and the excerpt go to `communications_communication.
  evidence_text`, JSONB keyed by assessment id, the one mutable home of quoted
  text. `domain/signals.py` splits and joins the two parts (`split_evidence`,
  `join_evidence`); `Assessment.evidence` is a property that joins them, so
  `AssessmentOut.evidence` keeps its shape, and once the text is gone the
  join is `redacted`: every quote and the excerpt an empty string, the cue
  words still there. Rows written before 2.8 (schema 1) carry their quotes
  inside the structure and read as they were; the documented alternative, a
  guarded redaction trigger that lets an UPDATE change nothing but the
  evidence, stays unbuilt because no production data exists (`just reset`).
- **The purge is a transactional outbox.** `communications.retention.
  purge_expired` (entry point `communications.services.purge_expired`) runs
  per organization with a window, in batches of 500 rows selected `FOR UPDATE
  SKIP LOCKED`. One transaction per batch empties `text` and `evidence_text`,
  moves `raw_object_key` into `raw_object_pending_delete`, clears
  `raw_filename` (a filename can carry a name), sets `text_purged_at`, and
  writes one `retention.purged` audit event (system actor `retention`, kind,
  count, cutoff, window). After the commit the parked objects are deleted and
  each key cleared on success; a key whose delete failed stays parked, is
  logged by communication id only, and is retried at the start of the next
  run, for every organization that has a parked key, window or not. The purge's
  two scans have partial indexes (`ix_comm_unpurged_by_age`,
  `ix_comm_parked_objects`), so a long history costs nothing per batch. The
  same run redacts resolved identity conflicts older than the window
  (`submitted` becomes `{"redacted": true}`, `submitted_redacted_at` is set;
  `customers.services.redact_resolved_conflicts`), open conflicts kept for
  review and the fingerprint keeping the dedupe. Every step is idempotent and
  cumulative: a second run writes nothing, a missed night is caught up. The
  worker runs it at 03:30 UTC under a lock (one run at a time) and a queueing
  lock (one queued job); `manage.py purge_expired [--dry-run] [--org SLUG]`
  runs it by hand, and `docs/runbooks/retention.md` says what goes, what
  stays and how.
- **The retention clock.** The window counts from `created_at`, the receipt
  time. New organizations get `retention_days = 90` (a model default, no
  database default: existing organizations are unchanged); 0 clears the
  window.
- **Masking happens after identity and before storage and scoring.**
  `Organization.mask_pii` (default off, changed through `org.update` and
  audited as `org.updated`; the UI confirms, since masked text cannot be
  restored) makes `ingest` resolve the customer from the submitted fields
  first, take `text_sha256` and the derived key from the original text (so a
  resubmission still dedupes), then store the masked text, the masked upload
  name (recordings are often named by number), the masked bytes as the raw
  object, and `masked = true`. The scorer reads the stored text, so evidence
  snippets are masked too. `domain/masking.py` is pure: phone numbers
  `phonenumbers.PhoneNumberMatcher` reads as valid in the organization's
  region, plus the submitted phone as written, as digits and as its national
  digits (a foreign number written nationally) with any separators, become
  `[phone]`; email addresses of any script, plus the submitted one, become
  `[email]`. Every pattern is bounded, because a transcript may be 200,000
  characters and an unbounded local part backtracked for minutes. The masks
  hold no digit and no `@`, so masking is idempotent. Review notes and conflict verdict notes are masked before the
  rules read them and before the row is written, and the customer-status
  export carries no names while masking is on (the column stays, its cells
  are empty).
- **Masking is forward-only.** Turning it on does not rewrite stored text;
  turning it off stops masking new text and restores nothing.

## Consequences
- EC5 holds by `tests/integration/test_retention.py`, on the local folder and
  on S3 through moto: after a purge a canary from the transcript and from the
  upload's filename appears in no text, varchar or JSON column of any table or
  view (an `information_schema` scan) and in no stored object, while the
  assessments, decisions, inputs, reviews, labelled examples, attempts,
  customers, identifiers, `decisions_current` and `customer_campaign_status`
  are fingerprint-identical.
- `Assessment.evidence` reads `communication.evidence_text`, so every
  selector that serializes an assessment loads the communication beside it
  (the async wait endpoint cannot run a lazy query).
- Reviewer notes, `Communication.metadata`, `interaction_ref` and customer
  master data are not purged (question 16); the runbook says so.
- Masked text changes the model's input, so scores on masked text may differ
  slightly from scores on the original; the benchmark is unaffected because
  `eval` never ingests.
- The seeded demo rows are purged 90 days after seeding, not after their call
  dates; `seed_demo` reruns are replays and change nothing.
- A phone written in a form neither the matcher nor the submitted values
  cover stays in the text: a third party's number of another region without
  its country code, a range (`9876543210-9876543211`), a number split by a
  comma (`98765, 43210`), a number spelled out in words. Masking narrows
  exposure; it does not replace retention.
