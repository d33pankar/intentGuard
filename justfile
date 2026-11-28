# IntentGuard task runner. Install: brew install just

set shell := ["bash", "-euo", "pipefail", "-c"]

api_dir := "apps/api"
compose := "docker compose --env-file .env -f infra/compose.yaml"
# The same stack with raw objects in a LocalStack S3 bucket instead of the local volume (ADR-0013)
compose_s3 := compose + " -f infra/compose.localstack.yaml"
# The same stack with the LLM stub as its one allowed endpoint, as CI's e2e job runs it (ADR-0036)
compose_e2e := compose + " -f infra/compose.e2e.yaml"
# The same stack with Grafana beside it (slice 3.4); an overlay, since compose.yaml is also what the test server deploys
compose_observability := compose + " -f infra/compose.observability.yaml"

default:
    @just --list

# ---- local stack -----------------------------------------------------------

# A new volume gets the roles of ADR-0038 as it is created; an existing one needs `just db-roles` once.
# The image carries the role scripts (infra/docker/postgres.Dockerfile), so it is built first: a second or two when nothing changed.
# Start the database only (the usual dev loop runs api/web on the host)
db:
    {{compose}} up -d --build db

# intentguard_owner owns the schema (migrations, the tests), intentguard_app reads and writes rows (the api, the
# workers). Idempotent: run it once on a volume made before the roles existed (stop the stack first), and again to
# rotate a password in .env. It hands the schema's objects to the owner, grants the runtime role its privileges, and
# prints the .env lines. Extra arguments go to psql: `just db-roles intentguard -v set_passwords=off` leaves both
# passwords as they are.
# Make the two database roles in a running database, or bring it up to date (ADR-0038, docs/runbooks/database-roles.md)
db-roles database="intentguard" *flags:
    #!/usr/bin/env bash
    set -euo pipefail
    {{compose}} up -d --build --wait db  # the scripts are in the image: rebuilt when infra/postgres changed
    {{compose}} exec -T db psql -v ON_ERROR_STOP=1 --no-psqlrc {{flags}} -U intentguard -d {{database}} -f /etc/intentguard/postgres/roles.sql
    port="$(grep -E '^POSTGRES_PORT=' .env 2>/dev/null | cut -d= -f2 || true)"
    echo
    echo "Roles are in place in {{database}}. In .env (host dev loop and tests), with the passwords you set:"
    echo "  DATABASE_URL=postgresql://intentguard_app:<INTENTGUARD_APP_PASSWORD>@localhost:${port:-5432}/{{database}}"
    echo "  OWNER_DATABASE_URL=postgresql://intentguard_owner:<INTENTGUARD_OWNER_PASSWORD>@localhost:${port:-5432}/{{database}}"
    echo "  INTENTGUARD_OWNER_PASSWORD=<owner password>   INTENTGUARD_APP_PASSWORD=<app password>"
    echo "(.env.example has the dev-only values. A password holds only letters, digits and . _ ~ - : it goes into a URL as written.)"

# Drop a database as the superuser: the suite's own (test_intentguard, or another name) when an earlier run made it as another role and intentguard_owner can neither use nor drop it
drop-test-db name="test_intentguard":
    {{compose}} exec -T db dropdb -U intentguard --if-exists {{name}}

# Build and start everything behind Caddy on http://localhost:8080 (CADDY_PORT in .env changes it; BIND_ADDRESS=0.0.0.0 opens it beyond this machine)
up:
    {{compose}} up -d --build

# Build and start everything with the LLM stub (the e2e overlay's test-only credentials key)
up-e2e:
    {{compose_e2e}} up -d --build --wait

# grafana/otel-lgtm is about 2.5 GB on disk.
# Same as `up`, with traces and worker metrics in Grafana on http://localhost:3100 (IntentGuard jobs)
up-observability:
    OTEL_ENABLED=true {{compose_observability}} up -d --build

# Each experiment writes experiments/h4/local/results/<time>-<name>.json; see its README.
# Run the H4 local baseline (slice 3.4) against the running stack
h4-local records="1000":
    #!/usr/bin/env bash
    set -euo pipefail
    port="$(grep -E '^CADDY_PORT=' .env 2>/dev/null | cut -d= -f2 || true)"
    export CADDY_PORT="${CADDY_PORT:-${port:-8080}}"
    harness() { uv run --project {{api_dir}} python experiments/h4/local/harness.py "$@"; }
    harness batch --records {{records}}
    harness batch --records 100 --model zeroshot
    harness batch --records 100 --model zeroshot --worker-cpus 4  # 06's budget names 4 vCPU
    harness reads --rate 50 --seconds 60
    harness recovery --records {{records}}
    harness db-restart --records {{records}}
    harness dashboard --runs 10

