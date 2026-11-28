# ADR-0020: Contact attempts

Status: accepted · Date: 2026-11-01

## Context
The When-To-Stop decision needs the contact history, not only the transcripts:
how often a customer was tried, when they were last reached, and whether a
campaign has reached them at all (`Not contacted`, slice 2.5). Dialers and
CRMs report attempts as events, often several times (a nightly export, a
retried request), so the Phase 2 exit criteria ask that replaying a file
changes nothing (EC1) and that only successful attempts move first and last
contacted (EC2). Identity resolution (ADR-0017) and conflicts already exist
for transcripts, and an import of thousands of rows must use them without
thousands of round trips.

## Decision
- **Vocabularies.** A channel is `call`, `email`, `sms`, `chat` or `visit`. An
  outcome is `connected`, `no_answer`, `busy`, `declined`, `voicemail`,
  `unreachable` or `wrong_number`, and only `connected` (a two-way exchange)
  counts as contact; the rest are tries (question 1 of 09). Both are pure
  rules in `domain/contacts.py` and CHECK constraints on the table.
- **The event id is the identity.** `contacts_contactattempt` is append-only
  with a unique `(org, event_id)`, the source's own id. A known event id
  writes nothing: it is a `duplicate` when the record repeats the stored
  event (its effective customer, campaign, channel, outcome, instant,
  duration and agent) and an `event_conflict` when it states anything
  differently, the customer it names included. A correction is a new event
  under a new id; there is no voiding (question 3). Natural keys replace the
  `Idempotency-Key` header, as they do for transcripts.
- **Every record gets a result; nothing a batch rejects stops the rest.** A
  batch (`POST /contact-attempts`, 1 to 1,000 records; or a `.csv`/`.jsonl`
  import of up to 10,000 rows and 10 MiB in format v1: `event_id,
  occurred_at, channel, outcome, mid, phone, email, full_name, product_code,
  campaign_id, duration_seconds, agent_ref`) is checked record by record
  (fields, then the campaign named by id or by the product's default; a
  record naming both must name a campaign of that product), then known event
  ids are classified against the stored events before anything that may have
  changed since is checked, so a replay is never refused. New events must
  name a campaign that still takes attempts: active or paused, of a product
  not archived (question 4). A timestamp is text in RFC 3339 with a UTC
  offset, from the epoch on and at most five minutes ahead; one without an
  offset is refused, because a dialer's local time is ambiguous (question 4),
  and a number is not an instant. Every text value is bounded by the width of
  the column it lands in and may hold no control character, so a value the
  database would refuse rejects its own row before anything is resolved, and
  a file the parsers choke on (a cell over 10,000 characters, a malformed
  quote, a number too large for JSON) is a 422 naming the row. An event id
  repeated within a batch counts once: later copies are classified against
  the first once it is written, and never resolve an identity of their own.
  The report counts `created`, `duplicates`, `event_conflicts`,
  `identity_conflicts` and `rejected` and lists rows with their problems by
  field; a file's report lists the rows that were neither created nor
  duplicates, at most 1,000. The permission is checked before an upload is
  read.
- **Identity in one batch.** `customers.services.resolve_many` resolves a
  batch's new events as `resolve_customer` would one by one (a property test
  holds them equal): one lookup per identifier kind over effective owners
  (`customers.selectors.owner_index`), MIDs allocated as one block under the
  organization's `FOR NO KEY UPDATE` lock (`allocate_mids`; the lock lasts
  until the customers' creation commits, as it does for one customer), the
  new customers and identifiers created together, the identifier race retried
  a bounded number of times, and each conflict recorded afterwards in its own
  transaction. An
  attempt with unknown identifiers may create a customer, as a transcript
  does (question 5); a MID names the effective customer, and one nobody holds
  rejects the record. Neither `resolve_many` nor `record_attempts` is wrapped
  in a caller's transaction.
- **Conflicts dedupe.** `customers_identityconflict.fingerprint` is one value
  per disagreement (SHA-256 of the organization, the normalized phone and
  email, and the sorted effective candidate ids), with at most one open
  conflict per fingerprint (a partial unique index). A repeat, from a
  replayed import or a retried form, names the open conflict and writes
  nothing, so there are no counters and a replay changes no row; the loser of
  two concurrent first sightings reads the winner's row. `source` records the
  first sighting (`communication`, `contact_attempt`, `customer_form`). A
  409 `identity_conflict` carries the conflict as the RFC 9457 `instance`
  (`/api/v1/identity-conflicts/{id}`, `DomainError.instance`), and
  `GET /identity-conflicts/{id}` shows it. Conflicts recorded before this
  slice get their fingerprints by a data migration, the newest of a repeated
  disagreement only, so the index holds.
- **Writes are one transaction and one audit event.** New events are written
  in event-id order with `bulk_create(ignore_conflicts=True)` (one order, so
  two requests sharing events never wait on each other); an event stored
  meanwhile by another request is left to its first writer, read back and
  classified as a replay. One
  `contact_attempts.recorded` event per batch that created something, whose
  subject is the import id and whose context holds counts and the source,
  never a customer's data. The report, which repeats event ids and MIDs to
  the caller, is returned and never logged.
- **Metrics are rebuilt from history.** `contacts.selectors.metrics_of`
  summarizes a customer's merge group per campaign with
  `domain.contacts.summarize`: attempts total, successful and failed, first
  and last contacted over connected attempts only, last attempt and its
  outcome. There is no rollup table to drift, and a property test holds the
  selector equal to the pure function. Transcripts never create attempts and
  never move first or last contacted.
- **Permissions and scopes.** Writing attempts needs `communications.ingest`,
  the permission a dialer's key already holds for its transcripts, so default
  key scopes do not change; any member or key of the organization reads.
  Both writes are throttled per caller.
- **The codec is shared.** `core/tabular.py` reads and writes the CSV and
  JSONL formats (UTF-8 with an optional BOM, a header naming exactly the
  columns, row numbers in errors) with a formula guard: a text cell starting
  with `=`, `+`, `-`, `@`, a tab or a carriage return is written with a
  leading `'`, which the reader strips; numbers are never touched. Slice
  2.7's exports use it.
- **Place in the layers.** `contacts` is a sibling of `communications`
  (`communications | contacts`) above `customers` and `catalog`, and joins
  the ADR-0006 model-runtime contract. The campaign lookup
  (`catalog.selectors.campaign_for`, `require_open`) was extracted from
  ingest so both slices share it; it keeps ingest's precedence (a campaign
  id is served whatever product is named beside it), and the agreement rule
  is the attempts' own. `contacts/0001_initial` refuses to reverse while
  attempts exist, as the other history tables' first migrations do.

## Consequences
- The outcome vocabulary and the import header are a public contract: a
  change is a new format version, not an edit (question 1).
- A dialer that exports local times must add the offset before importing.
- A first import of thousands of unknown phones creates as many customers in
  one request; the batch keeps that to seconds, and larger files belong to
  Phase 3's batches.
- `resolve_customer` and `resolve_many` are two implementations of one rule;
  `tests/integration/test_resolve_many.py` keeps them equal.
- The demo seed records a contact history for its calls (tries and the
  connected attempt each transcript came from, and a few customers with tries
  and no contact), derived from the stored calls so that reruns record nothing.
- Slice 2.5 reads `metrics_of` for the customer-campaign status; slice 2.6
  links a report's `conflict_id` to the review queue.
