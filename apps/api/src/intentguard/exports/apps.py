from django.apps import AppConfig


class ExportsConfig(AppConfig):
    """Exports of decisions, customer status and contact attempts (ADR-0023); no models."""

    name = "intentguard.exports"
    label = "exports"
    verbose_name = "Exports"
