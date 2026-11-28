"""The `onnx_classifier` family (ADR-0031): an encoder on onnxruntime, its tokenizer on
`tokenizers`, and a head of numbers applied with plain arithmetic. The fixture under
`tests/fixtures/onnx_classifier/` (a one-layer BERT of eight dimensions, exported by
the code `manage.py train` exports with) scores here as torch scored it when the
fixture was built, without torch. `head.json` and the graph are hostile input."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import subprocess
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import SimpleNamespace

import pytest

from intentguard.domain.decisions import PolicyParams, label_for_score
from intentguard.scoring import bundles, onnx_classifier, registry, tfidf
from intentguard.scoring.bundles import BundleError
from intentguard.scoring.onnx_classifier import Head, OnnxClassifierScorer
from intentguard.scoring.pipeline import OPT_OUT_SCORE_CAP, assess, prepare
from intentguard.scoring.protocol import NonFiniteScoreError, ScorerError
from intentguard.scoring.registry import ScorerRef

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "onnx_classifier"
MEMBERS = (bundles.MANIFEST, *onnx_classifier.MEMBERS)
EXPECTED: dict[str, dict[str, float]] = json.loads((FIXTURE / "expected.json").read_text())
TOLERANCE = 1e-4  # the parity the training command holds an export to


def _members(**changed: bytes) -> dict[str, bytes]:
    members = {name: (FIXTURE / name).read_bytes() for name in MEMBERS}
    members.update({name.replace("_", "."): data for name, data in changed.items()})
    return members


def _head(**overrides: object) -> bytes:
    document = json.loads((FIXTURE / onnx_classifier.HEAD).read_bytes())
    document.update(overrides)
    return json.dumps(document).encode()


def _scorer(members: Mapping[str, bytes] | None = None) -> OnnxClassifierScorer:
    chosen = dict(members or _members())
    return OnnxClassifierScorer(name="acme-onnx", version="v1", read=lambda: chosen)


@pytest.fixture(autouse=True)
def _fresh_bundle_cache() -> Iterator[None]:
    registry.forget_bundle_scorers()
    yield
    registry.forget_bundle_scorers()


def _cached(root: Path, members: Mapping[str, bytes]) -> ScorerRef:
    """The bundle in a folder named by its SHA-256, as the worker's cache holds it."""
    data = bundles.bundle_bytes(members)
    sha = hashlib.sha256(data).hexdigest()
    folder = root / sha
    folder.mkdir(parents=True)
    (folder / registry.BUNDLE_FILE).write_bytes(data)
    return ScorerRef(
        name="acme-onnx", version="v1", family=onnx_classifier.FAMILY, bundle=folder, sha256=sha
    )


def test_the_fixture_scores_as_torch_scored_it() -> None:
    scorer = _scorer()
    for text, expected in EXPECTED.items():
        probabilities = scorer.probabilities(text)
        assert probabilities.keys() == expected.keys()
        assert all(abs(probabilities[label] - expected[label]) <= TOLERANCE for label in expected)
        assert math.isclose(sum(probabilities.values()), 1.0, abs_tol=1e-12)
        result = scorer.score(text)
        assert result.score == pytest.approx(
            expected["INTERESTED"] + 0.5 * expected["UNCERTAIN"], abs=2 * TOLERANCE
        )


def test_the_registry_builds_it_from_a_verified_bundle(tmp_path: Path) -> None:
    ref = _cached(tmp_path, _members())
    scorer = registry.get_scorer(ref)
    assert registry.is_loaded(ref) and scorer.kind == "onnx" and scorer.prompt_style is None

    text = "Agent: Hello. Customer: yes please send the details"
    result = assess(prepare(text), scorer, PolicyParams())
    assert result.label == label_for_score(result.score, PolicyParams())
    assert "details" not in result.evidence.verdict  # the verdict quotes no text
    assert set(scorer.score(text).details) == {"p_interested", "p_uncertain", "p_disengaged"}


def test_a_bundle_of_another_family_is_refused(tmp_path: Path) -> None:
    from intentguard.cli.demo import candidate as demo

    ref = _cached(tmp_path, demo.members())  # a tfidf bundle under an onnx_classifier row
    with pytest.raises(BundleError, match="tfidf bundle, not onnx_classifier"):
        registry.get_scorer(ref)


