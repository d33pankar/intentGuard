# IntentGuard

*Understand intent. Make smarter outreach decisions.*

IntentGuard scores customer communications for interest versus disengagement
and recommends whether an outreach campaign should keep contacting a customer
(the When-To-Stop decision). This repository is the v2 rebuild: a Next.js 16
web app, a Django 6.1 + Django Ninja API, a Procrastinate worker and
PostgreSQL 18. The plan, architecture and roadmap live in [docs/plan](docs/plan).

## Five-minute setup

Prerequisites: Docker, [uv](https://docs.astral.sh/uv/), Node 24 (npm 11 comes
with it) and [just](https://github.com/casey/just).

```bash
cp .env.example .env
just install          # uv sync + npm ci
just db               # PostgreSQL 18 in Docker; a new volume also gets the two database roles (ADR-0038)
just migrate          # as the schema owner (OWNER_DATABASE_URL); the api and workers connect as a role that cannot change it
just bootstrap        # first owner + organization (defaults: e2e@intentguard.local / e2e-password-change-me / lab) and a reviewer (e2e-reviewer@intentguard.local / e2e-reviewer-password-1)
just superuser        # optional extra admin for http://localhost:8000/internal/admin/
just dev-api          # http://localhost:8000/api/v1/docs
just dev-web          # http://localhost:3000 (proxies /api and /internal to the API)
just dev-worker       # scoring worker (warms the models first, like the stack's)
just dev-shadow-worker  # shadow scoring's worker, one job at a time (ADR-0032)
just seed-demo        # optional demo data in "lab", scored by the running worker
```

`.env` names two database roles: `DATABASE_URL` is `intentguard_app`, what the API and the
workers connect as, and `OWNER_DATABASE_URL` is `intentguard_owner`, which owns the schema and runs
migrations and the tests (`.env.example` has both, with dev-only passwords). A database volume made
before slice 5.0 gets them with `just db-roles`, once (stop the stack first), and `just drop-test-db`
drops the suite's old test database, which the owner role cannot use; the dev loop stops at start, with
the lines to change, while `DATABASE_URL` still names the superuser. Passwords hold only letters,
digits and `. _ ~ -`. See [the runbook](docs/runbooks/database-roles.md).

The whole stack behind one origin (Caddy on http://localhost:8080; if that port
is taken on your machine, set `CADDY_PORT` in `.env`):

```bash
just up
just bootstrap-stack  # first owner, organization and reviewer inside the stack
just seed-demo-stack  # optional demo data, scored by the stack's worker
```

The demo data is six credit cards (HDFC Bank, Axis Bank, ICICI Bank, SBI Card),
36 customers and 42 invented calls covering every outcome, opt-outs and
follow-up calls included. The command waits up to two minutes for the worker
to score the calls and then prints the outcomes; rerunning it creates nothing
new. See [the demo data notes](apps/api/src/intentguard/cli/demo/README.md).

To start over from a clean database (end-to-end runs leave their own products,
customers and API keys behind), `just reset` deletes the local database, raw
objects and LocalStack state after asking (the model cache is kept); then run
`just up`, `just bootstrap-stack` and `just seed-demo-stack` again.

Sign in at http://localhost:8080/login (or your `CADDY_PORT`) with the bootstrapped owner. Accounts
are created by invitation only (Settings → Members); invitation and
verification emails land in Mailpit at http://localhost:8025.

The stack listens on this machine alone (`BIND_ADDRESS=0.0.0.0` in `.env` opens it to your
network). The same Compose file is what the test server runs, with its own variables: see
[the runbook](docs/runbooks/test-server.md).

Raw transcripts go to a local folder by default. To keep them in S3 the way a
deployment does, put your LocalStack Pro auth token in `.env`
(`LOCALSTACK_AUTH_TOKEN=`) and run on LocalStack
([ADR-0013](docs/adr/0013-localstack-pro-for-local-s3.md)):

```bash
just up-s3            # the whole stack, raw objects in a LocalStack S3 bucket
just localstack       # LocalStack alone on localhost:4566 for the host dev loop;
                      # then set OBJECT_STORAGE=s3 and the S3_* values from .env.example
```

The object storage tests run against it too:
`IG_TEST_S3_ENDPOINT=http://localhost:4566 just api-test --no-cov tests/integration/test_object_storage.py`
(`--no-cov` because one file alone cannot meet the suite's coverage gate).

## Everyday commands

| Command | What it does |
|---|---|
| `just api-test` / `just web-test` | pytest on a real Postgres / Vitest |
| `just api-lint` / `just web-lint` | ruff, mypy, import-linter, migration and deployment checks / Biome, tsc |
| `just gen-client` | export OpenAPI from the API and regenerate `packages/api-client` |
| `just web-e2e` | Playwright journeys against the dev server (`E2E_BASE_URL` targets another host); needs the bootstrapped owner and reviewer |
| `just ci` | everything CI runs |

## Layout

```
apps/api        Django + Ninja API, admin, worker, management commands
apps/web        Next.js 16 app (shadcn/ui, palette 2 theme, generated client)
packages/       api-client (generated TypeScript SDK)
datasets/       frozen synthetic benchmark (do not edit)
experiments/    research configs and results
infra/          Compose (plus overlays), Dockerfiles, Caddy, the test server's Terraform
docs/           plan, ADRs, reference material
```

## Standards

See [docs/plan/06-engineering-standards.md](docs/plan/06-engineering-standards.md)
and the ADRs in [docs/adr](docs/adr). Short version: tests first on Postgres,
80% coverage, generated API client only, migrations for every schema change,
no transcript text in logs, conventional commits.
