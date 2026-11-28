"""Build the few-kilobyte `onnx_classifier` fixture bundle's members (ADR-0031).

    cd apps/api && uv run --group train python tests/fixtures/onnx_classifier/build.py

A BERT encoder of one layer and eight dimensions, initialized with a fixed seed (no
download), and a word-level tokenizer of the words in `WORDS`, exported through the
same code `manage.py train` exports with (`scoring.training.encoders`: mean pooling,
L2 normalization, zeros for the token type ids, opset 17). The head is chosen by hand
so that the three probabilities move with the text. `expected.json` holds what the
torch model gives for `TEXTS`, so `tests/unit/test_onnx_classifier.py` checks the
worker's ONNX scorer against torch in CI, which has no torch.

The members are written beside this script; the test zips them with
`scoring.bundles.bundle_bytes`. Building again with the same packages writes the same
files.
"""

from __future__ import annotations

import sys
from pathlib import Path

from intentguard.domain.decisions import PolicyParams
from intentguard.scoring import bundles, onnx_classifier
from intentguard.scoring.artifacts import HubArtifact
from intentguard.scoring.onnx_classifier import Head
from intentguard.scoring.training import encoders
from intentguard.scoring.training.base_models import BaseModel, Snapshot
from intentguard.scoring.training.tfidf import compact_json

HERE = Path(__file__).resolve().parent
SEED = 7
DIM = 8
MAX_TOKENS = 16
SPECIALS = ("[PAD]", "[UNK]", "[CLS]", "[SEP]")
WORDS = (
    *("agent", "customer", "yes", "no", "please", "send", "details", "call", "me"),
    *("later", "not", "interested", "thanks", "maybe", "next", "week", "stop", "the"),
    *("brochure", "upgrade", "sure", "sounds", "good", "bye"),
)
TEXTS = (
    "Customer: yes please send the details",
    "Customer: no thanks not interested",
    "Customer: maybe call me next week",
    "Customer: words the tokenizer never saw",
    "",
)


def tokenizer_json() -> bytes:
    from tokenizers import Tokenizer, models, normalizers, pre_tokenizers, processors

    vocab = {token: index for index, token in enumerate((*SPECIALS, *WORDS))}
    tokenizer = Tokenizer(models.WordLevel(vocab, unk_token="[UNK]"))
    tokenizer.normalizer = normalizers.Lowercase()
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    tokenizer.post_processor = processors.TemplateProcessing(
        single="[CLS] $A [SEP]", special_tokens=[("[CLS]", 2), ("[SEP]", 3)]
    )
    return (tokenizer.to_str() + "\n").encode()


def session(tokenizer: bytes) -> encoders.Session:
    import torch
    from transformers import BertConfig, BertModel

    torch.manual_seed(SEED)
    config = BertConfig(
        vocab_size=len(SPECIALS) + len(WORDS),
        hidden_size=DIM,
        num_hidden_layers=1,
        num_attention_heads=2,
        intermediate_size=16,
        max_position_embeddings=MAX_TOKENS,
        attn_implementation="eager",
    )
    encoder = BertModel(config, add_pooling_layer=False).eval()
    tokens = encoders.Tokens(tokenizer, max_tokens=MAX_TOKENS, pad_token="[PAD]")
    fixture = BaseModel(
        key="fixture",
        artifact=HubArtifact(repo_id="fixture/tiny-bert", revision="0" * 40, files=()),
        licence="Apache-2.0",
        int8=False,
    )
    snapshot = Snapshot(fixture, HERE, normalize=True, max_tokens=MAX_TOKENS, pad_token="[PAD]")
    embedder = encoders._embedder_class()(encoder, normalize=True)
    return encoders.Session(embedder, tokens, snapshot, MAX_TOKENS)


def head() -> Head:
    coef = (
        tuple(round(((3 * j) % 7 - 3) * 0.9, 3) for j in range(DIM)),
        tuple(round(((5 * j) % 7 - 3) * -1.1, 3) for j in range(DIM)),
        tuple(round(((2 * j) % 5 - 2) * 0.7, 3) for j in range(DIM)),
    )
    return Head(
        labels=("DISENGAGED", "INTERESTED", "UNCERTAIN"),
        coef=coef,
        intercept=(-1.5, 1.4, 0.9),
        max_tokens=MAX_TOKENS,
    )


def main() -> int:
    tokenizer = tokenizer_json()
    loaded = session(tokenizer)
    classifier = head()
    model = encoders.export_onnx(loaded, HERE / onnx_classifier.MODEL)
    exported = encoders.onnx_encoder(model, loaded.tokens, classifier)
    parity = encoders.compare(
        classifier, encoders.TorchEncoder(loaded), exported, TEXTS, PolicyParams()
    )
    if not encoders.parity_passed({"fixture": parity}):
        sys.stderr.write(f"the fixture's export differs from torch: {parity}\n")
        return 1
    trained = encoders.TorchEncoder(loaded)
    expected = {
        text: classifier.probabilities(trained.embed(onnx_classifier.prepare(text)))
        for text in TEXTS
    }
    manifest = bundles.Manifest(
        family=onnx_classifier.FAMILY,
        base_model="fixture/tiny-bert",
        config={"builder": "tests/fixtures/onnx_classifier/build.py", "seed": SEED},
    )
    (HERE / onnx_classifier.TOKENIZER).write_bytes(tokenizer)
    (HERE / onnx_classifier.HEAD).write_bytes(encoders.head_bytes(classifier))
    (HERE / bundles.MANIFEST).write_bytes(bundles.manifest_bytes(manifest))
    (HERE / "expected.json").write_bytes(compact_json(expected))
    sys.stdout.write(f"model.onnx {len(model)} bytes; parity {parity.describe()}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
