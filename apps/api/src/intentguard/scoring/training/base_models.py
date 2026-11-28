"""The base models training may start from (ADR-0031), pinned by repository and commit
through `HubArtifact`, as the zero-shot model is. Both are Apache-2.0 (checked at
slice 4.3's pre-flight). Only the files training reads are downloaded, into
`MODEL_CACHE_DIR`.

`all-minilm-l6-v2` is the English encoder (about 23 M parameters, 90.9 MB); the
multilingual one (about 118 M, 470.6 MB) is for the Hinglish track, and its bundle is
stored int8-quantized when its val labels equal the fp32 model's.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from intentguard.scoring.artifacts import HubArtifact

WEIGHTS = "model.safetensors"
CONFIG = "config.json"
TOKENIZER = "tokenizer.json"
MODULES = "modules.json"
POOLING = "1_Pooling/config.json"
SENTENCE_CONFIG = "sentence_bert_config.json"
SPECIAL_TOKENS = "special_tokens_map.json"
FILES = (
    WEIGHTS,
    CONFIG,
    TOKENIZER,
    "tokenizer_config.json",
    SPECIAL_TOKENS,
    MODULES,
    POOLING,
    SENTENCE_CONFIG,
    "config_sentence_transformers.json",
)
NORMALIZE_MODULE = "sentence_transformers.models.Normalize"
POOLING_MODULE = "sentence_transformers.models.Pooling"
MAX_CONFIG_BYTES = 64 * 1024  # each small JSON file of a snapshot


class BaseModelError(ValueError):
    """A base model this build does not pin, or whose files are not what it expects."""


@dataclass(frozen=True, slots=True)
class BaseModel:
    key: str  # how a config names it
    artifact: HubArtifact
    licence: str
    int8: bool  # store the bundle int8-quantized when its val labels hold

    @property
    def pin(self) -> str:
        """`<repository>@<commit>`: what a bundle's manifest records as its base model."""
        return f"{self.artifact.repo_id}@{self.artifact.revision}"

    def describe(self) -> dict[str, object]:
        return {
            "key": self.key,
            "repo_id": self.artifact.repo_id,
            "revision": self.artifact.revision,
            "licence": self.licence,
        }


BASE_MODELS: dict[str, BaseModel] = {
    model.key: model
    for model in (
        BaseModel(
            key="all-minilm-l6-v2",
            artifact=HubArtifact(
                repo_id="sentence-transformers/all-MiniLM-L6-v2",
                revision="1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
                files=FILES,
            ),
            licence="Apache-2.0",
            int8=False,
        ),
        BaseModel(
            key="paraphrase-multilingual-minilm-l12-v2",
            artifact=HubArtifact(
                repo_id="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
                revision="e8f8c211226b894fcb81acc59f3b34ba3efd5f42",
                files=FILES,
            ),
            licence="Apache-2.0",
            int8=True,
        ),
    )
}


def base_model(key: str) -> BaseModel:
    try:
        return BASE_MODELS[key]
    except KeyError:
        known = ", ".join(sorted(BASE_MODELS))
        msg = f"No pinned base model {key!r}; one of: {known}"
        raise BaseModelError(msg) from None


@dataclass(frozen=True, slots=True)
class Snapshot:
    """A base model's files on local disk, and what its sentence-transformers files say
    about pooling: mean pooling (the only kind trained here), whether it normalizes,
    its token budget and its padding token."""

    model: BaseModel
    folder: Path
    normalize: bool
    max_tokens: int
    pad_token: str

    @property
    def tokenizer_file(self) -> Path:
        return self.folder / TOKENIZER


def _small_json(path: Path) -> object:
    data = path.read_bytes()
    if len(data) > MAX_CONFIG_BYTES:
        msg = f"{path.name} of the base model is larger than a config file"
        raise BaseModelError(msg)
    return json.loads(data.decode("utf-8"))


def _modules(folder: Path) -> list[str]:
    modules = _small_json(folder / MODULES)
    if not isinstance(modules, list) or not all(isinstance(m, dict) for m in modules):
        msg = f"{MODULES} of the base model is not a list of modules"
        raise BaseModelError(msg)
    return [str(module.get("type", "")) for module in modules]


def _mean_pooling(folder: Path) -> None:
    pooling = _small_json(folder / POOLING)
    if not isinstance(pooling, dict) or pooling.get("pooling_mode_mean_tokens") is not True:
        msg = "the base model pools other than by the mean of its tokens"
        raise BaseModelError(msg)
    others = [key for key, value in pooling.items() if key.startswith("pooling_mode_") and value]
    if others != ["pooling_mode_mean_tokens"]:
        msg = "the base model pools other than by the mean of its tokens alone"
        raise BaseModelError(msg)


def _max_tokens(folder: Path) -> int:
    config = _small_json(folder / SENTENCE_CONFIG)
    value = config.get("max_seq_length") if isinstance(config, dict) else None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        msg = f"{SENTENCE_CONFIG} of the base model names no max_seq_length"
        raise BaseModelError(msg)
    return value


def _pad_token(folder: Path) -> str:
    special = _small_json(folder / SPECIAL_TOKENS)
    pad = special.get("pad_token") if isinstance(special, dict) else None
    if isinstance(pad, dict):
        pad = pad.get("content")
    if not isinstance(pad, str) or not pad:
        msg = f"{SPECIAL_TOKENS} of the base model names no padding token"
        raise BaseModelError(msg)
    return pad


def require_cached(model: BaseModel, *, download: bool) -> None:
    """Refuse a base model that is not in the cache unless `download` lets it be
    fetched: a cheap check (no torch), run before anything else loads."""
    if not download and not model.artifact.cached():
        msg = (
            f"{model.pin} is not in the model cache; run with --download "
            "(check `df -h /` first: it is about 90 MB, or 470 MB for the multilingual model)"
        )
        raise BaseModelError(msg)


def snapshot(model: BaseModel, *, download: bool) -> Snapshot:
    """The base model's pinned files from the cache, downloaded only when `download`
    says so; refused when they are not cached."""
    require_cached(model, download=download)
    paths = model.artifact.fetch()
    folders = {path.parent for name, path in paths.items() if "/" not in name}
    if len(folders) != 1:
        msg = f"{model.pin}: its files are not in one snapshot folder"
        raise BaseModelError(msg)
    folder = folders.pop()
    modules = _modules(folder)
    if POOLING_MODULE not in modules:
        msg = f"{model.pin}: its {MODULES} names no pooling module"
        raise BaseModelError(msg)
    _mean_pooling(folder)
    return Snapshot(
        model=model,
        folder=folder,
        normalize=NORMALIZE_MODULE in modules,
        max_tokens=_max_tokens(folder),
        pad_token=_pad_token(folder),
    )
