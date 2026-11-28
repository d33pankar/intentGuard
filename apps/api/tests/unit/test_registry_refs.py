"""The registry builds a scorer from a `ScorerRef` (ADR-0030): the built-ins as before,
one per name and prompt style; a bundle model from its verified bundle, cached by
version, prompt style and bundle, at most four at a time per pool, the shadows' apart
from the decisions' (ADR-0032)."""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from intentguard.cli.demo import candidate as demo
from intentguard.scoring import bundles, registry
from intentguard.scoring.bundles import BundleError
from intentguard.scoring.registry import ScorerRef


@pytest.fixture(autouse=True)
def _fresh_bundle_cache() -> Iterator[None]:
    registry.forget_bundle_scorers()
    yield
    registry.forget_bundle_scorers()


def _bundle(root: Path, *, intercept_shift: float = 0.0) -> tuple[Path, str]:
    """A bundle folder named by its SHA-256, as the worker's cache holds it."""
    members = demo.members()
    if intercept_shift:
        document = json.loads(members["tfidf.json"])
        # One label's intercept: a shift of all three would leave the softmax as it was.
        document["intercept"][0] += intercept_shift
        members["tfidf.json"] = json.dumps(document).encode()
    data = bundles.bundle_bytes(members)
    sha = hashlib.sha256(data).hexdigest()
    folder = root / sha
    folder.mkdir(parents=True, exist_ok=True)
    (folder / registry.BUNDLE_FILE).write_bytes(data)
    return folder, sha


def _ref(name: str, version: str, folder: Path, sha: str, style: str | None = None) -> ScorerRef:
    return ScorerRef(
        name=name, version=version, family="tfidf", prompt_style=style, bundle=folder, sha256=sha
    )


def test_the_built_ins_behave_as_before() -> None:
    by_name = registry.get_scorer("baseline")
    assert by_name is registry.get_scorer(registry.builtin_ref("baseline"))
    assert registry.is_loaded(registry.builtin_ref("baseline"))
    assert registry.builtin_ref("zeroshot").prompt_style == "direct"


def test_two_versions_of_one_name_coexist(tmp_path: Path) -> None:
    v1 = _bundle(tmp_path)
    v2 = _bundle(tmp_path, intercept_shift=1.5)
    first = registry.get_scorer(_ref("acme", "v1", *v1))
    second = registry.get_scorer(_ref("acme", "v2", *v2))

    assert first is not second
    assert (first.version, second.version) == ("v1", "v2")
    text = "Customer: maybe, send me something"
    assert first.score(text).score != second.score(text).score
    assert registry.get_scorer(_ref("acme", "v1", *v1)) is first  # cached


def test_the_cache_holds_at_most_four_bundle_scorers(tmp_path: Path) -> None:
    refs = [_ref("acme", f"v{n}", *_bundle(tmp_path, intercept_shift=0.1 * n)) for n in range(1, 6)]
    loaded = [registry.get_scorer(ref) for ref in refs]

    assert registry.MAX_BUNDLE_SCORERS == 4
    assert not registry.is_loaded(refs[0])  # the least recently used went first
    assert all(registry.is_loaded(ref) for ref in refs[1:])
    registry.get_scorer(refs[1])  # used again: now the most recent
    registry.get_scorer(refs[0])  # loaded again, dropping the least recent (v3)
    assert registry.is_loaded(refs[1]) and not registry.is_loaded(refs[2])
    assert loaded[1] is registry.get_scorer(refs[1])


def test_a_shadow_pool_neither_evicts_nor_blocks_the_decision_pool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Shadow jobs load into a pool of their own (ADR-0032): filling it past its bound
    evicts nothing a decision loaded, and a shadow load that hangs inside its pool's
    lock never holds up a decision's load."""
    deciding = _ref("acme", "v1", *_bundle(tmp_path))
    registry.get_scorer(deciding)
    shadows = [
        _ref("acme", f"s{n}", *_bundle(tmp_path, intercept_shift=0.1 * (n + 1))) for n in range(5)
    ]
    for ref in shadows:
        registry.get_scorer(ref, pool=registry.SHADOWS)
    assert registry.is_loaded(deciding) and not registry.is_loaded(deciding, pool=registry.SHADOWS)
    assert sum(registry.is_loaded(r, pool=registry.SHADOWS) for r in shadows) == 4
    assert not any(registry.is_loaded(r) for r in shadows)

    hanging = _ref("acme", "hang", *_bundle(tmp_path, intercept_shift=2.0))
    other = _ref("acme", "v2", *_bundle(tmp_path, intercept_shift=3.0))
    inside, release = threading.Event(), threading.Event()
    real = registry._build_bundle_scorer

    def build(ref: ScorerRef) -> object:
        if ref.version == "hang":
            inside.set()
            assert release.wait(10)
        return real(ref)

    monkeypatch.setattr(registry, "_build_bundle_scorer", build)
    loader = threading.Thread(target=lambda: registry.get_scorer(hanging, pool=registry.SHADOWS))
    loader.start()
    try:
        assert inside.wait(10)
        finished = threading.Event()

        def decide() -> None:
            registry.get_scorer(other)
            finished.set()

        decision = threading.Thread(target=decide, daemon=True)
        decision.start()
        assert finished.wait(5), "a decision's load waited for a shadow's"
    finally:
        release.set()
        loader.join(10)
    assert registry.is_loaded(hanging, pool=registry.SHADOWS) and registry.is_loaded(other)


def test_the_same_bundle_under_two_names_is_two_scorers(tmp_path: Path) -> None:
    """Two organizations' versions with one bundle: the key holds name and version."""
    folder, sha = _bundle(tmp_path)
    a = registry.get_scorer(_ref("acme", "v1", folder, sha))
    b = registry.get_scorer(_ref("beta", "v1", folder, sha))
    assert a is not b and (a.name, b.name) == ("acme", "beta")


def test_the_checksum_is_verified_before_the_first_use(tmp_path: Path) -> None:
    folder, sha = _bundle(tmp_path)
    (folder / registry.BUNDLE_FILE).write_bytes(bundles.bundle_bytes(demo.members()) + b"\0")

    with pytest.raises(BundleError, match="SHA-256 differs"):
        registry.get_scorer(_ref("acme", "v1", folder, sha))
    assert not registry.is_loaded(_ref("acme", "v1", folder, sha))


def test_a_bundle_model_needs_its_folder_and_takes_no_prompt_style(tmp_path: Path) -> None:
    folder, sha = _bundle(tmp_path)
    with pytest.raises(registry.UnknownScorerError, match="verified bundle"):
        registry.get_scorer(_ref("acme", "v1", folder, "not-a-sha"))
    with pytest.raises(registry.InvalidPromptStyleError, match="takes no prompt style"):
        registry.get_scorer(_ref("acme", "v1", folder, sha, style="direct"))


@pytest.mark.parametrize("family", ["llm", "pickle"])
def test_a_family_this_build_cannot_score_is_refused(tmp_path: Path, family: str) -> None:
    folder, sha = _bundle(tmp_path)
    ref = ScorerRef(name="acme", version="v1", family=family, bundle=folder, sha256=sha)
    with pytest.raises(registry.UnknownScorerError, match="No scorer"):
        registry.get_scorer(ref)


def test_bundle_behaviour_names_the_family_and_the_bytes() -> None:
    assert registry.bundle_behaviour("tfidf", "a" * 64) == {
        "family": "tfidf",
        "artifact_sha256": "a" * 64,
    }
