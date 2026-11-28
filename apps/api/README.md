# intentguard-api

Django 6.1 + Django Ninja backend for IntentGuard: the `/api/v1` API, the
internal admin, the Procrastinate worker and the management commands.

```bash
uv sync --all-packages --all-extras   # from the repo root, as just install (the ml extra runs the zero-shot scorer)
cd apps/api
uv run manage.py migrate
uv run manage.py createsuperuser
uv run uvicorn intentguard.config.asgi:application --reload --no-access-log   # as just dev-api: the access log prints query strings
uv run manage.py scoring_worker       # warms the scorers, then runs the Procrastinate worker
uv run manage.py sync_models          # registers the scorers of this build (migrate seeds the baseline)
uv run manage.py eval --split val --models baseline,zeroshot --styles direct,literal,role   # train or val only
uv run manage.py run_experiment experiments/benchmark/phase1-parity.toml --final   # the test split, by config (ADR-0028)
uv run manage.py model_import bundle.zip --org lab --name acme-tfidf --version v1   # an organization's candidate model (ADR-0030)
uv run manage.py model_status disable --name zeroshot --reason "Not used here for now"   # an operator's disable or enable, as the system
uv run pytest
```

Layout: `src/intentguard/config` (settings, ASGI, URLs, logging, telemetry),
`domain` and `scoring` (framework-free), `core` (shared models, envelope,
errors, auth classes, system endpoints), one Django app per vertical slice
(`accounts`, `orgs`, ...), `api` (the NinjaAPI instance), `worker`.
