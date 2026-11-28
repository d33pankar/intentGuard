import json
from io import StringIO
from pathlib import Path

from django.core.management import call_command


def test_export_openapi_writes_a_file(tmp_path: Path) -> None:
    out = tmp_path / "nested" / "openapi.json"
    call_command("export_openapi", out=out, stdout=StringIO())
    doc = json.loads(out.read_text())
    assert doc["info"]["title"] == "IntentGuard API"
    assert "/api/v1/health" in doc["paths"]
    assert doc["paths"]["/api/v1/health"]["get"]["operationId"] == "system_health"


def test_export_openapi_prints_to_stdout() -> None:
    buf = StringIO()
    call_command("export_openapi", stdout=buf)
    assert '"openapi"' in buf.getvalue()


def test_auth_spec_export_is_deterministic(tmp_path: Path) -> None:
    first, second = tmp_path / "a.json", tmp_path / "b.json"
    call_command("export_openapi", out=tmp_path / "v1.json", auth_out=first, stdout=StringIO())
    call_command("export_openapi", out=tmp_path / "v1.json", auth_out=second, stdout=StringIO())
    assert first.read_text() == second.read_text()
    doc = json.loads(first.read_text())
    assert "/api/auth/browser/v1/auth/login" in doc["paths"]
    assert not _has_key(doc, "example")


def _has_key(node: object, key: str) -> bool:
    if isinstance(node, dict):
        return key in node or any(_has_key(v, key) for v in node.values())
    if isinstance(node, list):
        return any(_has_key(v, key) for v in node)
    return False
