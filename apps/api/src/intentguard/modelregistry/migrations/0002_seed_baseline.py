"""Register the baseline scorer so a fresh deployment can score after `migrate`.
`manage.py sync_models` keeps the table in step with later builds."""

from typing import Any

from django.db import migrations

BASELINE = {
    "name": "baseline",
    "version": "baseline-tfidf-lr-v1",
    "kind": "sklearn",
    "label": "Baseline (TF-IDF)",
    "description": (
        "Fast deterministic TF-IDF + logistic regression on 22 synthetic lines. "
        "Best for quick scoring; struggles with polite deflection."
    ),
    "prompt_styles": [],
    "default_prompt_style": "",
    "status": "active",
    "is_default": True,
}


def forwards(apps: Any, schema_editor: Any) -> None:
    ModelVersion = apps.get_model("modelregistry", "ModelVersion")
    ModelVersion.objects.get_or_create(
        name=BASELINE["name"], version=BASELINE["version"], defaults=BASELINE
    )


def backwards(apps: Any, schema_editor: Any) -> None:
    ModelVersion = apps.get_model("modelregistry", "ModelVersion")
    ModelVersion.objects.filter(name=BASELINE["name"], version=BASELINE["version"]).delete()


class Migration(migrations.Migration):
    dependencies = [("modelregistry", "0001_initial")]

    operations = [migrations.RunPython(forwards, backwards)]
