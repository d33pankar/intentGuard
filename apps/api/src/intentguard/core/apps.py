from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = "intentguard.core"
    label = "core"
    verbose_name = "Core"

    def ready(self) -> None:
        from intentguard.core.request_logging import connect_receivers
        from intentguard.core.tenancy import connect_layers

        connect_receivers()
        connect_layers()  # the tenancy scope follows every checkout and statement (ADR-0039)
