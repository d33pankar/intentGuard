from django.contrib import admin
from unfold.admin import ModelAdmin

from intentguard.datasets.models import (
    Adjudication,
    Annotation,
    AnnotationItem,
    AnnotationTask,
    Dataset,
    DatasetVersion,
    LabeledExample,
)


class _ReadOnly(ModelAdmin):
    """Rows only a service writes: nothing is added, changed or deleted here."""

    def has_add_permission(self, request):  # type: ignore[no-untyped-def]
        return False

    def has_change_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False

    def has_delete_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False


@admin.register(LabeledExample)
class LabeledExampleAdmin(_ReadOnly):
    """Read-only: examples are written by reviews and never edited (ADR-0019)."""

    list_display = (
        "communication",
        "label",
        "source",
        "annotator",
        "origin",
        "consent",
        "created_at",
    )
    list_filter = ("org", "label", "source", "origin", "consent")
    readonly_fields = [f.name for f in LabeledExample._meta.fields]


@admin.register(Dataset)
class DatasetAdmin(_ReadOnly):
    """Read-only: datasets are registered by `manage.py dataset_register` (ADR-0028)."""

    list_display = ("name", "task", "label_rule", "org", "created_at")
    list_filter = ("task",)
    search_fields = ("name",)
    readonly_fields = [f.name for f in Dataset._meta.fields]


@admin.register(DatasetVersion)
class DatasetVersionAdmin(_ReadOnly):
    """Read-only: a version is history, with its manifest and checksums (ADR-0028)."""

    list_display = (
        "dataset",
        "version",
        "source",
        "item_count",
        "provisional",
        "content_sha256",
        "created_at",
    )
    list_filter = ("source", "provisional")
    search_fields = ("dataset__name", "content_sha256", "source_path")
    readonly_fields = [f.name for f in DatasetVersion._meta.fields]


@admin.register(AnnotationTask)
class AnnotationTaskAdmin(_ReadOnly):
    """Read-only: tasks open, collect annotations and close through the services
    (ADR-0029)."""

    list_display = ("name", "org", "status", "label_rule", "created_at", "closed_at")
    list_filter = ("status", "org")
    search_fields = ("name",)
    readonly_fields = [f.name for f in AnnotationTask._meta.fields]


@admin.register(AnnotationItem)
class AnnotationItemAdmin(_ReadOnly):
    """Read-only: an item's state moves only through the services (ADR-0029)."""

    list_display = ("task", "position", "kind", "state", "communication", "window_id", "updated_at")
    list_filter = ("kind", "state")
    readonly_fields = [f.name for f in AnnotationItem._meta.fields]


@admin.register(Annotation)
class AnnotationAdmin(_ReadOnly):
    """Read-only: annotations are history (ADR-0029)."""

    list_display = ("item", "annotator", "annotator_role", "label", "created_at")
    list_filter = ("label", "annotator_role")
    readonly_fields = [f.name for f in Annotation._meta.fields]


@admin.register(Adjudication)
class AdjudicationAdmin(_ReadOnly):
    """Read-only: adjudications are history (ADR-0029)."""

    list_display = ("item", "adjudicator", "label", "created_at")
    list_filter = ("label",)
    readonly_fields = [f.name for f in Adjudication._meta.fields]
