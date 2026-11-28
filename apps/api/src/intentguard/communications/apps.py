from django.apps import AppConfig


class CommunicationsConfig(AppConfig):
    name = "intentguard.communications"
    label = "communications"
    verbose_name = "Communications"

    def ready(self) -> None:
        """An `llm` model version's scorer calls its provider through this slice's call
        path, the one way out (ADR-0036): the registry sits below this slice, so this
        slice hands it the builder."""
        from intentguard.communications.services.llm import scorer_for_version
        from intentguard.modelregistry.services import connect_remote_scorer

        connect_remote_scorer(scorer_for_version)
