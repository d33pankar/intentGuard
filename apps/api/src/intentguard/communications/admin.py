from django.contrib import admin
from unfold.admin import ModelAdmin

from intentguard.communications.models import Assessment, Batch, BatchRecord, Communication


@admin.register(Communication)
class CommunicationAdmin(ModelAdmin):
    list_display = (
        "id",
        "org",
        "customer",
        "campaign",
        "channel",
        "status",
        "event_time",
        "created_at",
    )
    list_filter = ("org", "status", "channel", "source")
    search_fields = ("customer__mid", "interaction_ref", "idempotency_key")
    readonly_fields = [f.name for f in Communication._meta.fields if f.name != "metadata"]
    date_hierarchy = "created_at"


@admin.register(Assessment)
class AssessmentAdmin(ModelAdmin):
    """Append-only: rows are written by the worker, never edited here."""

    list_display = ("id", "communication", "model_version", "label", "score", "guard", "created_at")
    list_filter = ("org", "label", "guard", "model_version")
    readonly_fields = [f.name for f in Assessment._meta.fields]

    def has_add_permission(self, request):  # type: ignore[no-untyped-def]
        return False

    def has_change_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False

    def has_delete_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False


@admin.register(Batch)
class BatchAdmin(ModelAdmin):
    """Batches are written by their services and jobs (ADR-0025); support reads them."""

    list_display = ("id", "org", "source", "format", "status", "record_count", "created_at")
    list_filter = ("org", "status", "source", "format")
    readonly_fields = [f.name for f in Batch._meta.fields]
    date_hierarchy = "created_at"

    def has_add_permission(self, request):  # type: ignore[no-untyped-def]
        return False

    def has_change_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False

    def has_delete_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False


@admin.register(BatchRecord)
class BatchRecordAdmin(ModelAdmin):
    """A record's outcome is its job's to write; the staged text is not shown here."""

    list_display = ("id", "batch", "position", "outcome", "error_code", "finished_at")
    list_filter = ("org", "outcome")
    search_fields = ("batch__id",)
    exclude = ("payload",)
    readonly_fields = [f.name for f in BatchRecord._meta.fields if f.name != "payload"]

    def has_add_permission(self, request):  # type: ignore[no-untyped-def]
        return False

    def has_change_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False

    def has_delete_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False
