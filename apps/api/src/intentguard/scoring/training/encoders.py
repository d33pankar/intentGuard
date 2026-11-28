"""Sentence encoders on torch, for training only (ADR-0031): torch, transformers and
onnxruntime's quantizer are imported lazily here, in the `train` group, never in the
worker or the API.

- **Loading.** `transformers.AutoModel` from the pinned snapshot's folder, offline
  (`local_files_only`), from safetensors, with eager attention (the math the exporter
  traces) and float32 weights, on the CPU. The tokenizer is the snapshot's
  `tokenizer.json` on `tokenizers`, with the token budget the head records: the
  worker reads the same file the same way (`scoring.onnx_classifier`).
- **Pooling.** The mean of the token embeddings over the attention mask, as
  sentence-transformers pools, then L2 normalization when the base model's
  `modules.json` has a Normalize module. Encoder and pooling are one module
  (`Embedder`), so training, scoring in process and the export all run the same code.
  A text is one segment: when the encoder takes token type ids it is given zeros, so
  the graph never needs them as an input.
- **Export.** `torch.onnx.export(..., dynamo=False, opset_version=17)`, inputs
  `input_ids` and `attention_mask`, dynamic batch and sequence axes, one output (the
  pooled embedding). Its warnings (the exporter's own deprecation) are not the run's.
- **Checks.** `compare` scores every text one at a time, as the worker does, with two
  encoders and the same head, and reports the largest difference of a probability and
  whether the labels (the most probable one, and the policy band's) agree. Parity is
  torch against the fp32 export on train and val, within 1e-4; quantization is the
  fp32 export against int8 on val.
"""

from __future__ import annotations

import hashlib
import inspect
import logging
import warnings
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any

from intentguard.domain.decisions import PolicyParams, label_for_score
from intentguard.scoring import onnx_classifier
from intentguard.scoring.onnx_classifier import Encoder, Head
from intentguard.scoring.tfidf import expected_interest
from intentguard.scoring.training.base_models import Snapshot
from intentguard.scoring.training.data import TrainingError

OPSET = 17
OUTPUT = "embedding"
PARITY_TOLERANCE = 1e-4
TRAINING_PACKAGES = (
    "torch",
    "transformers",
    "onnx",
    "onnxruntime",
    "tokenizers",
    "scikit-learn",
    "numpy",
)
_TRACE_TEXTS = ("hello there", "a somewhat longer text, so the trace sees two lengths")


@contextmanager
def _quiet() -> Iterator[None]:
    """The libraries' own warnings and notes (deprecations, tracer notes, the
    quantizer's line per tensor on the root logger) while they load, export or
    quantize: they are not the run's, and the test suite turns warnings into errors."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        logging.disable(logging.WARNING)
        try:
            yield
        finally:
            logging.disable(logging.NOTSET)


def environment() -> dict[str, object]:
    import torch

    packages: dict[str, str] = {}
    for name in TRAINING_PACKAGES:
        try:
            packages[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            continue
    return {"device": "cpu", "threads": torch.get_num_threads(), "packages": packages}


class Tokens:
    """The snapshot's tokenizer with the head's token budget, and the padding a batch
    needs in training."""

    def __init__(self, tokenizer: bytes, *, max_tokens: int, pad_token: str) -> None:
        from tokenizers import Tokenizer

        self.raw = tokenizer
        self._tokenizer = Tokenizer.from_str(tokenizer.decode("utf-8"))
        self._tokenizer.enable_truncation(max_tokens)
        self._tokenizer.no_padding()
        pad_id = self._tokenizer.token_to_id(pad_token)
        if pad_id is None:
            msg = "the base model's tokenizer has no id for its padding token"
            raise TrainingError(msg)
        self.pad_id: int = pad_id

    def ids(self, texts: Sequence[str]) -> list[list[int]]:
        prepared = [onnx_classifier.prepare(text) for text in texts]
        return [list(encoding.ids) for encoding in self._tokenizer.encode_batch(prepared)]

    def batch(self, ids: Sequence[Sequence[int]]) -> tuple[Any, Any]:
        """`input_ids` and `attention_mask` of a batch, padded to its longest text."""
        import torch

        width = max(len(row) for row in ids)
        padded = [list(row) + [self.pad_id] * (width - len(row)) for row in ids]
        mask = [[1] * len(row) + [0] * (width - len(row)) for row in ids]
        return torch.tensor(padded, dtype=torch.long), torch.tensor(mask, dtype=torch.long)


def _embedder_class() -> type[Any]:
    import torch

    class Embedder(torch.nn.Module):  # type: ignore[misc]
        """The encoder, its mean pooling and (when the base model has it) its L2
        normalization: token ids and a mask in, one embedding per text out."""

        def __init__(self, encoder: Any, *, normalize: bool) -> None:
            super().__init__()
            self.encoder = encoder
            self.normalize = normalize
            self.token_types = "token_type_ids" in inspect.signature(encoder.forward).parameters

        def forward(self, input_ids: Any, attention_mask: Any) -> Any:
            inputs = {"input_ids": input_ids, "attention_mask": attention_mask}
            if self.token_types:
                inputs["token_type_ids"] = torch.zeros_like(input_ids)
            hidden = self.encoder(**inputs)[0]
            mask = attention_mask.unsqueeze(-1).to(hidden.dtype)
            pooled = (hidden * mask).sum(dim=1) / torch.clamp(mask.sum(dim=1), min=1e-9)
            if self.normalize:
                pooled = torch.nn.functional.normalize(pooled, p=2.0, dim=1)
            return pooled

    return Embedder


@dataclass
class Session:
    """A loaded encoder and its tokenizer, seeded: what one training run works on."""

    embedder: Any
    tokens: Tokens
    snapshot: Snapshot
    max_tokens: int

    @property
    def dim(self) -> int:
        return int(self.embedder.encoder.config.hidden_size)

    def embed_ids(self, ids: Sequence[Sequence[int]]) -> Any:
        """The embeddings of a batch, with gradients when the embedder trains."""
        input_ids, mask = self.tokens.batch(ids)
        return self.embedder(input_ids, mask)

    def embeddings(self, texts: Sequence[str], *, batch_size: int = 32) -> list[list[float]]:
        """Each text's embedding, in evaluation mode, without gradients."""
        import torch

        self.embedder.eval()
        rows: list[list[float]] = []
        ids = self.tokens.ids(texts)
        with torch.no_grad():
            for start in range(0, len(ids), batch_size):
                output = self.embed_ids(ids[start : start + batch_size])
                rows.extend([float(value) for value in row] for row in output.tolist())
        return rows


