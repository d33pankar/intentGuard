# syntax=docker/dockerfile:1.7
# One image for the API, the worker and the management commands.
FROM python:3.14-slim-bookworm AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
COPY apps/api/pyproject.toml apps/api/README.md apps/api/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-workspace --package intentguard-api --extra ml
COPY apps/api apps/api
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --package intentguard-api --extra ml

FROM python:3.14-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    DJANGO_SETTINGS_MODULE=intentguard.config.settings.prod
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /data/objects /data/models \
    && chown -R app:app /data  # named volumes inherit this ownership on first use
WORKDIR /app/apps/api
COPY --from=builder --chown=app:app /app /app
# Static files for the admin and API docs (served by WhiteNoise under /internal/static/).
RUN DJANGO_SECRET_KEY=build-only-not-a-real-secret-0123456789abcdef0123 EMAIL_HOST=build.invalid \
    python manage.py collectstatic --no-input \
    && chown -R app:app /app/apps/api/staticfiles
USER app
EXPOSE 8000
# No access log: its request lines carry the query string, where a customer search sends
# a phone, email or name. django-structlog logs every request with its path alone.
# The database role is checked first (ADR-0038): a superuser or BYPASSRLS connection stops
# the container before it serves, and `exec` leaves uvicorn as PID 1 for SIGTERM.
CMD ["sh", "-c", "python manage.py check_database_role && exec uvicorn intentguard.config.asgi:application --host 0.0.0.0 --port 8000 --no-access-log --timeout-graceful-shutdown 5"]
