from __future__ import annotations

from typing import Any

from django.contrib import admin
from django.forms import ModelForm
from django.http import HttpRequest
from unfold.admin import ModelAdmin, TabularInline

from intentguard.orgs.models import ApiKey, Invitation, Membership, Organization


class MembershipInline(TabularInline):
    """Read-only: memberships change only through `orgs.services`. `change_member_role`
    and `remove_member` count the owners under the organization's row lock, and
    `accept_invitation` creates memberships. An editable inline posted every member's
    role as the page had loaded it, so saving the organization undid a role change made
    through the API meanwhile."""

    model = Membership
    extra = 0
    can_delete = False
    fields = ("user", "role", "created_at")
    readonly_fields = fields

    def has_add_permission(self, request: HttpRequest, obj: Organization | None = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Organization | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Organization | None = None) -> bool:
        return False


@admin.register(Organization)
class OrganizationAdmin(ModelAdmin):
    list_display = ("name", "slug", "created_at")
    search_fields = ("name", "slug")
    # The review settings are changed through `orgs_update`, which audits them, and
    # every labelled example snapshots `data_origin` and `training_consent` (ADR-0019).
    readonly_fields = ("mid_sequence", "review_sla_hours", "training_consent", "data_origin")
    inlines = (MembershipInline,)

    def get_form(
        self,
        request: HttpRequest,
        obj: Organization | None = None,
        change: bool = False,
        **kwargs: Any,
    ) -> type[ModelForm[Organization]]:
        """An existing organization's form posts each field's value as the page loaded it
        (`show_hidden_initial`), so `changed_data` names only what staff edited. Compared
        with the row as read again at save time, a field the organization's owner changed
        through the API after the page loaded counted as changed, and saving wrote the old
        value back (a cleared retention window, a region reverted)."""
        form: type[ModelForm[Organization]] = super().get_form(
            request, obj, change=change, **kwargs
        )
        if obj is not None:
            for form_field in form.base_fields.values():
                form_field.show_hidden_initial = True
        return form

    def save_model(
        self, request: HttpRequest, obj: Organization, form: ModelForm[Organization], change: bool
    ) -> None:
        """Saves only the fields staff changed on the page, and nothing when they changed
        none. `mid_sequence` belongs to `customers.services.allocate_mid`: it is read-only
        here and never written from this request's copy of the row, which a MID allocated
        after the read leaves stale. Saving every column moved the counter back, and each
        new customer of the organization then failed on `uniq_customer_org_mid`."""
        if form.changed_data:
            obj.save(update_fields=[*form.changed_data, "updated_at"])

    def has_add_permission(self, request: HttpRequest) -> bool:
        """`create_organization` writes the owner's membership and the `org.created` event
        with the organization; one added here would have no owner."""
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Organization | None = None) -> bool:
        """An organization's audit events keep it (PROTECT, ADR-0016): offboarding is a
        maintenance procedure (Phase 5), not an admin action."""
        return False


@admin.register(Membership)
class MembershipAdmin(ModelAdmin):
    """Read-only, like the organization's membership inline: `create_organization` and
    `accept_invitation` create memberships, and roles change and members leave through
    `change_member_role` and `remove_member`, which count the owners under the
    organization's row lock."""

    list_display = ("user", "org", "role", "created_at")
    list_filter = ("role",)
    search_fields = ("user__email", "org__name")

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Membership | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Membership | None = None) -> bool:
        return False


@admin.register(Invitation)
class InvitationAdmin(ModelAdmin):
    """Whom an invitation admits, to which organization and with which role, is read-only:
    `invite_member` checks them (only an owner invites an owner)."""

    list_display = ("email", "org", "role", "invited_by", "expires_at", "accepted_at", "revoked_at")
    list_filter = ("role", "org")
    search_fields = ("email", "org__name")
    readonly_fields = (
        "org",
        "email",
        "role",
        "expires_at",
        "token_hash",
        "accepted_at",
        "accepted_by",
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        """`invite_member` creates invitations, with the token whose hash this row keeps."""
        return False


@admin.register(ApiKey)
class ApiKeyAdmin(ModelAdmin):
    """A key's organization and scopes are read-only: `issue_api_key` limits scopes to
    `KEY_ALLOWED_PERMISSIONS`, and a key moved to another organization would act there."""

    list_display = ("name", "org", "prefix", "created_by", "last_used_at", "revoked_at")
    list_filter = ("org",)
    search_fields = ("name", "prefix", "org__name")
    readonly_fields = ("org", "scopes", "prefix", "key_hash", "last_used_at")

    def has_add_permission(self, request: HttpRequest) -> bool:
        """`issue_api_key` creates keys, with the secret whose hash this row keeps."""
        return False
