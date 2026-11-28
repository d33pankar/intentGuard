"""Where a run ran (ADR-0028): the commit and whether the tree had changes, and the
environment that can move a number.

A run's exports (`experiments/<name>/results/<run id>.json`) are its outputs, never
its inputs, so they alone do not make a tree dirty: a final run may follow the
export of its val run before that export is committed. A clean status says nothing
of ignored files, so the inputs themselves (a config, a dataset's files) are also
checked to be tracked and equal to HEAD (`uncommitted`). Every git call runs without
the caller's `GIT_*` variables, which could point it at another repository. The
machine is described by its platform and CPU, never by its host name.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path, PurePosixPath

# The packages whose versions can move a number, as installed: the numeric stack, the
# model runtimes and the hub client that fetches pinned weights.
NUMBER_PACKAGES = (
    "intentguard-api",
    "numpy",
    "scipy",
    "scikit-learn",
    "onnxruntime",
    "tokenizers",
    "huggingface-hub",
)
GIT_TIMEOUT_SECONDS = 30
# The trees whose code defines a score; their hashes at HEAD go into each run.
CODE_TREES = ("apps/api/src/intentguard/scoring", "apps/api/src/intentguard/domain")
EXPORT_NAME = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.json$")


class NotACheckoutError(RuntimeError):
    """The repository is not a git checkout, or git cannot be run."""


@dataclass(frozen=True, slots=True)
class GitState:
    commit: str
    dirty: bool


def _run_git(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    git = shutil.which("git")
    if git is None:
        msg = "git is not installed"
        raise NotACheckoutError(msg)
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    try:
        return subprocess.run(  # noqa: S603 - git with fixed arguments, no shell
            [git, *args],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
            env=environment,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        msg = f"git could not run ({type(exc).__name__})"
        raise NotACheckoutError(msg) from None


def _git(repo_root: Path, *args: str) -> str:
    done = _run_git(repo_root, *args)
    if done.returncode != 0:
        msg = f"{repo_root} is not a git checkout with a commit"
        raise NotACheckoutError(msg)
    return done.stdout


def is_run_output(path: str) -> bool:
    """A run's export, and nothing else: `experiments/<name>/results/<run id>.json`."""
    parts = PurePosixPath(path).parts
    return (
        len(parts) == 4
        and parts[0] == "experiments"
        and parts[2] == "results"
        and EXPORT_NAME.match(parts[3]) is not None
    )


def changed_paths(porcelain: str) -> list[str]:
    """The paths `git status --porcelain=v1 -z` lists; a rename lists both names."""
    entries = porcelain.split("\0")
    paths: list[str] = []
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:  # the empty string after the last NUL
            continue
        paths.append(entry[3:])
        renamed = any(code in "RC" for code in entry[:2])
        if renamed and index < len(entries):  # the source name follows as its own entry
            paths.append(entries[index])
            index += 1
    return paths


def git_state(repo_root: Path) -> GitState:
    commit = _git(repo_root, "rev-parse", "HEAD").strip()
    status = _git(repo_root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    dirty = any(not is_run_output(path) for path in changed_paths(status))
    return GitState(commit=commit, dirty=dirty)


def uncommitted(repo_root: Path, paths: Sequence[str]) -> list[str]:
    """Those of `paths` (relative to the repository) that are not tracked, ignored files
    included, or that differ from HEAD in the index or the working tree."""
    untracked = [
        path
        for path in paths
        if _run_git(repo_root, "ls-files", "--error-unmatch", "--", path).returncode != 0
    ]
    tracked = [path for path in paths if path not in untracked]
    changed = [
        path
        for path in tracked
        if _run_git(repo_root, "diff", "--quiet", "HEAD", "--", path).returncode != 0
    ]
    return untracked + changed


def code_fingerprint(repo_root: Path) -> dict[str, str | None]:
    """The git tree hash at HEAD of each tree whose code defines a score; null where the
    checkout holds no such tree."""
    fingerprint: dict[str, str | None] = {}
    for tree in CODE_TREES:
        done = _run_git(repo_root, "rev-parse", f"HEAD:{tree}")
        fingerprint[tree] = done.stdout.strip() if done.returncode == 0 else None
    return fingerprint


def environment(repo_root: Path | None = None) -> dict[str, object]:
    """Python, the platform, the device, the versions of `NUMBER_PACKAGES`, and the
    code fingerprint of the checkout at `repo_root` (null without one)."""
    packages: dict[str, str] = {}
    for name in NUMBER_PACKAGES:
        try:
            packages[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            continue
    return {
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "device": "cpu",  # every scorer runs on the CPU (ADR-0006)
        "packages": packages,
        "code_fingerprint": None if repo_root is None else _fingerprint_or_none(repo_root),
    }


def _fingerprint_or_none(repo_root: Path) -> dict[str, str | None] | None:
    try:
        return code_fingerprint(repo_root)
    except NotACheckoutError:
        return None