def load_session(snapshot: Snapshot, *, max_tokens: int | None, seed: int) -> Session:
    """The snapshot's encoder and tokenizer, seeded with `seed` before anything random
    is drawn."""
    import torch
    from transformers import AutoModel
    from transformers.utils import logging as transformers_logging

    transformers_logging.disable_progress_bar()
    budget = max_tokens or snapshot.max_tokens
    if not onnx_classifier.MIN_TOKENS <= budget <= onnx_classifier.MAX_TOKENS:
        msg = f"max_tokens is {onnx_classifier.MIN_TOKENS} to {onnx_classifier.MAX_TOKENS}"
        raise TrainingError(msg)
    torch.manual_seed(seed)
    with _quiet():
        encoder = AutoModel.from_pretrained(
            str(snapshot.folder),
            local_files_only=True,
            use_safetensors=True,
            attn_implementation="eager",
            dtype=torch.float32,
        )
    positions = getattr(encoder.config, "max_position_embeddings", budget)
    if budget > positions:
        msg = f"max_tokens is at most the base model's {positions} positions"
        raise TrainingError(msg)
    tokens = Tokens(
        snapshot.tokenizer_file.read_bytes(), max_tokens=budget, pad_token=snapshot.pad_token
    )
    embedder = _embedder_class()(encoder, normalize=snapshot.normalize)
    return Session(embedder=embedder, tokens=tokens, snapshot=snapshot, max_tokens=budget)


