# ADR-0030: Model versions, artifacts and promotion

Status: accepted · Date: 2026-11-22

## Context
Phase 4 trains models on a laptop (4.3), scores live traffic with candidates beside the
active model (4.4) and adds LLM scorers (4.10). EC3 asks that promoting a model from
candidate to active be a recorded, reversible action (`11-phase-4-plan.md`, slice 4.2).
Phase 1 left a global `modelregistry_modelversion` that mirrored the two built-ins
(`baseline`, `zeroshot`): no owner, no candidate status, no artifact, no second version
of a name, and a status any admin edit could flip. A campaign could not choose its
model: a request named one, or the default scored it. ADR-0028 made the registry one of
the three tables that hold the project's rows beside a tenant's.

## Decision
- **Model versions.** `modelregistry_modelversion` extends `ProjectOrOrgModel`. With
  `org` null a version is the project's: the built-ins this build ships, mirrored by
  `sync_models`, created `active`. With an `org` it is that organization's alone: a
  trained model, registered as a `candidate`. Its columns grow by:
  - `family`, the code that builds its scorer: `baseline`, `zeroshot`, `tfidf`,
    `onnx_classifier`, `llm` (CHECK). The built-ins took their name; the built-in
    families are the project's alone (CHECK), and so is the default model (CHECK).
  - `status`: `candidate` (never decides), `active`, `disabled` (CHECK).
  - `artifact_uri`, `artifact_sha256`, `artifact_size`: the bundle's object-store key
    (`models/<org id>/<model version id>/bundle.zip`), its SHA-256 and its size. A
    bundle family has all three and nothing else has any (CHECK).
  - `base_model`, `config` and `metrics` (written now: the manifest's training
    configuration and data version, and the headline val figures of the run that
    measured it), `created_by`. `kind` gains `linear` for the `tfidf` family.
  - `(org, name, version)` is unique with NULLS NOT DISTINCT, in place of `(name,
    version)`, and an organization has one active version of a name
    (`uniq_modelversion_active_name`), so a name always means one version. An
    organization's model never takes a built-in's name.
- **Bundles** (`scoring/bundles.py`, pure). A bundle is a zip of `manifest.json` (format
  `intentguard.bundle/1`, the family, a base model, the training configuration; unknown
  keys refused) and exactly the members its family names: `tfidf.json`, or
  `model.onnx`, `tokenizer.json` and `head.json`. It is hostile input:
  - the end record is read before Python's `zipfile` parses anything: one disk, no
    zip64, at most 8 entries and a 64 KiB central directory. The tail read reaches 20
    bytes past the longest comment, so a zip64 locator hidden behind a 64 KiB comment,
    which `zipfile` would follow to a forged directory of millions of entries, is
    always seen and refused;
  - every entry is a regular file under a name the family allows, once; a folder, a
    link, an encrypted entry, compression other than stored or deflated, a name like
    `../x` or `/x`, a name `zipfile` cuts short at a NUL, a second entry under one
    name, an archive under any name: each refuses the bundle, and so does anything
    `zipfile` or `zlib` raises of it (a corrupt deflate stream, a zip version it
    cannot read);
  - each member has a cap (64 KiB for the manifest, 36 MiB for `tfidf.json`, what its
    largest model of 200,000 terms needs, 600 MiB in all, and the file itself at most
    600 MiB), checked on what entries declare and again on what they inflate to, read
    in chunks that stop at the cap, with the CRC and the declared size checked: a zip
    bomb inflates no further than its cap;
  - no name from the zip is ever used as a path: members are compared with the
    family's own names and read through their entries, and nothing is extracted;
  - JSON members are strict: UTF-8 (a lone surrogate escape refused too), finite
    numbers, no repeated key, no NUL. A family bounds its member's structure before it
    is parsed: `tfidf.json` holds at most 9 arrays, one object and the commas
    200,000 features need, so a few kilobytes that inflate to `[],[],...` never become
    millions of Python objects;
  - `open_bundle` hashes the open file and parses that same file, so the SHA-256 it
    checks is that of the bytes it reads, before every first use.
  `write_bundle` writes a bundle byte for byte the same everywhere (sorted entries,
  stored, a fixed time and mode).
