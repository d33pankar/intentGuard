from django.contrib import admin
from unfold.admin import ModelAdmin

from intentguard.experiments.models import ExperimentRun


@admin.register(ExperimentRun)
class ExperimentRunAdmin(ModelAdmin):
    """Read-only: runs are evidence, written by `manage.py run_experiment` and `eval`
    and never edited or deleted (ADR-0028)."""

    list_display = (
        "name",
        "model_version",
        "prompt_style",
        "split",
        "purpose",
        "accuracy",
        "commit",
        "created_at",
    )
    list_filter = ("kind", "purpose", "split", "model_name")
    search_fields = ("name", "model_version", "commit")
    readonly_fields = [f.name for f in ExperimentRun._meta.fields]

    def has_add_permission(self, request):  # type: ignore[no-untyped-def]
        return False

    def has_change_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False

    def has_delete_permission(self, request, obj=None):  # type: ignore[no-untyped-def]
        return False
