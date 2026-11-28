"""The `onnx_classifier` model family (ADR-0031): a sentence encoder exported to ONNX,
its tokenizer, and a linear head over the three labels stored as numbers.

A bundle holds `model.onnx` (token ids and an attention mask in, one pooled
embedding per text out: the encoder, its mean pooling and, when the base model
normalizes, the L2 normalization), `tokenizer.json` (the base model's fast tokenizer)
and `head.json` (the labels, one row of weights per label, the intercepts and the
token budget). `manage.py train` writes them (`scoring.training`); the worker scores
them here:

- onnxruntime and tokenizers are imported lazily in `load()`, so only the worker
  loads them (ADR-0006), and only after the bundle's SHA-256 was verified on the
  bytes read (`scoring.bundles`);
- `head.json` is bounded before it is parsed (its arrays, objects and commas
  counted on its bytes) and checked field by field: three labels once each, rows of
  one width, finite numbers;
- `model.onnx` is the protobuf ONNX format: an ORT-format flatbuffer (`ORTM` at bytes
  4 to 8) is refused. A graph that may name an external data file is refused too: an
  ONNX initializer points at a file by its `location`, which the runtime would read,
  and the key is a protobuf string, stored as its bytes, so a protobuf model without
  the bytes `location` anywhere can name none;
- the graph takes `input_ids` and `attention_mask` (and `token_type_ids`, fed zeros:
  one text is one segment) as int64 and gives one float32 row per text, declared as
  wide as the head; anything else is refused;
- what the runtimes raise is theirs, a Rust panic included (`pyo3_runtime.PanicException`,
  a `BaseException`, allow-listed by its module and name): at load it refuses the bundle
  (`BundleError`), at scoring it fails the text with a fixed-title `ScorerError`. Every
  other `BaseException` (an interpreter's exit, a cancellation, a group of them) goes up
  as it is;
- the head is applied with plain arithmetic: a softmax of `coef . embedding +
  intercept`, as scikit-learn's multinomial `LogisticRegression` and a linear layer
  both score. The score is the expected interest, `p(INTERESTED) + 0.5 *
  p(UNCERTAIN)`; the policy band makes the label (ADR-0012). An embedding or a
  probability that is not a finite number is `NonFiniteScoreError`.

No message holds the bundle's bytes, a runtime's own message or a text (ADR-0015).
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from intentguard.domain.labels import Label
from intentguard.domain.text import collapse_whitespace
from intentguard.scoring.bundles import BundleError, load_json
from intentguard.scoring.protocol import (
    NonFiniteScoreError,
    ScorerError,
    ScoreResult,
    is_runtime_panic,
)
from intentguard.scoring.tfidf import expected_interest

FAMILY = "onnx_classifier"
KIND = "onnx"
MODEL = "model.onnx"
TOKENIZER = "tokenizer.json"
HEAD = "head.json"
MEMBERS = (HEAD, MODEL, TOKENIZER)
HEAD_FORMAT = "intentguard.onnx-head/1"
LABELS = frozenset({Label.INTERESTED.value, Label.UNCERTAIN.value, Label.DISENGAGED.value})
MAX_DIM = 4096  # wider than any encoder this project trains (MiniLM's 384, a base model's 768)
MIN_TOKENS = 8
MAX_TOKENS = 512  # a BERT-family encoder's position table
MAX_CHARS = 10_000  # read before tokenizing; the token budget cuts far sooner
MAX_MAGNITUDE = 1e6  # any weight past it is refused: the sums stay finite
INPUT_IDS = "input_ids"
ATTENTION_MASK = "attention_mask"
TOKEN_TYPE_IDS = "token_type_ids"  # noqa: S105 - an input's name, not a secret
REQUIRED_INPUTS = frozenset({INPUT_IDS, ATTENTION_MASK})
INPUTS = REQUIRED_INPUTS | {TOKEN_TYPE_IDS}
INT64 = "tensor(int64)"
FLOAT32 = "tensor(float)"  # what the export writes: a wider float could overflow the sums
EXTERNAL_DATA_KEY = b"location"
ORT_FORMAT = b"ORTM"  # the flatbuffer file identifier of an ORT-format model, at bytes 4 to 8
_KEYS = frozenset({"format", "labels", "coef", "intercept", "max_tokens"})
# The most `[`, `{` and `,` a valid head holds, counted on its bytes before it is parsed:
# the arrays of labels, coef and its three rows, and intercept; the one object; the
# commas between a row's numbers, the rows' and the fields'.
MAX_BRACKETS = 6
MAX_BRACES = 1
MAX_COMMAS = 3 * MAX_DIM + 16


def prepare(text: str) -> str:
    """What the encoder reads of a transcript, in training and in scoring alike."""
    return collapse_whitespace(text)[:MAX_CHARS]


@dataclass(frozen=True, slots=True)
class Head:
    """`head.json`: the labels in the order of the rows, one row of weights per label,
    the intercepts, and the most tokens the encoder reads of a text."""

    labels: tuple[str, ...]
    coef: tuple[tuple[float, ...], ...]
    intercept: tuple[float, ...]
    max_tokens: int

    @property
    def dim(self) -> int:
        return len(self.coef[0])

    def probabilities(self, embedding: Sequence[float]) -> dict[str, float]:
        """Each label's probability for one embedding: a softmax of the linear scores."""
        if len(embedding) != self.dim:
            msg = f"the embedding holds {len(embedding)} numbers; the head reads {self.dim}"
            raise ScorerError(msg)
        if not all(math.isfinite(value) for value in embedding):
            raise NonFiniteScoreError("the ONNX encoder gave an embedding that is not a number")
        try:
            scores = [
                intercept + math.fsum(w * x for w, x in zip(row, embedding, strict=True))
                for row, intercept in zip(self.coef, self.intercept, strict=True)
            ]
        except OverflowError, ValueError:  # fsum of terms past float's range
            raise NonFiniteScoreError("the ONNX classifier's scores overflow") from None
        if not all(math.isfinite(score) for score in scores):
            raise NonFiniteScoreError("the ONNX classifier gave a score that is not a number")
        top = max(scores)
        exps = [math.exp(score - top) for score in scores]
        total = sum(exps)
        probabilities = {
            label: value / total for label, value in zip(self.labels, exps, strict=True)
        }
        if not all(math.isfinite(value) for value in probabilities.values()):
            raise NonFiniteScoreError("the ONNX classifier gave a probability that is not a number")
        return probabilities