- **The store and the worker's cache.** A bundle is stored once, streamed
  (`core.objects.put_file`), and read back streamed (`core.objects.download_object`,
  stopped past its limit) from its key, computed from the row's owner and id
  (`artifact_key`). A promotion streams the stored bundle and compares its SHA-256
  and size with the row's (409 `artifact_mismatch`). The worker downloads a bundle
  once into `MODEL_CACHE_DIR/bundles/<sha256>/bundle.zip`, a folder named by the row's
  checksum: a file there is opened without following a link and without blocking (a
  pipe in its place never stalls a worker thread) and used only when it is a regular
  file that hashes to it; otherwise it is downloaded to a part file, verified, and
  moved into place, and a download whose checksum differs is dropped and refused. A
  fetch that cannot complete (the store unreachable, the cache unwritable) is
  `ModelUnavailableError`, logged by the error's type: its fixed message is what the
  communication's `error` stores, never a path, a bucket's URL or an id (ADR-0015).
  The API container mounts the model cache read-only: nothing in the API process
  fetches or caches a model.
- **What a version is never changes.** `trg_modelversion_pinned` (`modelregistry/0006`,
  `BEFORE UPDATE`) refuses a change to a version's id, owner, name, version, family,
  bundle key, checksum, size or base model (`model_version_pinned`): the bytes a
  version was registered, measured and promoted with are the bytes it scores with,
  and the bundle's key, computed from the id and the owner, stays theirs.
- **The registry** (`scoring/registry.py`). `get_scorer` takes a `ScorerRef` (name,
  version, family, prompt style, bundle folder and checksum, options). The built-ins
  behave as before: one scorer per name and prompt style, built from this build's
  code. A bundle scorer is cached by family, name, version, prompt style and
  checksum, at most four at a time, the least recently used dropped first. The
  `tfidf` family (`scoring/tfidf.py`) is TF-IDF and a multinomial logistic regression
  over the three labels, stored as numbers and words in JSON and scored in plain
  Python as scikit-learn's `TfidfVectorizer` and `LogisticRegression` score them (a
  test compares the probabilities to 1e-12): no scikit-learn at scoring time and no
  pickle, ever, and `scoring.bundles`, `scoring.tfidf` and `scoring.keys` join the
  ADR-0006 contract. A three-label score is its expected interest, `p(INTERESTED) +
  0.5 * p(UNCERTAIN)`; the policy band makes the label (ADR-0012). Only `tfidf` loads
  in this build: registering a family it cannot score (`onnx_classifier` until 4.3)
  is refused.
- **Which model scores: the version ingest settled.** `resolve_model(org, name,
  prompt_style)` answers the organization's active version of the name, else the
  project's; a candidate, a disabled version or another organization's is never a
  model a request may name (422 `invalid_input`, the name not repeated). Ingest
  settles the version, single uploads and batch records alike:
  `communications_communication.requested_model_version` (`PROTECT`, added by `ADD
  COLUMN ... NULL` in `communications/0008`, no backfill) is the version the request
  names, else the one the campaign's current policy version names, else the default,
  and `requested_model` keeps its name. A new policy version therefore changes the
  model of what is ingested after it, and never of what was ingested before. The
  worker scores with exactly the settled version: when it is no longer active
  (demoted or disabled since), the job fails with `ModelVersionInactiveError`, whose
  stored error is fixed text ("The model version chosen at ingest is no longer
  active"), and never falls back to another version of the name, which no one chose
  for it. Rows from before `0008` (null) resolve their name, as before. A pinned
  version that is neither the communication's organization's nor the project's (only
  ingest writes the pin, so another writer put it there) fails the job before
  anything is scored, an opt-out too (`ModelVersionNotVisibleError`), so no row of
  the organization names another's model. `0008`'s reverse is refused while a call
  still to be scored (pending or failed) holds a pin.
  - **Guards before models** (ADR-0012): the scorer is loaded only when a text needs
    it, so an opt-out is decided with the cap for its score and a bare reply as
    always when the model may not score now (`ScorerUnavailableError`: the version
    is no longer active, or the model cannot be loaded); only text the model must
    judge fails. A model that fails otherwise fails an opt-out too, so a research run
    on a failing model fails instead of recording its opt-outs. A score that is not a
    finite number never decides: an opt-out takes the cap, any other text fails
    (`NonFiniteScoreError`). A model's failure is stored by its type and the type's
    fixed title, never its message.
  - **The in-flight fence.** The decision's write transaction holds the scoring
    version (its shared turn in the version's queue, then its row `FOR SHARE`,
    parameterized SQL: Django has no `FOR SHARE`) and fails the job unless it is
    `active`: a demotion either waits for the job to commit or commits first and
    fails it, so no model-judged decision is written by a version demoted while it
    scored.
  - **A fair queue per version.** A row's `FOR SHARE` lets a new share request jump
    a waiting `FOR NO KEY UPDATE`, so a stream of decisions would starve a demotion.
    Every writer of a version therefore first joins the version's transaction-level
    advisory lock (`core.db.transaction_lock`, keyed by `serving.version_lock_name`):
    a decision and a policy version shared (`hold_active`, `lock_for_policy`), a
    status change exclusive (`promotion._lock`, before its row lock). PostgreSQL's
    lock manager queues a shared request behind a waiting exclusive one, so a late
    decision waits for a waiting demotion. The row locks stay, for writers that go
    around the services.
  - A batch's default prompt style is checked at creation against the model its
    defaults settle: the model they name, else their campaign's current policy's (the
    default when it names none), else, with no campaign, a style some active model
    the organization may use takes (422), as a style every record would be refused
    for.
