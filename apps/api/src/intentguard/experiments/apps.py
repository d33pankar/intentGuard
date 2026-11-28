from django.apps import AppConfig


class ExperimentsConfig(AppConfig):
    name = "intentguard.experiments"
    label = "experiments"
    verbose_name = "Experiments"

    def ready(self) -> None:
        """A promotion needs a recorded run that evaluated the model version (ADR-0030),
        a calibration the recorded run that fitted it (ADR-0031), and a policy version
        that names a run that run's choice (ADR-0033); the registry and the catalogue sit
        below this slice, so this slice hands them the readers."""
        from intentguard.catalog.services import connect_source_run_reader
        from intentguard.experiments.selectors import evaluations_of, fitting_run, source_run
        from intentguard.modelregistry.services import (
            connect_evidence_reader,
            connect_run_reader,
        )

        connect_evidence_reader(evaluations_of)
        connect_run_reader(fitting_run)
        connect_source_run_reader(source_run)