def _fail(problem: str) -> BundleError:
    return BundleError(f"{HEAD}: {problem}")


def _numbers(value: object, length: int | None, what: str) -> tuple[float, ...]:
    if not isinstance(value, list) or (length is not None and len(value) != length):
        raise _fail(f"{what} holds {length} numbers" if length else f"{what} is a list")
    numbers: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise _fail(f"{what} holds numbers only")
        try:
            number = float(item)
        except OverflowError:  # an integer of hundreds of digits
            raise _fail(f"{what} holds finite numbers only") from None
        if not math.isfinite(number) or abs(number) > MAX_MAGNITUDE:
            raise _fail(f"{what} holds finite numbers only, at most {MAX_MAGNITUDE:g} across")
        numbers.append(number)
    return tuple(numbers)


def _check_shape(data: bytes) -> None:
    """Refuse, before parsing, a file with more arrays, objects or values than a head
    can hold: parsed, `[],` repeated would be millions of lists."""
    if (
        data.count(b"[") > MAX_BRACKETS
        or data.count(b"{") > MAX_BRACES
        or data.count(b",") > MAX_COMMAS
    ):
        raise _fail("holds more arrays, objects or values than a head can")


def parse_head(data: bytes) -> Head:
    """The head in `head.json`, every field checked: a file that would score anything
    but three finite probabilities from a finite embedding is refused."""
    _check_shape(data)
    document = load_json(data, member=HEAD)
    if not isinstance(document, dict):
        raise _fail("not a JSON object")
    if set(document) != _KEYS:
        raise _fail(f"holds exactly the keys {', '.join(sorted(_KEYS))}")
    if document["format"] != HEAD_FORMAT:
        raise _fail(f"not a {HEAD_FORMAT} head")
    labels = document["labels"]
    if (
        not isinstance(labels, list)
        or not all(isinstance(label, str) for label in labels)
        or len(labels) != len(LABELS)
        or set(labels) != LABELS
    ):
        raise _fail("labels are INTERESTED, UNCERTAIN and DISENGAGED, once each")
    rows = document["coef"]
    if not isinstance(rows, list) or len(rows) != len(LABELS):
        raise _fail("coef holds one row per label")
    first = rows[0]
    if not isinstance(first, list) or not 1 <= len(first) <= MAX_DIM:
        raise _fail(f"a coef row holds 1 to {MAX_DIM} numbers")
    coef = tuple(_numbers(row, len(first), "a coef row") for row in rows)
    intercept = _numbers(document["intercept"], len(LABELS), "intercept")
    max_tokens = document["max_tokens"]
    if (
        isinstance(max_tokens, bool)
        or not isinstance(max_tokens, int)
        or not MIN_TOKENS <= max_tokens <= MAX_TOKENS
    ):
        raise _fail(f"max_tokens is a whole number from {MIN_TOKENS} to {MAX_TOKENS}")
    return Head(labels=tuple(labels), coef=coef, intercept=intercept, max_tokens=max_tokens)