- **Registering** (`register_candidate`, `research.manage`). The bundle meets every
  rule and its family's parser before anything is written; then one transaction writes
  the row as a candidate, stores the bundle (deleted again when anything after fails)
  and records `model.registered` (family, checksum, size). `manage.py model_import`
  acts as the system (`model_import`, `research.manage` only), `--run` copying the
  headline figures of a val run that scored the name and version from these bytes
  (its `artifacts.bundle_sha256` is the bundle's); `seed_demo` acts as the
  organization's owner and checks, before it writes anything, that the demo's val
  run is not another organization's. The input file is first copied into a private
  temporary file, and that copy is checked, hashed and stored, so a file changed
  while it is registered is never what the store holds. There is no upload endpoint:
  a bundle may be hundreds of megabytes (`just model-import-stack` copies one into
  the stack; its values reach the script as arguments, never pasted into its text).
- **Promotion and demotion** (`modelregistry.services.promotion`, `models.promote`:
  owners and admins, question 6; no API key holds it). Both look the version up among
  the organization's own: a built-in or another organization's is not found (404).
  - A reason of 10 to 500 characters, staff's free text: masked while the organization
    masks (ADR-0024), kept on the promotion row for the organization's members, never
    in a log line, an audit payload or a problem detail. A built-in's promotion rows
    are read by every organization, so their reasons (an operator's) are withheld: the
    API shows them empty.
  - `promote` needs a candidate (409 `model_not_candidate`) and at least one evidence
    run, at most 20, every one a recorded `eval` run on val or test that the
    organization may read, that names this version and, for a bundle family, that
    scored these bytes (its `artifacts.bundle_sha256` is the version's checksum) (409
    `model_not_evaluated`): no promotion without a measurement of these bytes. The runs are the experiments slice's, which
    sits above the registry: it connects its reader at start-up
    (`connect_evidence_reader`, as datasets connects its purge receiver); with none
    connected, every promotion is refused. The stored bundle's checksum is verified
    before the row lock (a bundle may be large). Another active version of the name
    refuses it (409 `model_name_active`): demote that one first.
  - `demote` takes an active version back to `candidate` (409 `model_not_active`
    otherwise), refused while a campaign's current policy version names it (409
    `model_in_use`): the campaign moves to another model with a new policy version
    first.
  - Each locks the version's row `FOR NO KEY UPDATE`, writes the promotion row, the
    status and `model.promoted` or `model.demoted` (the status change, the promotion's
    id, the evidence ids; a promotion also the checksum of the bytes that now decide),
    then runs the deferred triggers' checks inside its
    transaction (`SET CONSTRAINTS ... IMMEDIATE`, then `DEFERRED` again), so their
    refusals are the service's to answer, caught by the constraint's name.
  - An operator disables or enables any version with `manage.py model_status`, written
    as the system (no actor): enabling returns an organization's version to
    `candidate`, to be promoted again with its evidence, and a built-in to `active`;
    the default model is never disabled, and neither is a version a campaign's current
    policy names (`model_in_use`): there is no kill switch yet that stops a model in
    use without a new policy version first (a follow-up). An organization's trail
    records `model.disabled` and `model.enabled` by `model_status`; a built-in's
    history is its promotion rows.
- **Promotions** (`modelregistry_modelpromotion`, append-only by trigger, every FK
  `PROTECT`): `org` (the version's owner, null for a built-in), `model_version`,
  `action` (`promote`, `demote`, `disable`, `enable`), `from_status`, `to_status`,
  `actor` (null for the system), `reason`, `evidence_run_ids` (plain ids: `experiments`
  sits above). CHECKs hold each action to its moves, the reason to 10-500 characters,
  a person behind every promotion and demotion, and the evidence to a JSON array of at
  most 20, at least one for a promotion. `created_at` is the database's statement time,
  so the newest row is the last one written under the version's lock, whatever process
  wrote it. `0005` gave a built-in disabled before it the row its history needs.
- **A policy version names its model.** `catalog_policy.model_version` (`PROTECT`, null
  for the default model), added by `ADD COLUMN ... NULL`, so the append-only trigger
  never fired. A policy version is a full snapshot: a `model_version_id` left out
  means the default model, as every field left out takes its default.
  `add_policy_version` takes the model's shared turn and its row `FOR SHARE`
  (parameterized SQL), then locks the campaign, and holds both until it commits, so
  policy versions naming one model (a built-in every organization uses) never wait for
  each other while a status change waits for them, in their order of arrival; it
  refuses a model that is not active and visible to the campaign's organization (422, field `model_version_id`, saying nothing of whether it
  exists). `policy.version_created` shows `model_version_id` when it changes;
  `PolicyOut` and `CampaignOut` carry `model_version` (null: the default), and
  `campaigns_list` takes `model_version_id`: the campaigns whose current version
  names it.
- **Two facts the database holds**, as deferred constraint triggers like
  `reviews/0003`'s, so they hold under raw writes too (`SET CONSTRAINTS ALL IMMEDIATE`
  shows them):
  - `modelregistry/0005`: for every version a statement inserted or whose status or
    owner it changed, and every version a promotion was written for, its promotions,
    walked oldest first, start where a version starts (`active` for the project's,
    `candidate` for an organization's), each moving from where the one before left it
    and belonging to the version's owner, and the status is where the newest left it
    (`model_status_promoted`, `model_promotion_history`, `model_promotion_owner`).
  - `catalog/0004`: a campaign's newest policy version names no model, or one that is
    `active` and the project's or the campaign's organization's: checked for the
    campaign of every policy version inserted (`policy_model_active`) and for the
    campaigns that name a version whose status or owner changed (`model_in_use`). It
    lives in the catalogue's migration, not the registry's (the EC3 row of the plan
    names `modelregistry/0005`), because the registry sits below the catalogue and its
    migrations name no catalogue table.
  - Lock order: a promotion, demotion or status change takes the model's turn
    (exclusive) and its row, and nothing else; a policy version takes the model's
    turn (shared) and its row, then its campaign; a scoring job takes its
    communication, then the model's turn (shared) and its row, then its effective
    customer, then its campaign, which the decision row's foreign key share-locks.
    Every reader takes the model before the campaign, and nothing that holds a
    customer or a campaign waits for a model, so no two writers wait for each other
    in a circle. (With the campaign first, a policy version queued behind a waiting
    demotion while holding the campaign a decision needed: a circle PostgreSQL broke
    only after `deadlock_timeout`; `test_model_pinning.py` times that interleaving.) A demotion and a policy version
    that names the model see each other's commit; two policy versions share the model
    while a demotion waits for both; a demotion waits for a job that holds the model,
    and a job or a policy version that comes after a waiting demotion waits behind
    it; of two promotions at once, one wins (`test_model_promotion.py`,
    `test_model_pinning.py`).
- **Runs name models of their own owner.** A run names the project's versions or its
  owner's, never another organization's (`experiments.services.rules`, recorded or
  imported), so one organization's run is never evidence for another's promotion and
  a project run never shows a tenant's model to every organization.
  `registered_version(owner, name, version)` looks a run's model up among the owner's
  versions, then the project's. `import_run(export, owner=org)` imports an
  organization's run from a file outside the repository (the demo's): its dataset
  version is still the project's, its model must be the organization's registered
  version, and the ids are kept. `run_keys` takes a bundle model's behaviour (its
  family and checksum); `scoring.keys` computes the keys in pure Python for the
  scripts, with the same digests as before for the built-ins.
