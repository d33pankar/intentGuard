from django.apps import AppConfig

# The purge receiver's id, by which a test may connect it again.
PURGE_RECEIVER = "intentguard.datasets.text_purged"


class DatasetsConfig(AppConfig):
    name = "intentguard.datasets"
    label = "datasets"
    verbose_name = "Labelled examples"

    def ready(self) -> None:
        """A purge of a communication's text makes its annotation items unavailable, in
        the purge's own transaction and a savepoint of the receiver's own (ADR-0029)."""
        from intentguard.communications.services import connect_purge_receiver
        from intentguard.datasets.services.annotation import on_text_purged

        connect_purge_receiver(on_text_purged, dispatch_uid=PURGE_RECEIVER)