def head_document(
    *,
    labels: Sequence[str],
    coef: Sequence[Sequence[float]],
    intercept: Sequence[float],
    max_tokens: int,
) -> dict[str, object]:
    """`head.json`'s content, as a trainer writes it."""
    return {
        "format": HEAD_FORMAT,
        "labels": list(labels),
        "coef": [[float(value) for value in row] for row in coef],
        "intercept": [float(value) for value in intercept],
        "max_tokens": max_tokens,
    }


def refers_to_external_data(chunks: Iterable[bytes]) -> bool:
    """Whether a model's bytes, read in chunks, hold the key an external data reference
    needs. A match across two chunks counts too."""
    carry = b""
    keep = len(EXTERNAL_DATA_KEY) - 1
    for chunk in chunks:
        window = carry + chunk
        if EXTERNAL_DATA_KEY in window:
            return True
        carry = window[-keep:]
    return False


def check_model(chunks: Iterable[bytes]) -> None:
    """Refuse a `model.onnx` that is not the protobuf ONNX format, or that may name an
    external data file."""
    stream = iter(chunks)
    first = b""
    while len(first) < len(ORT_FORMAT) + 4 and (chunk := next(stream, None)) is not None:
        first += chunk
    if first[4:8] == ORT_FORMAT:
        msg = f"{MODEL} is an ORT-format model; a bundle holds the ONNX format"
        raise BundleError(msg)
    if refers_to_external_data(itertools.chain([first], stream)):
        msg = f"{MODEL} names an external data file, which a bundle never holds"
        raise BundleError(msg)


def check_runtime(members: Mapping[str, bytes]) -> Head:
    """The bundle's head, after the worker's runtimes loaded its tokenizer and its graph
    and found an encoder as wide as the head: what registration runs (on the command
    line: the API server never registers) so that a bundle the worker cannot load is
    refused before it can be promoted."""
    head = parse_head(members[HEAD])
    check_model([members[MODEL]])
    OnnxEncoder(members[MODEL], members[TOKENIZER], head)
    return head


class Encoder(Protocol):
    """What the scorer needs of the encoder: one embedding per text."""

    def embed(self, text: str) -> list[float]: ...


class OnnxEncoder:
    """The encoder on onnxruntime and its tokenizer on `tokenizers`, from a verified
    bundle's bytes. A graph or a tokenizer the runtimes refuse, or a graph whose inputs
    and output are not an encoder's, refuses the bundle; the runtimes' own messages are
    not repeated."""

    def __init__(self, model: bytes, tokenizer: bytes, head: Head) -> None:
        # Lazy imports: these packages exist only where models run (ADR-0006).
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self._np = np
        self._dim = head.dim
        try:
            self._tokenizer = Tokenizer.from_str(tokenizer.decode("utf-8"))
            self._tokenizer.enable_truncation(head.max_tokens)
            self._tokenizer.no_padding()
        except BaseException as exc:
            if not _refusal(exc):
                raise
            msg = f"{TOKENIZER} is not a tokenizer the worker can load"
            raise BundleError(msg) from None
        options = ort.SessionOptions()
        options.log_severity_level = 3
        try:
            self._session = ort.InferenceSession(model, options, providers=["CPUExecutionProvider"])
            inputs, outputs = self._session.get_inputs(), self._session.get_outputs()
        except BaseException as exc:
            if not _refusal(exc):
                raise
            msg = f"{MODEL} is not a model the worker can load"
            raise BundleError(msg) from None
        self._inputs = _checked_inputs(inputs)
        _check_output(outputs, head.dim)

    def embed(self, text: str) -> list[float]:
        np = self._np
        try:
            encoding = self._tokenizer.encode(text)
        except BaseException as exc:
            if not _refusal(exc):
                raise
            msg = "the ONNX classifier's tokenizer failed on the text"
            raise ScorerError(msg) from None
        ids = np.array([encoding.ids], dtype=np.int64)
        feed: dict[str, Any] = {
            INPUT_IDS: ids,
            ATTENTION_MASK: np.array([encoding.attention_mask], dtype=np.int64),
        }
        if TOKEN_TYPE_IDS in self._inputs:
            feed[TOKEN_TYPE_IDS] = np.zeros_like(ids)
        try:
            (output,) = self._session.run(None, feed)
        except BaseException as exc:
            if not _refusal(exc):
                raise
            msg = f"the ONNX encoder failed to score ({type(exc).__name__})"
            raise ScorerError(msg) from None
        array = np.asarray(output, dtype=np.float64)
        if array.shape != (1, self._dim):
            msg = f"{MODEL} gave an embedding of another width than {HEAD}'s"
            raise ScorerError(msg)
        return [float(value) for value in array[0]]