- **The demo's candidate.** `experiments/demo-candidate/train.py` (scikit-learn,
  offline; texts through `FileDataset.records`, train and val only) trains a unigram
  `tfidf` model on the frozen benchmark's 22 train calls and scores the 17 val calls
  through the worker's pipeline with the plain-Python scorer. It writes the two
  members (8 KB of JSON) and the val run's export into
  `intentguard/cli/demo/tfidf-candidate/`. `seed_demo --candidate [--no-calls]`
  registers the bundle for the organization as its owner, with the run's headline
  figures, and imports the run as the organization's: the journeys promote the
  candidate with it, and CI's e2e job runs it after `bootstrap`.
  `test_demo_candidate.py` scores the val split again and compares every row, figure,
  hash and key, and trains again to the shipped numbers.
- **API.** `models_list`, `models_get`, `model_promotions_list` (a keyset page, newest
  first), `models_promote` and `models_demote`: session only and throttled (`read`,
  `write`); any member reads. `models_list` gains `family`, `owned`, `artifact_sha256`
  and `calibrated` (false until 4.3 fits calibrations); `models_get` adds the
  configuration, the metrics, the size, the base model and who registered it, never
  the store's key. Promote and demote answer with the version.
- **Layers:** `customers | catalog > modelregistry > orgs`: a policy version names a
  model version, and the registry imports no slice above it.

