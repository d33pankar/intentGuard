from typing import Any

from django.contrib import admin
from django.forms import ModelForm
from django.http import HttpRequest
from unfold.admin import ModelAdmin, TabularInline

from intentguard.catalog.models import Campaign, Policy, Product


def _pin(form: type[ModelForm[Any]], name: str, value: object) -> None:
    """Show a foreign key as a disabled field offering only its current value. Disabled,
    not read-only: the form still validates the unique constraints that include it
    (a duplicate code or name is a form error, not a 500 from the insert)."""
    field = form.base_fields[name]
    field.disabled = True
    field.queryset = field.queryset.filter(pk=value)  # type: ignore[attr-defined]


@admin.register(Product)
class ProductAdmin(ModelAdmin):
    """The organization cannot change and products are not added here: a product keeps
    its campaigns in its organization, and `create_product` gives it its Default campaign
    and that campaign's policy version 1."""

    list_display = ("name", "code", "org", "is_archived", "created_at")
    list_filter = ("org", "is_archived")
    search_fields = ("name", "code")

    def get_form(
        self, request: HttpRequest, obj: Product | None = None, change: bool = False, **kwargs: Any
    ) -> type[ModelForm[Product]]:
        form: type[ModelForm[Product]] = super().get_form(request, obj, change=change, **kwargs)
        if obj is not None:
            _pin(form, "org", obj.org_id)
        return form

    def has_add_permission(self, request):  # type: ignore[no-untyped-def]
        return False


class PolicyInline(TabularInline):
    """Read-only: policy versions are append-only (ADR-0008) and added through the API.
    `trg_policy_append_only` refuses any UPDATE, so no field may be editable here, the
    organization that `OrgScopedModel` adds included."""

    model = Policy
    extra = 0
    can_delete = False
    readonly_fields = (
        "version",
        "threshold",
        "review_low",
        "review_high",
        "cost_false_stop",
        "cost_false_continue",
        "cost_review",
        "fusion",
        "config",
        "note",
        "source_run_id",
        "created_by",
    )

    def has_add_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False

    def has_change_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False

    def has_delete_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False


@admin.register(Campaign)
class CampaignAdmin(ModelAdmin):
    """The organization and the product cannot change, and campaigns are not added
    here: a campaign keeps its policies, communications and decisions, and the product
    select listed every organization's products; `create_campaign` gives a campaign its
    policy version 1."""

    list_display = ("name", "product", "org", "status", "window_policy", "is_default", "created_at")
    list_filter = ("org", "status", "window_policy")
    search_fields = ("name", "product__name", "product__code")
    inlines = (PolicyInline,)

    def get_form(
        self, request: HttpRequest, obj: Campaign | None = None, change: bool = False, **kwargs: Any
    ) -> type[ModelForm[Campaign]]:
        form: type[ModelForm[Campaign]] = super().get_form(request, obj, change=change, **kwargs)
        if obj is not None:
            _pin(form, "org", obj.org_id)
            _pin(form, "product", obj.product_id)
            # Set at creation and never changed (ADR-0035; a trigger refuses it too).
            form.base_fields["window_policy"].disabled = True
        return form

    def has_add_permission(self, request):  # type: ignore[no-untyped-def]
        return False


@admin.register(Policy)
class PolicyAdmin(ModelAdmin):
    """Append-only: versions are created through the API, never edited here."""

    list_display = (
        "campaign",
        "version",
        "threshold",
        "review_low",
        "review_high",
        "fusion",
        "created_at",
    )
    list_filter = ("org",)
    readonly_fields = [f.name for f in Policy._meta.fields]

    def has_add_permission(self, request):  # type: ignore[no-untyped-def]
        return False

    def has_change_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False

    def has_delete_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False