def _refusal(exc: BaseException) -> bool:
    """Whether a runtime's exception is its refusal of the bundle or the text: any
    `Exception`, or the one `BaseException` allow-listed, a Rust panic. Anything else
    (an interpreter's exit, a cancellation, a group of them) goes up as it is."""
    return isinstance(exc, Exception) or is_runtime_panic(exc)


def _check_output(outputs: Sequence[Any], width: int) -> None:
    """One float32 output of two axes, the second as wide as the head."""
    if len(outputs) != 1 or outputs[0].type != FLOAT32 or len(outputs[0].shape) != 2:
        msg = f"{MODEL} gives one row of float32 numbers per text, nothing else"
        raise BundleError(msg)
    declared = outputs[0].shape[1]
    if isinstance(declared, bool) or not isinstance(declared, int):
        msg = f"{MODEL} declares no fixed width for its embedding"
        raise BundleError(msg)
    if declared != width:
        msg = f"{MODEL} gives {declared} numbers per text; {HEAD} reads {width}"
        raise BundleError(msg)


def _checked_inputs(inputs: Sequence[Any]) -> frozenset[str]:
    names = frozenset(str(item.name) for item in inputs)
    if (
        len(names) != len(inputs)
        or not REQUIRED_INPUTS <= names <= INPUTS
        or any(item.type != INT64 for item in inputs)
    ):
        msg = (
            f"{MODEL} takes {INPUT_IDS} and {ATTENTION_MASK} (and {TOKEN_TYPE_IDS}) as "
            "int64, nothing else"
        )
        raise BundleError(msg)
    return names


def default_encoder(members: Mapping[str, bytes], head: Head) -> Encoder:
    return OnnxEncoder(members[MODEL], members[TOKENIZER], head)


class OnnxClassifierScorer:
    """An `onnx_classifier` model version. `read` returns the bundle's members from the
    verified bundle; it is called once, when the scorer loads."""

    kind = KIND
    remote = False  # scores in this process: the text goes nowhere
    prompt_style: str | None = None

    def __init__(
        self,
        *,
        name: str,
        version: str,
        read: Callable[[], Mapping[str, bytes]],
        encoder_factory: Callable[[Mapping[str, bytes], Head], Encoder] = default_encoder,
    ) -> None:
        self.name = name
        self.version = version
        self._read = read
        self._encoder_factory = encoder_factory
        self._head: Head | None = None
        self._encoder: Encoder | None = None

    def load(self) -> None:
        if self._encoder is not None:
            return
        members = self._read()
        head = parse_head(members[HEAD])
        check_model([members[MODEL]])
        self._encoder = self._encoder_factory(members, head)
        self._head = head

    @property
    def head(self) -> Head:
        self.load()
        assert self._head is not None  # noqa: S101 - established by load()
        return self._head

    def probabilities(self, text: str) -> dict[str, float]:
        """Each label's probability for a text the pipeline scoped."""
        self.load()
        assert self._encoder is not None and self._head is not None  # noqa: S101 - by load()
        return self._head.probabilities(self._encoder.embed(prepare(text)))

    def score(self, text: str) -> ScoreResult:
        probabilities = self.probabilities(text)
        interested = probabilities[Label.INTERESTED.value]
        uncertain = probabilities[Label.UNCERTAIN.value]
        disengaged = probabilities[Label.DISENGAGED.value]
        verdict = (
            f"ONNX classifier P(interested)={interested:.2f}, "
            f"P(uncertain)={uncertain:.2f}, P(disengaged)={disengaged:.2f}"
        )
        return ScoreResult(
            score=expected_interest(probabilities),
            verdict=verdict,
            details={
                "p_interested": interested,
                "p_uncertain": uncertain,
                "p_disengaged": disengaged,
            },
        )
