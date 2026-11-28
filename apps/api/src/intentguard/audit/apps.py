from django.apps import AppConfig


class AuditConfig(AppConfig):
    name = "intentguard.audit"
    label = "audit"
    verbose_name = "Audit trail"