class TorchEncoder:
    """A session as the scorer's `Encoder`: one text at a time, as the worker scores."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def embed(self, text: str) -> list[float]:
        import torch

        self._session.embedder.eval()
        ids = self._session.tokens.ids([text])
        with torch.no_grad():
            output = self._session.embed_ids(ids)
        return [float(value) for value in output[0].tolist()]


def state_sha256(session: Session) -> str:
    """The SHA-256 of the tuned encoder's weights (every tensor of its state, in name
    order, as float32 bytes): what a seed repeats, recorded with the run."""
    import torch

    hasher = hashlib.sha256()
    state = session.embedder.state_dict()
    for name in sorted(state):
        hasher.update(name.encode())
        tensor = state[name].detach().to(torch.float32).contiguous().cpu()
        hasher.update(tensor.numpy().tobytes())
    return hasher.hexdigest()


def linear_schedule(optimizer: Any, *, steps: int, warmup_proportion: float) -> Any:
    from transformers import get_linear_schedule_with_warmup

    warmup = int(steps * warmup_proportion)
    return get_linear_schedule_with_warmup(optimizer, warmup, max(steps, 1))


def adamw(session: Session, *, learning_rate: float, weight_decay: float, extra: Any = None) -> Any:
    import torch

    parameters = list(session.embedder.parameters())
    if extra is not None:
        parameters += list(extra.parameters())
    return torch.optim.AdamW(parameters, lr=learning_rate, weight_decay=weight_decay)


def export_onnx(session: Session, path: Path) -> bytes:
    """The embedder exported to ONNX at `path`; its bytes."""
    import torch

    session.embedder.eval()
    input_ids, mask = session.tokens.batch(session.tokens.ids(list(_TRACE_TEXTS)))
    axes = {"batch": 0, "sequence": 1}
    with _quiet(), torch.no_grad():
        torch.onnx.export(
            session.embedder,
            (input_ids, mask),
            str(path),
            input_names=[onnx_classifier.INPUT_IDS, onnx_classifier.ATTENTION_MASK],
            output_names=[OUTPUT],
            dynamic_axes={
                onnx_classifier.INPUT_IDS: {axes["batch"]: "batch", axes["sequence"]: "sequence"},
                onnx_classifier.ATTENTION_MASK: {
                    axes["batch"]: "batch",
                    axes["sequence"]: "sequence",
                },
                OUTPUT: {axes["batch"]: "batch"},
            },
            opset_version=OPSET,
            dynamo=False,
            do_constant_folding=True,
        )
    return path.read_bytes()


def quantize_int8(source: Path, target: Path) -> bytes:
    """`source` quantized dynamically, its weights int8 (`QuantType.QInt8`)."""
    from onnxruntime.quantization import QuantType, quantize_dynamic

    with _quiet():
        quantize_dynamic(str(source), str(target), weight_type=QuantType.QInt8)
    return target.read_bytes()


@dataclass(frozen=True, slots=True)
class Agreement:
    """Two encoders under one head, text by text."""

    n: int
    max_abs_diff: float
    labels_equal: bool  # the most probable label
    band_labels_equal: bool  # the label the policy band gives the expected interest

    def describe(self) -> dict[str, object]:
        return {
            "n": self.n,
            "max_abs_diff": float(f"{self.max_abs_diff:.3g}"),
            "labels_equal": self.labels_equal,
            "band_labels_equal": self.band_labels_equal,
        }


def _labels(probabilities: Mapping[str, float], params: PolicyParams) -> tuple[str, str]:
    top = max(sorted(probabilities), key=lambda label: probabilities[label])
    return top, label_for_score(expected_interest(probabilities), params).value


def compare(
    head: Head, first: Encoder, second: Encoder, texts: Sequence[str], params: PolicyParams
) -> Agreement:
    biggest = 0.0
    labels = bands = True
    for text in texts:
        a = head.probabilities(first.embed(onnx_classifier.prepare(text)))
        b = head.probabilities(second.embed(onnx_classifier.prepare(text)))
        biggest = max(biggest, *(abs(a[label] - b[label]) for label in a))
        label_a, band_a = _labels(a, params)
        label_b, band_b = _labels(b, params)
        labels = labels and label_a == label_b
        bands = bands and band_a == band_b
    return Agreement(len(texts), biggest, labels, bands)


def parity_passed(agreements: Mapping[str, Agreement]) -> bool:
    return all(
        agreement.labels_equal
        and agreement.band_labels_equal
        and agreement.max_abs_diff <= PARITY_TOLERANCE
        for agreement in agreements.values()
    )


def onnx_encoder(model: bytes, tokens: Tokens, head: Head) -> onnx_classifier.OnnxEncoder:
    """The exported model as the worker runs it: refused as the worker refuses it."""
    onnx_classifier.check_model([model])
    return onnx_classifier.OnnxEncoder(model, tokens.raw, head)


def head_bytes(head: Head) -> bytes:
    from intentguard.scoring.training.tfidf import compact_json

    return compact_json(
        onnx_classifier.head_document(
            labels=head.labels, coef=head.coef, intercept=head.intercept, max_tokens=head.max_tokens
        )
    )


def in_process_scorer(
    session: Session, head: Head, *, name: str, version: str
) -> onnx_classifier.OnnxClassifierScorer:
    """The trained model scoring in process: the worker's scorer and head arithmetic
    with the torch encoder in place of the ONNX one."""
    members = {onnx_classifier.HEAD: head_bytes(head), onnx_classifier.MODEL: b""}
    factory: Callable[[Mapping[str, bytes], Head], Encoder] = lambda _members, _head: (  # noqa: E731
        TorchEncoder(session)
    )
    return onnx_classifier.OnnxClassifierScorer(
        name=name, version=version, read=lambda: members, encoder_factory=factory
    )
