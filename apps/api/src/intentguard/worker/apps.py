from django.apps import AppConfig


class WorkerConfig(AppConfig):
    """Registered so Procrastinate discovers `intentguard.worker.tasks`."""

    name = "intentguard.worker"
    label = "worker"
    verbose_name = "Worker"
