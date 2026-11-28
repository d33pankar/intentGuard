from pathlib import Path

import pytest
from huggingface_hub.errors import LocalEntryNotFoundError

from intentguard.scoring import artifacts


def test_fetch_uses_the_cache_before_the_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[bool] = []

    def fake_download(repo_id: str, name: str, **kwargs: object) -> str:
        local_only = bool(kwargs.get("local_files_only"))
        calls.append(local_only)
        if local_only and name == "missing.onnx":
            raise LocalEntryNotFoundError("not cached")
        return str(tmp_path / name)

    monkeypatch.setattr("huggingface_hub.hf_hub_download", fake_download)
    artifacts.configure(tmp_path)
    try:
        artifact = artifacts.HubArtifact("org/repo", "abc123", ("config.json", "missing.onnx"))
        paths = artifact.fetch()
    finally:
        artifacts.configure(None)
    assert paths == {
        "config.json": tmp_path / "config.json",
        "missing.onnx": tmp_path / "missing.onnx",
    }
    assert calls == [
        True,
        True,
        False,
    ]  # cached file: one local lookup; missing: local, then download


def test_cache_dir_prefers_configuration_over_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(artifacts.ENV_CACHE_DIR, str(tmp_path / "from-env"))
    artifacts.configure(None)
    assert artifacts.cache_dir() == tmp_path / "from-env"
    artifacts.configure(tmp_path / "configured")
    try:
        assert artifacts.cache_dir() == tmp_path / "configured"
        assert (tmp_path / "configured").is_dir()
    finally:
        artifacts.configure(None)
