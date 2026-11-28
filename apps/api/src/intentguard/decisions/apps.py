from django.apps import AppConfig


class DecisionsConfig(AppConfig):
    name = "intentguard.decisions"
    label = "decisions"
    verbose_name = "Decisions"

    def ready(self) -> None:
        """A merge fuses the merge group's windowed decisions again in its own
        transaction (ADR-0035); the customers slice sits below this one, so this slice
        hands it the receiver."""
        from intentguard.customers.services import connect_merge_receiver
        from intentguard.decisions.services import fuse_again_after_merge

        connect_merge_receiver(fuse_again_after_merge)
