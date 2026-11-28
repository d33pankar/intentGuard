# ADR-0013: LocalStack Pro is the local S3; moto covers S3 in tests

Status: accepted · Date: 2026-10-30

## Context
Raw transcript objects go through Django's `objects` storage alias
(`core/objects.py`): a directory by default, an S3 bucket through
`django-storages` when `OBJECT_STORAGE=s3`. The plan named MinIO as the local
S3, but nothing ever ran the S3 path: tests and CI used a directory, and the
`minio` Compose service was never wired to the app. MinIO's community edition
is no longer maintained (the repository was archived on 2026-04-25 and ships
source only), so its image gets no fixes. LocalStack images need an auth token
since 2026.03; the team has LocalStack Pro.

## Decision
- Locally, S3 is LocalStack Pro in an opt-in Compose overlay,
  `infra/compose.localstack.yaml`: `just up-s3` runs the stack on it,
  `just localstack` starts it alone for the host dev loop. The overlay switches
  `migrate`, `api` and `worker` to `OBJECT_STORAGE=s3`, binds LocalStack to
  127.0.0.1, and enables persistence (the `localstackdata` volume) so objects
  outlive restarts like the rows that point at them. A READY hook creates the
  bucket, and the service only reports healthy once that hook has succeeded.
  The image tag is pinned, because persisted state may not load into another
  LocalStack version.
- `filesystem` stays the default for `just up`, the host dev loop and CI, so
  nothing else needs a LocalStack account.
- One contract suite (`tests/integration/test_object_storage.py`) runs the
  object store against a directory and against S3 through moto on every test
  run, and against a live LocalStack when `IG_TEST_S3_ENDPOINT` is set.
- MinIO is removed.

## Consequences
CI exercises the S3 code path with no token and no container. S3 mode needs
`LOCALSTACK_AUTH_TOKEN` in `.env`, and `just` stops early with a clear message
without it. LocalStack snapshots state every 15 seconds by default, so a crash
can lose the last few seconds of writes, which is acceptable locally. When
Renovate bumps the pinned tag, LocalStack may refuse the old snapshot: remove
the `localstackdata` volume and the hook recreates the bucket. Production
buckets come from infrastructure code in Phase 5, not from the hook.