def test_a_long_text_is_cut_to_the_token_budget() -> None:
    """The fixture's encoder has 16 positions: an uncut text would fail in the runtime."""
    assert _scorer().score("please send the details " * 500).score >= 0.0


def test_the_score_is_the_expected_interest_and_the_band_labels_it() -> None:
    scorer = _scorer()
    for text in EXPECTED:
        probabilities = scorer.probabilities(text)
        assert scorer.score(text).score == pytest.approx(tfidf.expected_interest(probabilities))


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"format": "intentguard.onnx-head/2"}, "not a intentguard.onnx-head/1 head"),
        ({"labels": ["INTERESTED", "INTERESTED", "DISENGAGED"]}, "once each"),
        ({"labels": ["INTERESTED", "UNCERTAIN"]}, "once each"),
        ({"coef": [[1.0], [1.0]]}, "one row per label"),
        ({"coef": [[1.0, 2.0], [1.0], [1.0, 2.0]]}, "holds 2 numbers"),
        ({"coef": [[], [], []]}, "1 to 4096 numbers"),
        ({"coef": [[1e7], [1.0], [1.0]]}, "finite numbers only"),
        ({"coef": [[True], [1.0], [1.0]]}, "numbers only"),
        ({"intercept": [0.0, 0.0]}, "holds 3 numbers"),
        ({"max_tokens": 4}, "max_tokens"),
        ({"max_tokens": 4096}, "max_tokens"),
        ({"max_tokens": 16.0}, "max_tokens"),
        ({"extra": 1}, "exactly the keys"),
    ],
)
def test_a_bad_head_is_refused(overrides: dict[str, object], match: str) -> None:
    with pytest.raises(BundleError, match=match):
        onnx_classifier.parse_head(_head(**overrides))


def test_a_head_is_bounded_before_it_is_parsed() -> None:
    """A few kilobytes of `[],` would parse into millions of lists."""
    bomb = b'{"coef": [' + b"[]," * 5000 + b"[]]}"
    with pytest.raises(BundleError, match="more arrays"):
        onnx_classifier.parse_head(bomb)
    commas = b'{"coef": [[' + b"0," * (onnx_classifier.MAX_COMMAS + 1) + b"0]]}"
    with pytest.raises(BundleError, match="more arrays"):
        onnx_classifier.parse_head(commas)
    with pytest.raises(BundleError, match="finite numbers only"):
        onnx_classifier.parse_head(_head(intercept=[0.0, 0.0, 10**400]))
    with pytest.raises(BundleError, match="JSON"):
        onnx_classifier.parse_head(b'{"format": NaN}')


def test_a_head_of_another_width_than_the_graph_is_refused_at_load() -> None:
    narrow = _head(coef=[[1.0] * 4] * 3)
    with pytest.raises(BundleError, match=r"gives 8 numbers per text; head\.json reads 4"):
        _scorer(_members(head_json=narrow)).load()
    with pytest.raises(BundleError, match="reads 4"):
        onnx_classifier.check_runtime(_members(head_json=narrow))
    assert onnx_classifier.check_runtime(_members()).dim == 8


def test_a_graph_that_names_external_data_is_refused() -> None:
    model = (FIXTURE / onnx_classifier.MODEL).read_bytes()
    assert not onnx_classifier.refers_to_external_data([model])
    planted = model + b"\x12\x08location"
    with pytest.raises(BundleError, match="external data"):
        _scorer(_members(model_onnx=planted)).load()
    # Split across two chunks, as a large member is read.
    assert onnx_classifier.refers_to_external_data([b"xxloca", b"tionyy"])
    assert not onnx_classifier.refers_to_external_data([b"xxloca", b"tiyy", b"on"])


def test_members_the_runtimes_refuse_refuse_the_bundle_without_their_messages() -> None:
    with pytest.raises(BundleError, match=r"^model\.onnx is not a model the worker can load$"):
        _scorer(_members(model_onnx=b"\x08\x07not a graph at all")).load()
    with pytest.raises(BundleError, match=r"^tokenizer\.json is not a tokenizer"):
        _scorer(_members(tokenizer_json=b'{"model": "nothing"}')).load()


