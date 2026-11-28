# Runbook: LLM providers

Organizations may score with an LLM of their own through an OpenAI-compatible endpoint, or
through Anthropic's or Google's own API (slice 4.11), with their own key (ADR-0036). This
runbook covers what the operator owns: the keys that seal the credentials, the allowlist of
endpoints, the worker that makes the calls, reading what was sent where, and the backfills
that score a past period.

## The settings

| Setting | What it does |
|---|---|
| `CREDENTIALS_KEYS` | Fernet keys, comma separated. The first seals new credentials; every one opens. Empty: the feature is off (409 `llm_unavailable`), and every LLM job is refused `llm_unavailable` (retried). Never derived from `DJANGO_SECRET_KEY`. A malformed key stops the process at start-up. |
| `LLM_ALLOWED_HOSTS` | The endpoints a credential may name: `host:port` (https only) or `http://host:port` (plain http, for a host on your own network). Empty: nothing is reachable. A malformed entry stops the process. |
| `LLM_WORKER_SHUTDOWN_TIMEOUT` | How long the `llm-worker` lets a running call finish when stopped (120 s, longer than a call's 90 s budget). Every process reads it: the stalled-job recovery runs an `llm` job again only once its worker has been silent past it plus three heartbeats (150 s with the defaults); every other job keeps its minute. |

Compose gives the allowlist and the shutdown timeout to the api and every worker, and
`CREDENTIALS_KEYS` to the two services that open a credential and no other: the `api` and
the `llm-worker` (not the `worker`, the `shadow-worker` or `migrate`; CI checks it of each
rendered stack). **For the Compose stack the variable to set is `COMPOSE_CREDENTIALS_KEYS`**
(the root `.env` on a laptop, Coolify's variables on the test server): Compose hands it to
those two services under the name Django reads, and every other service holds a placeholder
under it, since Coolify gives each variable to every container (ADR-0040). Wherever this
runbook says to put a key in `CREDENTIALS_KEYS`, a stack means that variable; the host dev
loop reads `CREDENTIALS_KEYS` itself. Two things call a provider: the `llm-worker`
(`--queues llm --concurrency 4`), for the jobs of LLM versions that need the model, and the
`api`, when a member presses Test on a credential (one fixed, invented sentence). Nothing
else may: the code refuses any other caller before it reads or sends anything
(`llm_wrong_queue`), and the decision path's `worker` and the `shadow-worker` have no key
to open a credential with. Locally, `just dev-llm-worker`.

A job reaches the `llm-worker` only when it will call the provider. An opt-out and a bare
reply are decided by the guards, which come first and call nothing, so their scoring jobs
are queued on the `scoring` queue at ingest: a customer's stop never waits for a provider,
and its text never leaves. (The guards are the communication's own guard set, settled at ingest
and read by every worker after it: `guard-sets.md`.) A job queued again later (the batch sweep, `retry_batch`,
`retry_failed_scoring`) goes to `llm` whatever its text, by its version alone; one that is a
stop is decided there by the same guards, with no call. (An LLM shadow of such a call stays
on `llm` too, where it decides the same way and sends nothing.) `jobs.md` lists the
queues.

### A slow endpoint on the allowlist

Each call holds one of the `llm-worker`'s four slots for the call's budget at most (90 s).
A provider you listed that answers every request as slowly as that allows (a tarpit) can
therefore hold all four slots, and the LLM jobs of every organization wait behind it: LLM
scoring and LLM shadows are delayed, nothing else is (the scoring of a stop or a bare
reply and of a local model does not use the queue). There is no per-credential cap on slots, and none is planned.
What bounds it is yours: list only hosts you trust (below), keep each credential's daily
cap (the budget) low enough to notice, and when one credential misbehaves read
`communications_llmcall` (below), revoke it or remove its host from `LLM_ALLOWED_HOSTS`.

### The two vendors

- **To let an organization use Anthropic or Google, list their hosts**:
  `api.anthropic.com:443` and `generativelanguage.googleapis.com:443`. Nothing else is
  needed: the adapters use the vendors' SDKs but reach only the credential's own scheme,
  host, port and the vendor's API path, and **the environment is inert, by construction and by
  test** (`tests/unit/test_llm_sdk_environment.py`: the SDKs' variables, a hostile profile on
  disk, proxies and certificate settings, for both vendors, in fresh interpreters). What that
  means: no `ANTHROPIC_*`, `GOOGLE_*` or `GEMINI_*` variable (a key, a base URL, a profile,
  `ANTHROPIC_CUSTOM_HEADERS`, `GOOGLE_GENAI_USE_VERTEXAI`, `GOOGLE_GENAI_CLIENT_MODE` with its
  replays directory, a debug switch), no proxy variable, no certificate variable
  (`SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, ...) and no file in `~/.config/anthropic` changes a
  request, a header, a URL or where an answer comes from, and nothing a transcript holds is
  written to disk by an SDK. So do not set them to "configure" a vendor: they are ignored.
  The requests carry a fixed set of headers (`Host`, `User-Agent`, `Accept`,
  `Accept-Encoding: identity`, `Connection`, the body's length and type, the vendor's version
  header and the key) whose values this system sets itself. One consequence: a deployment that
  must reach a vendor through an HTTP proxy cannot, by variable; list a gateway's host as the
  credential's URL instead.
  A credential names the vendor's URL (`https://api.anthropic.com`,
  `https://generativelanguage.googleapis.com`) and a model id the organization types; its Test
  button sends one invented sentence and shows whether the vendor takes the id.
- **The SDKs are pinned** (`anthropic>=2.12,<3`, `google-genai>=3.6,<4`) and a test holds the
  Anthropic API version the adapter sends (`2026-10-21`) to the installed SDK's: an upgrade
  that moves it fails CI until someone decides.
- **A model's refusal** (`stop_reason` `refusal`; a Gemini block or a blocked finish) fails the
  communication with `llm_refused`. It is not retried and no other model is tried; `refused`
  rows in `communications_llmcall` count them.

### What to list in `LLM_ALLOWED_HOSTS`

- **Only names you control or trust, or IP addresses.** Nothing checks, after the
  connection, that a listed name did not resolve to a private address: a name whose DNS
  someone else controls could aim the worker at an internal service.
- **Only names that may be shown.** Every organization's owners and admins see the list
  (`egress_consents_list.allowed_hosts`) to choose a host, internal names included.
- **A gateway** (OpenRouter-style) sends each request to whatever company runs the model
  the credential names. Consent to a gateway covers every model its credentials name;
  the consent statement says so.

## Rotating the credentials key

1. Make a new key: `uv run manage.py rotate_credentials --new-key` (in the stack,
   `docker compose exec api python manage.py rotate_credentials --new-key`). It prints
   the key and writes nothing.
2. Put it **first** in `CREDENTIALS_KEYS`, the old key after it, and restart the api and
   every worker. New credentials are sealed with the new key; the old one still opens
   the others.
3. Reseal every credential: `manage.py rotate_credentials`. Each is resealed in its own
   short transaction; one already under the new key is left alone, so the command may
   run again after a failure. It prints how many it resealed, never a secret.
4. Remove the old key from `CREDENTIALS_KEYS` and restart again.

If step 3 stops with "keep the key that sealed it", a credential was sealed with a key
that is no longer configured: put that key back and run it again.

Losing every key loses every stored secret: organizations add their credentials again.

## Removing a host from the allowlist

Take the entry out of `LLM_ALLOWED_HOSTS` and restart. Then:

- credentials naming the host stay, active; their test answers 422 `host_not_allowed`,
  and no new credential may name it;
- every call to it is refused before anything is sent (`llm_host_not_allowed`): queued
  and new jobs retry with backoff for their four runs (a redeploy that dropped the entry
  by mistake heals itself), then settle `failed` with that code;
- once the entry is back, `manage.py retry_failed_scoring` scores the failed ones again.

The same holds for a lost `CREDENTIALS_KEYS` (`llm_unavailable`).

## Consent

Owners grant and revoke consent per host in Settings (`egress.consent`). A revocation
stops the next call at once: every job checks consent before it calls, and an answer
that arrives after a revocation is discarded. Communications are still stored and the
opt-out guard still decides a customer's stop; the rest settle `failed` with
`llm_consent_missing` (not retried) until an owner consents again and an operator runs
`retry_failed_scoring`.

A consent stands only under the current consent statement. When a release changes the
statement (its version goes up), owners must consent again before calls resume. **Version 4
(slice 4.11) says what a provider keeps when a past period is scored through its batch
interface** (it holds the texts until its batch ends and the results for its own retention
period; Anthropic's is 29 days): deploying it makes every existing consent show as needing
consent again, so tell owners first, and expect LLM communications to fail
`llm_consent_missing` until they have. Version 3
(the statement says plainly that masking is best-effort: phones, emails and codes are
masked in their common written and spoken forms, and names, addresses and any other
identifier are not detected) replaced version 2: every consent granted before it stopped
allowing calls the day it was deployed, and every LLM communication whose text needs the
model fails `llm_consent_missing` until its owner consents again and you run
`retry_failed_scoring`. Tell owners before you deploy a release that changes the statement.

## The daily cap

Each credential has a daily request cap (UTC day, 200 by default). Every request made
counts, scoring, shadow and the credential's test alike, whatever its outcome; a refusal
before a call does not. Concurrent calls can overshoot it by at most the calls in flight
at once (the `llm-worker`'s concurrency plus concurrent tests from the API). Any member
whose work uses the model draws on it, so one member can use a day's calls up: it is a
budget against runaway cost, not a quota per member. Refused calls settle `failed` with
`llm_daily_cap_reached`; retry them the next day with `retry_failed_scoring`.

## Backfills

A backfill has a model version score a campaign's past communications as shadow assessments
(never a decision). Members with `research.manage` start one from a model's Comparison tab:
an estimate first (count, characters to send, the cap left today), then the start.

```sql
-- What is running, and how far
SELECT id, mode, status, total, done, failed, error_code, created_at, completed_at
FROM communications_backfill
WHERE completed_at IS NULL OR created_at > now() - interval '1 day'
ORDER BY created_at DESC;
```

- **`jobs` mode** queues one job per communication at priority **1**, the lowest: it runs on
  the `shadow` queue (a local model) or the `llm` queue (an LLM), after every live job, so
  it shares the `llm-worker`'s four slots with live scoring and live shadows and takes hours
  for thousands of calls. That is intended; nothing live waits for it. `backfill_stopped`
  means a job found its backfill cancelled and made no call.
- **`provider_batch` mode** (Anthropic, Google) submits one batch. Three jobs of the **`llm`
  queue** run it: `submit_provider_batch`, `poll_provider_batches` (every five minutes) and
  `cancel_provider_batch`. A batch usually ends within the hour and at most in 24; results are
  read at the next poll after it ends. The `llm-worker` must therefore be running, with
  `CREDENTIALS_KEYS`, for a batch to be read: the decision path's workers cannot.
- **Reading a result** is idempotent: a backfill whose poll failed is read again at the next
  tick and the rows already stored are not written twice.
- **Cap.** Jobs mode counts each request the day it is sent. A batch is **held** against the
  cap before its upload (`communications_backfill.reserved_requests`, under a lock of the
  credential, so two submissions never overshoot it) and turned into `backfill_batch` call rows
  only when the provider accepts it: the cap counts calls plus holds. A submission larger than
  the cap left today is refused (`llm_daily_cap_reached`: raise the credential's cap or narrow
  the range). A refused upload (a 429, a 401) leaves its hold for the retry, which reuses it; a
  backfill that fails without an upload, or is cancelled before one, releases it. An upload of
  unknown outcome keeps its hold for the UTC day (see `provider_batch_submit_unknown`).
```sql
-- What is held against a credential's day right now
SELECT b.id, b.status, b.error_code, b.reserved_requests, b.reserved_at
FROM communications_backfill b
JOIN modelregistry_modelversion m ON m.id = b.model_version_id
WHERE m.credential_id = '<credential id>' AND b.reserved_requests > 0
  AND b.reserved_at >= date_trunc('day', now() AT TIME ZONE 'UTC');
```
- **Progress** is the backfill's items (`communications_backfillitem`): `total` is how many
  there were at the start, and a backfill is over when none is `pending` or `sent`. A job that
  ran twice counted once.
```sql
SELECT status, count(*) FROM communications_backfillitem WHERE backfill_id = '<id>' GROUP BY 1;
```
- **Cancelling** (Cancel on the backfill, `backfills_cancel`) deletes the jobs not yet taken
  and asks the provider to cancel a batch (best effort); what the provider had already
  processed is stored when the batch ends, so a cancelled batch backfill closes (`completed_at`)
  only then.
- **Error codes** (`communications_backfill.error_code`, the first failure, or the batch's):
  `llm_refused`, `llm_invalid_output`, `llm_daily_cap_reached`, `llm_credential_revoked`,
  `llm_consent_missing`, `llm_auth`, `model_disabled`, `provider_batch_failed`,
  `provider_batch_expired`, `provider_batch_timeout` (48 hours), `provider_batch_item_errored`,
  `provider_batch_item_expired`, `provider_batch_item_canceled`, `provider_batch_item_missing`,
  `backfill_too_large_for_batch`, `provider_batch_submit_unknown`, `worker_stopped`,
  `shadow_failed`, `shadow_abandoned`. None carries a provider's words.
- **Revocation, and a host taken off the allowlist.** Revoking a credential, withdrawing its
  host's consent or removing its host from `LLM_ALLOWED_HOSTS` stops a sent batch from being
  read at all: at the next poll its backfill settles `failed` with the code
  (`llm_credential_revoked`, `llm_consent_missing`, `llm_host_not_allowed`; a cancelled one stays
  `cancelled`), its items stay unscored, and the model can be backfilled again. The batch still
  exists at the provider: cancel it there if you do not want it processed. An answer that
  arrives after a revocation is discarded. A worker without `CREDENTIALS_KEYS` cannot ask or
  cancel, and gives a batch up after 48 hours.
- **A stuck backfill.** A provider-batch backfill with no `provider_batch_id`, no
  `upload_started_at` and a lapsed `submitting_until` is queued for submission again by the
  poller. One that never ends is given up after 48 hours. `retry_stalled_jobs` recovers a dead
  `llm-worker`'s jobs as for any LLM job (150 s).
- **`provider_batch_submit_unknown`.** The upload began (`upload_started_at` is set) and no
  batch id came back: a timeout, a transport failure, a 5xx or an answer that could not be
  read, or a worker that died in the middle. The provider may hold a batch this system does
  not know, so it is **never sent again** and the backfill is `failed`. To check: list the
  provider's batches (Anthropic's console, or `GET /v1/messages/batches`; Google's
  `batches.list`) and look for one created at `upload_started_at` with this backfill's number of
  requests. If it is there, cancel it (it holds the customers' masked texts and is billed), and
  start a new backfill; if it is not, start a new one. The batch's hold
  (`reserved_requests`) stays counted against the credential's cap for the UTC day it was made,
  and the next day starts whole. The same holds for `backfill_batch_unrecorded` in the log
  (the provider took a batch and the database could not record its id three times: the log line
  carries the provider's batch id, which holds no text).
- **The provider keeps a batch's texts until it ends and its results for its own retention
  period** (Anthropic 29 days): the consent statement says so.

## Reading `communications_llmcall`

One row per request made: no text, no key.

```sql
-- Today's calls per credential and outcome
SELECT credential_id, purpose, outcome, count(*), avg(latency_ms)::int AS ms,
       sum(input_tokens) AS tokens_in, sum(output_tokens) AS tokens_out
FROM communications_llmcall
WHERE created_at >= date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'
GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;

-- What a provider has been answering lately
SELECT outcome, status_code, count(*)
FROM communications_llmcall
WHERE credential_id = '<id>' AND created_at > now() - interval '1 hour'
GROUP BY 1, 2 ORDER BY 3 DESC;
```

- `outcome`: `ok`, `invalid_output` (retried once), `refused` (the model declined),
  `rate_limited`, `auth` (the key is wrong: replace the credential), `timeout`, `error`
  (with `status_code`: 408, 425, 5xx and transport failures are retried; any other status
  is not, and the communication's error is `llm_rejected`).
- `purpose`: `scoring`, `shadow`, `backfill` (a backfill's job), `backfill_batch` (one row per
  request of a provider batch, written when it is submitted), `test`.
- The credential's `last_error_code` holds the last failed call's code;
  `retry_failed_scoring` reruns failed communications once the cause is fixed.
- The worker logs each call as `llm_call` with ids, the purpose, the outcome, the status
  and the latency, never a URL, a header or a body; httpx and httpcore, and the vendors' SDKs
  and the library they run on (`anthropic`, `google_genai`, `httpx2`, `httpcore2`), log
  nothing below WARNING. A backfill logs counts by fixed code only (`backfill_submitted`,
  `backfill_results_stored`, `backfill_batches_polled`), never a result or a text.
