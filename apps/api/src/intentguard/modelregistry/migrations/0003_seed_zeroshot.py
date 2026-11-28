"""Register the zero-shot NLI scorer (ONNX). Not the default: the baseline stays
the reference until the benchmark says otherwise."""

from typing import Any

from django.db import migrations

ZEROSHOT = {
    "name": "zeroshot",
    "version": "zeroshot-deberta-v3-base-mnli-fever-anli-onnx-v1",
    "kind": "onnx",
    "label": "Zero-shot NLI (DeBERTa-v3, ONNX)",
    "description": (
        "NLI zero-shot classification with a selectable hypothesis prompt. Smarter on "
        "polite deflection; slower, and the worker downloads about 740 MB on first use."
    ),
    "prompt_styles": ["direct", "literal", "role"],
    "default_prompt_style": "direct",
    "status": "active",
    "is_default": False,
}


def forwards(apps: Any, schema_editor: Any) -> None:
    ModelVersion = apps.get_model("modelregistry", "ModelVersion")
    ModelVersion.objects.get_or_create(
        name=ZEROSHOT["name"], version=ZEROSHOT["version"], defaults=ZEROSHOT
    )


def backwards(apps: Any, schema_editor: Any) -> None:
    ModelVersion = apps.get_model("modelregistry", "ModelVersion")
    ModelVersion.objects.filter(name=ZEROSHOT["name"], version=ZEROSHOT["version"]).delete()


class Migration(migrations.Migration):
    dependencies = [("modelregistry", "0002_seed_baseline")]

    operations = [migrations.RunPython(forwards, backwards)]
