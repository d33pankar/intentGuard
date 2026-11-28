"""Model versions and their promotions, read-only (ADR-0030): a status changes only with
its promotion row, which the services write (the API's promotions and demotions,
`manage.py model_status`), never an admin edit, which would bypass the database's
check and the audit trail. Versions are registered from the command line."""

from __future__ import annotations

from django.contrib import admin
from django.http import HttpRequest
from unfold.admin import ModelAdmin

from intentguard.modelregistry.models import ModelPromotion, ModelVersion


class _ReadOnly(ModelAdmin):
    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object | None = None) -> bool:
        return False


@admin.register(ModelVersion)
class ModelVersionAdmin(_ReadOnly):
    list_display = ("version", "name", "family", "org", "status", "is_default", "created_at")
    list_filter = ("family", "status", "is_default")
    search_fields = ("name", "version", "label")
    readonly_fields = (
        "org",
        "name",
        "version",
        "kind",
        "family",
        "status",
        "is_default",
        "prompt_styles",
        "default_prompt_style",
        "artifact_uri",
        "artifact_sha256",
        "artifact_size",
        "base_model",
        "created_by",
    )


@admin.register(ModelPromotion)
class ModelPromotionAdmin(_ReadOnly):
    list_display = ("model_version", "action", "from_status", "to_status", "actor", "created_at")
    list_filter = ("action",)
    readonly_fields = ("model_version", "org", "action", "from_status", "to_status", "actor")