def test_a_graph_takes_an_encoders_inputs_and_nothing_else() -> None:
    def inputs(*pairs: tuple[str, str]) -> list[SimpleNamespace]:
        return [SimpleNamespace(name=name, type=kind) for name, kind in pairs]

    int64 = onnx_classifier.INT64
    assert onnx_classifier._checked_inputs(
        inputs(("input_ids", int64), ("attention_mask", int64))
    ) == {"input_ids", "attention_mask"}
    for refused in (
        inputs(("input_ids", int64)),
        inputs(("input_ids", int64), ("attention_mask", "tensor(float)")),
        inputs(("input_ids", int64), ("attention_mask", int64), ("pixels", int64)),
        inputs(("input_ids", int64), ("input_ids", int64), ("attention_mask", int64)),
    ):
        with pytest.raises(BundleError, match="takes input_ids and attention_mask"):
            onnx_classifier._checked_inputs(refused)


class _Broken:
    def __init__(self, value: float) -> None:
        self.value = value

    def embed(self, text: str) -> list[float]:
        return [self.value] * 8


@pytest.mark.parametrize("value", [math.nan, math.inf])
def test_an_embedding_that_is_not_a_number_never_decides(value: float) -> None:
    scorer = OnnxClassifierScorer(
        name="acme-onnx",
        version="v1",
        read=_members,
        encoder_factory=lambda _members, _head: _Broken(value),
    )
    with pytest.raises(NonFiniteScoreError):
        scorer.score("Customer: tell me more about the upgrade")
    text = "Agent: Hello. Customer: please do not call me again, take me off your list"
    opted_out = assess(prepare(text), scorer, PolicyParams())
    assert opted_out.opt_out_detected and opted_out.score == OPT_OUT_SCORE_CAP
    with pytest.raises(NonFiniteScoreError):
        assess(
            prepare("Agent: Hi. Customer: what does the upgrade cost me?"), scorer, PolicyParams()
        )


def test_huge_scores_soften_without_overflowing() -> None:
    head = Head(
        labels=("DISENGAGED", "INTERESTED", "UNCERTAIN"),
        coef=((1e6,), (-1e6,), (0.0,)),
        intercept=(0.0, 0.0, 0.0),
        max_tokens=16,
    )
    probabilities = head.probabilities([1e6])
    assert probabilities["DISENGAGED"] == 1.0 and probabilities["INTERESTED"] == 0.0


def test_importing_the_family_loads_no_runtime() -> None:
    """ADR-0006: onnxruntime and tokenizers load in `Scorer.load()`, never at import."""
    code = (
        "import sys, intentguard.scoring.onnx_classifier, intentguard.scoring.registry; "
        "sys.exit(int(any(m in sys.modules for m in ('onnxruntime', 'tokenizers', 'torch'))))"
    )
    done = subprocess.run([sys.executable, "-c", code], check=False, capture_output=True)  # noqa: S603
    assert done.returncode == 0, done.stderr.decode()


def _tokenizer(**changes: object) -> bytes:
    document = json.loads((FIXTURE / onnx_classifier.TOKENIZER).read_bytes())
    document.update(changes)
    return json.dumps(document).encode()


# The reviewer's two tokenizers: an empty Precompiled charsmap makes `from_str` panic,
# and a Split on `(a+)+$` loads, then panics on a long run of `a` (Oniguruma's retry
# limit). A Rust panic is `pyo3_runtime.PanicException`, a BaseException.
EMPTY_CHARSMAP = _tokenizer(normalizer={"type": "Precompiled", "precompiled_charsmap": ""})
BACKTRACKING = _tokenizer(
    pre_tokenizer={
        "type": "Sequence",
        "pretokenizers": [
            {
                "type": "Split",
                "pattern": {"Regex": "(a+)+$"},
                "behavior": "Isolated",
                "invert": False,
            },
            {"type": "Whitespace"},
        ],
    }
)
TRIGGER = "Customer: " + "a" * 30 + "b please send me the details"


def test_a_tokenizer_that_panics_at_load_refuses_the_bundle() -> None:
    with pytest.raises(BundleError, match=r"^tokenizer\.json is not a tokenizer the worker"):
        _scorer(_members(tokenizer_json=EMPTY_CHARSMAP)).load()
    with pytest.raises(BundleError, match="not a tokenizer"):
        onnx_classifier.check_runtime(_members(tokenizer_json=EMPTY_CHARSMAP))


