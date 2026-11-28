# Runbook: guard sets

The guards decide a text before any model: an explicit opt-out is a stop, a lone yes or no
abstains (ADR-0012). Which rules they apply is a **guard set** (ADR-0037): `v1`, the English
rules every recorded key was made with, or `v2`, which adds the Hindi ones (romanized Hindi
and Devanagari opt-outs, Hindi bare replies). `v2` is not the default: switching to it is the
product owner's decision, after a Hindi speaker has reviewed its lists.

## The setting

| Setting | What it does |
|---|---|
| `GUARD_SET` | `v1` (default) or `v2`; anything else stops the process at start-up. **The set a communication ingested now is settled with.** Ingest reads it once, writes it on the communication (`communications_communication.guard_set`) and routes the scoring job by it. |

Only ingest reads the setting. Every later reader (the scoring job, a shadow job, the guard
retry of a communication that failed unguarded, a provider batch's guard check) uses the set
**written on the communication**, never its own process's setting. Compose gives one value to
every service all the same, and CI checks it. A research run names its set in its config
(`guards = "v2"`, none means `v1`), whatever `GUARD_SET` says.

## Before switching

1. A Hindi speaker has read `domain/hindi_words.py` and `domain/guards_hindi.py` (the list
   to review is in ADR-0037, "Consequences"), and any change they asked for is in. Every
   change moves `V2.rules_sha256()`, which `tests/unit/test_guard_sets.py` pins.
2. A `guards = "v2"` config has been run on the Hinglish dataset and its figures read
   (`experiments/hinglish/`); a false stop is the cost to look at.
3. For an organization with an LLM version, remember what the switch changes: a Hindi
   opt-out that `v2` decides is decided with no call and its text never leaves; under `v1` it
   goes to the provider like any text.

## Switching

Set `GUARD_SET=v2` in `.env` (or the deploy's environment) and restart the api and the
workers. **The order does not matter, and a restart that reaches one process before another
is safe**, because the set travels with the communication:

- a communication ingested before the api restarts is `v1`, and every worker reads it as `v1`
  after theirs restart too (a text a `v1` guard does not decide goes to the model; a Hindi
  opt-out in it is not a stop, as before the switch);
- a communication ingested after the api restarts is `v2`, and a worker still configured `v1`
  decides it by `v2`: a Hindi opt-out is routed to `scoring` as guard-decided and decided
  there with no call, never refused and retried on `llm`;
- a communication keeps the rules it was ingested under to the end, retries and shadows
  included: re-reading an old one with `v2` is a new ingest.

## Reading what happened

Run these as the superuser inside the container (`docker compose --env-file .env -f
infra/compose.yaml exec db psql -U intentguard`), which no policy binds. As
`intentguard_owner` or `intentguard_app` a session
starts with no tenancy scope and a table under row security returns no row (from slice 5.1a
`communications_communication`, from 5.1b every tenant table, ADR-0039): set a scope first,
`system` for a count across organizations, as
[`database-roles.md`](database-roles.md#reading-a-table-under-row-security-by-hand) shows.

```sql
-- as intentguard_owner or intentguard_app only: every organization's rows, for this session
SELECT set_config('app.org_id', '', false), set_config('app.scope', 'system', false);
-- how many assessments each set read, and how many each guard decided
SELECT guard_set, guard, count(*) FROM communications_assessment GROUP BY 1, 2 ORDER BY 1, 2;
-- communications by the set they were settled with
SELECT guard_set, status, count(*) FROM communications_communication GROUP BY 1, 2;
-- a v2 stop, to read with its evidence: the card shows the verdict and no cue list for a
-- Hindi or code-mixed call (`evidence.cues_skipped`)
SELECT id, communication_id FROM communications_assessment
WHERE guard_set = 'v2' AND guard = 'opt_out';
```

## Switching back

Set `GUARD_SET=v1` and restart. Communications already settled `v2` stay `v2` (their
assessments say so); new ones are `v1`. Nothing is rewritten, and the migration's reverse is
refused while a communication names another set.