# Same as `up`, with raw objects in a LocalStack S3 bucket (needs LOCALSTACK_AUTH_TOKEN)
up-s3: _localstack-token
    {{compose_s3}} up -d --build

# LocalStack alone on localhost:4566, for the host dev loop in S3 mode (see .env.example)
localstack: _localstack-token
    {{compose_s3}} up -d --wait localstack

# Stop everything, the overlays' services too (the LLM stub, LocalStack, Grafana)
down:
    {{compose_s3}} down --remove-orphans

# Delete local data (database, raw objects, LocalStack state); keeps the model cache. Then: up, bootstrap-stack, seed-demo-stack
[confirm("Delete the local database, raw objects and LocalStack data? (y/N)")]
reset:
    {{compose_s3}} down --remove-orphans
    docker volume rm -f intentguard_pgdata intentguard_objects intentguard_localstackdata
    @echo "Local data deleted. Next: just up (or just up-s3), just bootstrap-stack, just seed-demo-stack"

logs service="":
    {{compose_s3}} logs -f {{service}}

# Ask Compose whether a token resolves (shell or .env, with its own precedence); fail early and clearly
_localstack-token:
    @{{compose_s3}} config --format json | uv run --no-project python -c 'import json, sys; env = json.load(sys.stdin)["services"]["localstack"]["environment"]; sys.exit(0 if env.get("LOCALSTACK_AUTH_TOKEN") else 1)' || { echo "LOCALSTACK_AUTH_TOKEN is not set: add your LocalStack auth token to .env (localstack auth show-token prints it)" >&2; exit 1; }

# ---- api -------------------------------------------------------------------

install:
    uv sync --all-packages --all-extras
    npm ci

# As the schema owner (ADR-0038): OWNER_DATABASE_URL from .env. The runtime role cannot change the schema.
migrate:
    cd {{api_dir}} && DATABASE_ROLE=owner uv run manage.py migrate

makemigrations *args:
    cd {{api_dir}} && uv run manage.py makemigrations {{args}}

# The API with reload, without uvicorn's access log (its lines carry the query string);
# open event streams get 5 seconds when it stops. The role check runs first (ADR-0038): a
# DATABASE_URL naming a superuser stops it, with the lines to change.
dev-api:
    cd {{api_dir}} && uv run manage.py check_database_role && uv run uvicorn intentguard.config.asgi:application --reload --port 8000 --no-access-log --timeout-graceful-shutdown 5

# The scoring worker on every queue but `shadow` (it runs the role check first: ADR-0038), models warmed first like the stack's
# (WORKER_WARM_SCORERS picks which); unbuffered like the image, so the warm-up lines show up
# as they happen. Shadow jobs need `just dev-shadow-worker` beside it.
dev-worker:
    cd {{api_dir}} && PYTHONUNBUFFERED=1 uv run manage.py scoring_worker

# Shadow scoring's worker (ADR-0032), one job at a time, as the stack's `shadow-worker`
dev-shadow-worker:
    cd {{api_dir}} && PYTHONUNBUFFERED=1 WORKER_WARM_SCORERS=baseline uv run manage.py scoring_worker --queues shadow --concurrency 1

# Run remote (LLM) model versions' scoring and shadow jobs (ADR-0036): the only worker that calls a provider
dev-llm-worker:
    cd {{api_dir}} && PYTHONUNBUFFERED=1 WORKER_WARM_SCORERS=baseline WORKER_SHUTDOWN_TIMEOUT=120 uv run manage.py scoring_worker --queues llm --concurrency 4

superuser:
    cd {{api_dir}} && uv run manage.py createsuperuser

# First-run setup against the host API: a verified owner and an organization (idempotent)
bootstrap email="e2e@intentguard.local" password="e2e-password-change-me" org="IntentGuard Lab" slug="lab" reviewer="e2e-reviewer@intentguard.local" reviewer_password="e2e-reviewer-password-1":
    cd {{api_dir}} && uv run manage.py bootstrap --email {{email}} --password {{password}} --org-name "{{org}}" --org-slug {{slug}} --reviewer-email {{reviewer}} --reviewer-password {{reviewer_password}}

# Same, inside the Compose stack
bootstrap-stack email="e2e@intentguard.local" password="e2e-password-change-me" org="IntentGuard Lab" slug="lab" reviewer="e2e-reviewer@intentguard.local" reviewer_password="e2e-reviewer-password-1":
    {{compose}} exec -T api python manage.py bootstrap --email {{email}} --password {{password}} --org-name "{{org}}" --org-slug {{slug}} --reviewer-email {{reviewer}} --reviewer-password {{reviewer_password}}