def test_a_tokenizer_that_panics_on_a_text_fails_that_text_with_a_fixed_error() -> None:
    scorer = _scorer(_members(tokenizer_json=BACKTRACKING))
    onnx_classifier.check_runtime(_members(tokenizer_json=BACKTRACKING))  # it loads
    assert 0.0 <= scorer.score("Customer: yes please send the details").score <= 1.0
    with pytest.raises(ScorerError, match=r"^the ONNX classifier's tokenizer failed on the text$"):
        scorer.score(TRIGGER)
    try:
        scorer.score(TRIGGER)
    except Exception as exc:  # what the worker's handlers catch
        assert type(exc) is ScorerError
    with pytest.raises(ScorerError):  # a research run fails on it, opt-out or not
        assess(prepare(f"Agent: Hi. {TRIGGER}, do not call me again"), scorer, PolicyParams())


def test_an_ort_format_graph_is_refused() -> None:
    model = (FIXTURE / onnx_classifier.MODEL).read_bytes()
    flatbuffer = b"\x14\x00\x00\x00ORTM" + model[8:]
    with pytest.raises(BundleError, match="ORT-format"):
        onnx_classifier.check_model([flatbuffer])
    with pytest.raises(BundleError, match="ORT-format"):
        onnx_classifier.check_model([flatbuffer[:5], flatbuffer[5:]])  # read in small chunks
    with pytest.raises(BundleError, match="ORT-format"):
        _scorer(_members(model_onnx=flatbuffer)).load()
    onnx_classifier.check_model([model])


def test_a_graph_gives_float32_rows_of_a_declared_width() -> None:
    def output(kind: str, *shape: object) -> list[SimpleNamespace]:
        return [SimpleNamespace(type=kind, shape=list(shape))]

    onnx_classifier._check_output(output("tensor(float)", "batch", 8), 8)
    for refused, match in (
        (output("tensor(double)", "batch", 8), "float32"),
        (output("tensor(float)", "batch", "dim"), "no fixed width"),
        (output("tensor(float)", "batch", 9), "gives 9 numbers"),
        (output("tensor(float)", 8), "float32"),
    ):
        with pytest.raises(BundleError, match=match):
            onnx_classifier._check_output(refused, 8)


def test_finite_embeddings_whose_scores_overflow_are_not_a_number() -> None:
    head = Head(
        labels=("DISENGAGED", "INTERESTED", "UNCERTAIN"),
        coef=((1e6, 1e6), (1e6, 1e6), (1e6, 1e6)),
        intercept=(0.0, 0.0, 0.0),
        max_tokens=16,
    )
    for embedding in ([1e305, -1e305], [1e308, 1e308]):
        with pytest.raises(NonFiniteScoreError):
            head.probabilities(embedding)


def _panic_type() -> type[BaseException]:
    """A stand-in for `pyo3_runtime.PanicException`: allow-listed by module and name."""
    panic = type("PanicException", (BaseException,), {})
    panic.__module__ = "pyo3_runtime"
    return panic


class _RaisingTokenizer:
    def __init__(self, exc: BaseException) -> None:
        self.exc = exc

    def encode(self, text: str) -> object:
        raise self.exc


def test_only_a_runtime_panic_is_the_models_failure() -> None:
    head = onnx_classifier.parse_head((FIXTURE / onnx_classifier.HEAD).read_bytes())
    encoder = onnx_classifier.OnnxEncoder(
        (FIXTURE / onnx_classifier.MODEL).read_bytes(),
        (FIXTURE / onnx_classifier.TOKENIZER).read_bytes(),
        head,
    )
    encoder._tokenizer = _RaisingTokenizer(_panic_type()("byte index 3 is not a char boundary"))  # type: ignore[assignment]
    with pytest.raises(ScorerError, match=r"tokenizer failed on the text$"):
        encoder.embed("text")
    passing = (
        BaseExceptionGroup("cancelled", [asyncio.CancelledError()]),
        KeyboardInterrupt(),
        SystemExit(1),
        type("Other", (BaseException,), {})(),
    )
    for exc in passing:
        encoder._tokenizer = _RaisingTokenizer(exc)  # type: ignore[assignment]
        with pytest.raises(type(exc)):
            encoder.embed("text")
