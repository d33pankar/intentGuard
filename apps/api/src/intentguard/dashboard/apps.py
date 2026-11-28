from django.apps import AppConfig


class DashboardConfig(AppConfig):
    """Read-only aggregates over decisions and communications; no models of its own."""

    name = "intentguard.dashboard"
    label = "dashboard"
    verbose_name = "Dashboard"
