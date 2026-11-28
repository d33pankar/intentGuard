# ADR-0027: Inbox discovery

Status: accepted · Date: 2026-11-21

## Context
Phase 3 asks for unattended ingestion: "hourly discovery of new or changed
files; `ingested_files` manifest". The roadmap's exit criterion EC1 says
re-running the same input directory creates no duplicate communications,
assessments or decisions (`10-phase-3-plan.md`, slice 3.3). Batches already
turn a file into staged records and per-record jobs (ADR-0025). What
discovery adds is finding the files: where they are dropped, how often they
are read, and how a file is read once per version of it.

## Decision
- **The inbox is a prefix of IntentGuard's own object store**:
  `inbox/<organization id>/` in the local folder or the S3 bucket
  (ADR-0013). External buckets would need per-organization credentials, and
  secrets management is Phase 5.
  - An organization turns discovery on with `inbox_enabled` (owners and
    admins, through `orgs_update`, audited `org.updated`).
  - `OrgOut` shows the prefix and when it was last read.
- **When it is read.** A periodic `discover_inbox` (`DISCOVERY_CRON`,
  default hourly) queues one `discover_inbox_org` job per enabled
  organization. Each job's key is `inbox:<organization id>`, so one waits and
  one runs per organization.
  - `POST /orgs/current/inbox/scan` (`inbox_scan`, owners and admins, session
    only, audited `inbox.scan_requested`) queues the same job at once. While
    the inbox is off it answers 409 `inbox_disabled`.
  - `GET /orgs/current/inbox/files` (`inbox_files_list`) lists the manifest,
    so a member can see why a file was skipped or failed.
  - The orgs slice cannot import the communications slice, so the
    communications slice serves both endpoints, mounted under
    `/orgs/current/inbox`.
- **Files are read by the key listed, verbatim.**
  - The storage API cleans names: a `\` becomes `/`, and `..` is collapsed.
    A key read through it could therefore name another organization's object.
    Listed objects are read and deleted by their key exactly as listed
    (`core.objects.read_listed`, `delete_listed`): the S3 client directly, or
    the folder path.
  - A read or a delete acts only on the version listed: S3's `If-Match` with
    the etag, or the file's own etag checked again once it is open.
  - On a folder, only regular files are listed. Links (to files or to
    folders, dangling or not), pipes and devices are left alone, and no link
    is followed on the way to a file.
- **What is read.**
  - A file changed in the last 60 seconds may still be arriving, so it waits
    for the next scan. So does a file that could not be fetched, or that
    changed between the listing and the read: it gets no manifest row.
  - A folder's file arrives at the later of its modification and
    status-change times, because a copy may keep a modification time from long
    before.
  - Dot files (partial copies such as rsync's, `.DS_Store`) and `__MACOSX/`
    are left alone.
  - A `.jsonl`, `.csv` or `.zip` becomes a batch of its own (source
    `discovery`).
  - The run's loose `.txt` files share one batch (format `txt`), with each
    file a record read from its header block. That batch is split at 10,000
    files or 100 MiB, as a zip is bounded.
  - Other types, and files over 50 MiB, are recorded as `skipped` with the
    reason. A file that cannot be read gets a `failed` batch with the reason,
    which shows on the batches screen.
  - The same goes for a file whose batch the database refuses. One bad file
    never stops an inbox: only a lost database connection fails the scan, and
    the job runs again.
  - A scan streams the listing and records at most 10,000 files. It then
    queues the next scan at once, provided it made progress. A large drop is
    read in turns, and no file is ever hidden behind the ones already seen.
  - A reason never repeats a value from the file. A CSV without its header
    row would name its first record's cells as unknown columns. An upload
    shows that once to the person who sent it, but an inbox's reason is kept,
    so it names none.
- **Once per version of a file.**
  - `communications_ingestedfile` is the manifest: one row per (organization,
    SHA-256 of the key, etag), unique, written in the transaction that
    creates the file's batch. A concurrent scan that loses the race writes
    nothing.
  - A changed file (a new etag) is a new version and a new batch. Its records
    that were ingested before settle as `duplicate`, through the ordinary
    replay rules.
  - The etag is S3's own, or the folder's modification time and size.
- **Discovery acts as the system.** A `SystemActor` (`orgs/context.py`)
  holds `communications.ingest` and `org.view` only, and audit rows name it
  `discovery`. A discovery batch's record jobs act as it, since it has no
  member or key behind it.
- **Discovery never moves or deletes a file.** The retention purge deletes
  inbox files past the organization's window and empties their manifest
  names.
  - A file's age counts from when discovery first saw that version.
  - A file discovery never read counts from its arrival, and only while the
    inbox is off. While it is on, discovery reads the file first.
  - An inbox that cannot be listed is logged by the error's type and left for
    the next run. The other organizations are still purged.
  - No row refers to an inbox file, so the purge needs no outbox. A run that
    stops halfway leaves the rest to the next one, which lists the inbox
    again.
- **File names are personal data.** A recording's file name often carries the
  number.
  - Names are masked under `mask_pii`, keeping a letters-only extension: an
    email address takes the extension with it.
  - Logs name a file by its key's hash.
  - A failed scan is logged and raised by the error's type alone, because an
    operating system's message names the path.
  - `boto3`, `s3transfer` and `urllib3`, which log object keys at DEBUG, stay
    at INFO with the other value loggers (ADR-0015).

## Consequences
- EC1 holds by `tests/integration/test_discovery.py`, on the local folder and
  on S3 through moto. A second run over the same inbox creates no batch,
  communication, assessment or decision (table fingerprints). A changed file
  creates only its new records. An unsettled file waits, unsupported and
  oversized files are skipped, and a disabled organization is never read.
- The inbox grows until retention removes its files. Organizations without a
  window keep them, and each scan lists every file again, comparing them with
  the manifest 1,000 at a time.
- On AWS, the worker's role needs `s3:ListBucket` on the bucket (with the
  inbox prefix) besides object reads and deletes (Phase 5).
- The manifest keeps a hash of each key, so a scan never re-reads a file it
  has seen in that version, also after retention has emptied the name.