## Consequences
- EC3 holds in the database: a status never changes without its promotion row, a
  promotion never without a measurement, a campaign never decides with a candidate or
  another organization's model, and every promotion and demotion is a row and an event.
- The fair queue has a price: a waiting demotion (or promotion, or status change)
  holds up every new decision and policy version of that version until the slowest
  in-flight job holding its turn commits, and that job keeps its turn through its
  wait for the effective customer's lock, which a merge of that customer can
  prolong.
- A guard-decided assessment names the settled version even when the model did not
  run: an opt-out decided without its model (unavailable, or its version demoted) is
  recorded at the cap, as one the model scored would be, under that version; its
  evidence names the guard.
- A call settled on a version that stops being active stays failed on retry: there
  is no re-pin yet (a follow-up). The operator's recovery today is to make that
  version active again (demoting the name's other active version first, if any),
  retry the failed calls (`retry_failed_scoring`, `batches_retry`), then move on; or
  to submit the call again under a new idempotency key, which settles today's model.
- A name means one active version. Moving a campaign from `v1` to `v2` of one name is
  four steps (another model for the campaign, demote `v1`, promote `v2`, `v2` for the
  campaign) or a new name. A version that stops being active before its queued
  communications are scored fails them (after the job's retries, each failing the
  same way), opt-outs and bare replies excepted; a retry scores them once that
  version is active again, never with another one.
- Known limits: the worker keeps four loaded bundle scorers (least recently used
  dropped first) and caches no failure, so a bundle that cannot be loaded is fetched
  again by each job that needs it; the bundle cache is never evicted; a `tfidf`
  vocabulary holds words of its training texts and lives in the object store and the
  cache, outside retention (ADR-0024); `model.onnx` (4.3) is input a native parser
  reads, loaded only after its checksum is verified.
- `models_list` no longer answers API keys, which could read it before: the plan makes
  the model endpoints session only. Integrators name a model by its name, which the
  request validates.
- Bundles stay in the object store for good: deleting an organization's models and
  their bundles at offboarding is Phase 5's.
- Only `tfidf` models register until 4.3 teaches the registry `onnx_classifier`; its
  members are already the bundle format's.
- The demo's val run keeps its id, so one organization per database imports it.
- A promotion verifies the stored bundle and the worker verifies the cached one;
  someone who can write the object store or the model cache can still swap what the
  next first load reads, which is the checksum's to refuse.
