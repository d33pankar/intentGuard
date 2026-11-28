"""WSGI entrypoint (kept for tooling that expects it; ASGI is the default)."""

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "intentguard.config.settings.dev")

from django.core.wsgi import get_wsgi_application

application = get_wsgi_application()
