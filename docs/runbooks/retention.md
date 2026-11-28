# Runbook: retention purge

The purge (ADR-0024) removes what an organization no longer needs after its
retention window: every communication received (`created_at`) more than
`retention_days` days ago loses its transcript text, its evidence text (the
quotes and excerpts of its assessments) and its raw object; resolved identity
conflicts that old lose their submitted phone and email. Organizations whose
`retention_days` is null keep everything; new organizations start at 90 days.

## What stays

The communication row with its `text_sha256`, `text_chars`, `metadata`,
`interaction_ref`, status and times; every assessment (label, score, guard,
the evidence structure: verdict, prompt, cue words, speakers, strengths);
every decision version; reviews and their notes; labelled examples (label and
hash); contact attempts; customer master data (names, addresses,
identifiers; question 16 of the Phase 2 plan leaves these to Phase 5); open
identity conflicts (reviewers still need their submissions).

The API shows a purged communication with `has_text` false and
`text_purged_at` set, and its evidence with `redacted` true and empty quotes.

## How it runs

The worker runs `purge_expired_text` every night at 03:30 UTC: a Procrastinate
periodic task with a lock (one run at a time) and a queueing lock (one queued
job at a time); two runs at once would be safe anyway, since each batch is
selected `FOR UPDATE SKIP LOCKED`. It is idempotent and cumulative: a missed
night is caught up by the next run, and a run that finds nothing writes
nothing.

Each batch of 500 rows is one transaction: the rows are emptied, their object
keys parked in `raw_object_pending_delete`, and one `retention.purged` audit
event (system actor `retention`; kind, count, cutoff, window) is written.
After the commit the parked objects are deleted and each key cleared; a delete
that fails leaves its key parked, logs `raw_object_delete_failed` with the
communication id, and is retried at the start of the next run, for every
organization that has a parked key, whether or not it still has a window (five
failures in a row end the attempt until the next run).

## By hand

```bash
cd apps/api
uv run manage.py purge_expired --dry-run            # counts only
uv run manage.py purge_expired --org lab            # one organization
uv run manage.py purge_expired                      # every organization with a window
```

On the Compose stack: `docker compose --env-file .env -f infra/compose.yaml
exec -T api python manage.py purge_expired --dry-run`.

The command prints the counts (communications emptied, conflicts redacted,
objects deleted and still pending). Pending objects after a run mean the
store refused a delete: check the api logs for `raw_object_delete_failed`, fix
the store (credentials, bucket policy), and run again.

## What the purge does not cover

- A client-chosen `idempotency_key` and an `interaction_ref` are kept as the
  client sent them; a client that puts a name or a number in them keeps it in
  the row.
- `text_sha256` and a conflict's `fingerprint` are unsalted hashes: a very
  short transcript, or a known phone and email pair, can be confirmed by
  hashing a guess. They identify replays and repeats; they are not secrets.
- Dead tuples and backups hold the old values until the database vacuums the
  table and the backups age out; this is the operator's retention, not the
  application's.
- A transcript sent again after its window is a replay: the purged row is
  returned as it is and the text is not stored again.
- A decision still in the review queue loses its transcript with the rest;
  the reviewer sees the cue words and the scores, not the quotes.

## Caveats

- Rows written before slice 2.8 keep their evidence quotes inside the
  append-only assessment row (schema 1); there is no production data, and a
  local database is reset with `just reset`.
- The seeded demo rows are purged 90 days after seeding, not after their call
  dates: the window counts from receipt.
- Masking (`mask_pii`) is forward-only and separate from the purge: turning it
  on does not rewrite stored text.
