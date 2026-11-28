from django.contrib import admin
from unfold.admin import ModelAdmin

from intentguard.contacts.models import ContactAttempt


@admin.register(ContactAttempt)
class ContactAttemptAdmin(ModelAdmin):
    """Read-only: attempts are history (a trigger refuses updates and deletes), and
    they arrive through the API or a file import, never by hand."""

    list_display = ("event_id", "org", "customer", "campaign", "channel", "outcome", "occurred_at")
    list_filter = ("org", "channel", "outcome", "source")
    search_fields = ("event_id", "customer__mid")
    readonly_fields = [f.name for f in ContactAttempt._meta.fields]

    def has_add_permission(self, request):  # type: ignore[no-untyped-def]
        return False

    def has_change_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False

    def has_delete_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False
