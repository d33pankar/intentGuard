"""Model artifacts pinned by repository and commit, cached on local disk.

A commit hash makes a download reproducible by construction; once the files
are in the cache directory no network is needed (the worker's Compose volume
and the developer's `var/models` directory both work that way).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ENV_CACHE_DIR = "IG_MODEL_CACHE_DIR"
DEFAULT_CACHE_DIR = Path.home() / ".cache" / "intentguard" / "models"

_cache_dir: Path | None = None


def configure(cache_dir: Path | str | None) -> None:
    """Set the cache directory explicitly (the Django settings do this)."""
    global _cache_dir  # noqa: PLW0603 - process-wide configuration set once at start-up
    _cache_dir = Path(cache_dir) if cache_dir else None


def cache_dir() -> Path:
    configured = _cache_dir or Path(os.environ.get(ENV_CACHE_DIR) or DEFAULT_CACHE_DIR)
    configured.mkdir(parents=True, exist_ok=True)
    return configured


@dataclass(frozen=True, slots=True)
class HubArtifact:
    """Files of one Hugging Face Hub repository at one commit."""

    repo_id: str
    revision: str
    files: tuple[str, ...]

    def cached(self) -> bool:
        """Whether every file is in the cache, so that loading downloads nothing."""
        from huggingface_hub import try_to_load_from_cache

        root = str(cache_dir())
        return all(
            isinstance(
                try_to_load_from_cache(self.repo_id, name, cache_dir=root, revision=self.revision),
                str,
            )
            for name in self.files
        )

    def fetch(self) -> dict[str, Path]:
        """Local paths of every file, downloading what the cache lacks."""
        # Lazy import: only the worker and the benchmark command need the Hub client.
        from huggingface_hub import hf_hub_download
        from huggingface_hub.errors import LocalEntryNotFoundError

        root = str(cache_dir())
        paths: dict[str, Path] = {}
        for name in self.files:
            try:  # cache first: a pinned commit never changes, so no network when present
                local = hf_hub_download(
                    self.repo_id,
                    name,
                    revision=self.revision,
                    cache_dir=root,
                    local_files_only=True,
                )
            except LocalEntryNotFoundError:
                local = hf_hub_download(self.repo_id, name, revision=self.revision, cache_dir=root)
            paths[name] = Path(local)
        return paths
