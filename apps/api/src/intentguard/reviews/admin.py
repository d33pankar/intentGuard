from django.contrib import admin
from unfold.admin import ModelAdmin

from intentguard.reviews.models import Review, ReviewAssignment


class _ReadOnly(ModelAdmin):
    def has_add_permission(self, request):  # type: ignore[no-untyped-def]
        return False

    def has_change_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False

    def has_delete_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False


@admin.register(Review)
class ReviewAdmin(_ReadOnly):
    """Read-only: reviews are written by `reviews.services` and never edited (ADR-0019)."""

    list_display = ("kind", "verdict", "label", "reviewer", "decision", "created_at")
    list_filter = ("org", "kind", "verdict", "label")
    readonly_fields = [f.name for f in Review._meta.fields]


@admin.register(ReviewAssignment)
class ReviewAssignmentAdmin(_ReadOnly):
    """Read-only: assignments change only through the review endpoints, which audit them."""

    list_display = ("subject_kind", "customer", "campaign", "assignee", "created_at")
    list_filter = ("org", "subject_kind")
    readonly_fields = [f.name for f in ReviewAssignment._meta.fields]
