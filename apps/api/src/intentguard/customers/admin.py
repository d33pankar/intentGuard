from django.contrib import admin
from unfold.admin import ModelAdmin, TabularInline

from intentguard.customers.models import (
    Customer,
    CustomerIdentifier,
    CustomerMerge,
    IdentityConflict,
)


class IdentifierInline(TabularInline):
    """Read-only: identifiers change only through `customers.services`, which normalize
    phones to E.164 against the organization's region, refuse a value another customer
    holds and keep each kind's positions within the five slots."""

    model = CustomerIdentifier
    extra = 0
    can_delete = False
    fields = ("kind", "value_raw", "value_normalized", "position")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False

    def has_change_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False

    def has_delete_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False


@admin.register(Customer)
class CustomerAdmin(ModelAdmin):
    """The MID, the organization and the merge columns are read-only, and customers
    are not added here: `allocate_mid` hands out MIDs, identity resolution creates
    customers (from a phone read against the organization's region, or an email), a
    changed organization would move a customer away from its identifiers,
    communications and decisions, and a merge is the 2.6 service's (ADR-0017)."""

    list_display = ("mid", "full_name", "org", "merged_into", "created_at")
    list_filter = ("org",)
    search_fields = ("mid", "full_name", "identifiers__value_normalized")
    readonly_fields = ("org", "mid", "merged_into", "merged_at")
    inlines = (IdentifierInline,)

    def has_add_permission(self, request):  # type: ignore[no-untyped-def]
        return False


@admin.register(IdentityConflict)
class IdentityConflictAdmin(ModelAdmin):
    """Read-only: a conflict records what was submitted and refused; reviewers resolve
    them through the queue (`reviews_create`, kind `conflict`), never here."""

    list_display = ("id", "org", "status", "created_at", "resolved_at")
    list_filter = ("org", "status")
    readonly_fields = [*(f.name for f in IdentityConflict._meta.fields), "candidate_customers"]

    def has_add_permission(self, request):  # type: ignore[no-untyped-def]
        return False

    def has_change_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False

    def has_delete_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False


@admin.register(CustomerMerge)
class CustomerMergeAdmin(ModelAdmin):
    """Read-only: a merge record is history (a trigger refuses updates and deletes), and
    merges happen through `customers.services.merge_customers`, never by hand."""

    list_display = ("id", "org", "survivor", "merged", "actor", "created_at")
    list_filter = ("org",)
    readonly_fields = [f.name for f in CustomerMerge._meta.fields]

    def has_add_permission(self, request):  # type: ignore[no-untyped-def]
        return False

    def has_change_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False

    def has_delete_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False
