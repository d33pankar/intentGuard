from django.contrib import admin
from django.http import HttpRequest
from unfold.admin import ModelAdmin

from intentguard.audit.models import AuditEvent


@admin.register(AuditEvent)
class AuditEventAdmin(ModelAdmin):
    """Read-only: audit events are append-only (`trg_auditevent_append_only`) and written
    only by `audit.services.record`, in the transaction of the change they record."""

    list_display = ("created_at", "org", "action", "subject_type", "subject_label", "actor_display")
    list_filter = ("action", "actor_kind", "org")
    search_fields = ("action", "subject_label", "actor_display")
    readonly_fields = [field.name for field in AuditEvent._meta.fields]

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: AuditEvent | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: AuditEvent | None = None) -> bool:
        return False
