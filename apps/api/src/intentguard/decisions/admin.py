from django.contrib import admin
from unfold.admin import ModelAdmin, TabularInline

from intentguard.decisions.models import Decision, DecisionInput


class DecisionInputInline(TabularInline):
    model = DecisionInput
    extra = 0
    can_delete = False
    readonly_fields = ("assessment", "channel", "score_used", "weight_used", "availability")

    def has_add_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False


@admin.register(Decision)
class DecisionAdmin(ModelAdmin):
    """Append-only: decisions are produced by the worker, never edited here."""

    list_display = (
        "customer",
        "campaign",
        "window_id",
        "version",
        "status",
        "engine_resolution",
        "to_stop",
        "aggregate_score",
        "source",
        "created_at",
    )
    list_filter = ("org", "status", "engine_resolution", "source", "campaign")
    search_fields = ("customer__mid",)
    readonly_fields = [f.name for f in Decision._meta.fields]
    inlines = (DecisionInputInline,)

    def has_add_permission(self, request):  # type: ignore[no-untyped-def]
        return False

    def has_change_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False

    def has_delete_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False