# Demo credit cards (HDFC, Axis, ICICI, SBI), customers and calls in an organization, and the demo's candidate model with its val run, then wait for the worker (idempotent)
seed-demo org="lab":
    cd {{api_dir}} && uv run manage.py seed_demo --org-slug {{org}} --candidate

# Same, inside the Compose stack, whose worker scores the calls
seed-demo-stack org="lab":
    {{compose}} exec -T api python manage.py seed_demo --org-slug {{org}} --candidate

# Register an organization's candidate model version from a bundle zip on the host, inside the Compose stack (ADR-0030); extra args go to model_import (--run <id>, --label <text>)
# The values reach the script as positional arguments, never pasted into its text.
[positional-arguments]
model-import-stack bundle org name version *args:
    #!/usr/bin/env bash
    set -euo pipefail
    bundle="$1"; org="$2"; name="$3"; version="$4"; shift 4
    target="/tmp/model-import-$(date +%s)-$$.zip"
    {{compose}} exec -T api sh -c 'cat > "$1"' sh "$target" < "$bundle"
    trap '{{compose}} exec -T api rm -f "$target"' EXIT
    {{compose}} exec -T api python manage.py model_import "$target" --org "$org" --name "$name" --version "$version" "$@"

# The first run installs the `train` group (torch, transformers, onnx): check `df -h /` first (about 1 GB).
# Train a model from a train config (ADR-0031): --probe, --register --org <slug>, --download, --allow-dirty
train config *args:
    cd {{api_dir}} && uv run --group train manage.py train {{config}} {{args}}

# Every committed test config again as a reproduction (EC1): one line per run, matched or what differs, non-zero on a difference. Needs a clean tree and the runs restored in order (experiments/README.md); refuses a first look; exports only with --export
reproduce *args:
    cd {{api_dir}} && uv run manage.py reproduce {{args}}

api-test *args:
    cd {{api_dir}} && uv run pytest {{args}}

api-lint:
    cd {{api_dir}} && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run lint-imports
    cd {{api_dir}} && uv run manage.py makemigrations --check --dry-run
    cd {{api_dir}} && DJANGO_SETTINGS_MODULE=intentguard.config.settings.prod DJANGO_SECRET_KEY=ci-only-secret-key-for-deployment-checks-0123456789 EMAIL_HOST=smtp.example.invalid uv run manage.py check --deploy

api-format:
    cd {{api_dir}} && uv run ruff format . && uv run ruff check --fix .

# ---- web -------------------------------------------------------------------

dev-web:
    npm run dev -w web

web-lint:
    npm run lint -w web
    npm run typecheck -w web

web-test:
    npm run test -w web

web-e2e:
    npm run e2e -w web

# ---- contract --------------------------------------------------------------

# Export OpenAPI from the API and regenerate the TypeScript client
gen-client:
    cd {{api_dir}} && uv run manage.py export_openapi --out ../../packages/api-client/openapi.json --auth-out ../../packages/api-client/openapi-auth.json
    npm run generate -w @intentguard/api-client

# Fail if the committed client is stale
gen-client-check: gen-client
    git diff --exit-code -- packages/api-client

# ---- everything ------------------------------------------------------------

ci: api-lint api-test web-lint web-test gen-client-check

# ---- the Hetzner test server (infra/terraform, ADR-0040) ----------------------
# infra/terraform/.env holds HCLOUD_TOKEN. The state is in S3, so first: aws sso login --profile personal

tf_dir := "infra/terraform/hetzner/test"
tf_env := "infra/terraform/.env"

# Download the providers and connect to the S3 state
tf-init: (_tf "init")

# What apply would change; writes the plan to tfplan, which tf-apply then applies
tf-plan: (_tf "plan -out=tfplan")

# Apply exactly the plan tf-plan wrote (this creates or changes billable resources)
tf-apply: (_tf "apply tfplan")
    rm -f {{tf_dir}}/tfplan

# The server's address and login command
tf-output: (_tf "output")

# Format and validate the Terraform with no backend and no credentials (what CI runs)
tf-check:
    terraform -chdir=infra/terraform fmt -check -recursive -diff
    terraform -chdir={{tf_dir}} init -backend=false -input=false > /dev/null
    terraform -chdir={{tf_dir}} validate -no-color

# Refresh the provider lock file for the laptop and CI
tf-lock:
    terraform -chdir={{tf_dir}} providers lock -platform=darwin_arm64 -platform=linux_amd64

_tf args:
    @test -f {{tf_env}} || { echo "copy infra/terraform/.env.example to {{tf_env}} and set HCLOUD_TOKEN"; exit 1; }
    set -a; source {{tf_env}}; set +a; test -n "${HCLOUD_TOKEN:-}" || { echo "HCLOUD_TOKEN is empty in {{tf_env}}"; exit 1; }; terraform -chdir={{tf_dir}} {{args}}
