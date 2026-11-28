"""Paths the research commands take (ADR-0028). Datasets, configs and exports live in
the repository, and the commands run from `apps/api` as often as from the root, so a
relative path is read from the current folder when it exists there, and from the
repository root otherwise."""

from __future__ import annotations

from pathlib import Path

from django.conf import settings


def repo_root() -> Path:
    return Path(settings.REPO_ROOT)


def repo_path(value: str) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    here = Path.cwd() / path
    return here if here.exists() else repo_root() / path
