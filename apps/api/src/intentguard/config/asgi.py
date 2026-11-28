"""ASGI entrypoint (uvicorn intentguard.config.asgi:application)."""

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "intentguard.config.settings.dev")

from intentguard.config.telemetry import setup_telemetry

setup_telemetry()

from django.core.asgi import get_asgi_application  # noqa: E402

application = get_asgi_application()
