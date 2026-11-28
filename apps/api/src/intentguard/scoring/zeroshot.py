"""Zero-shot NLI scorer: an entailment model judges which of two hypotheses the
customer's words support; the entailment mass on the "interested" hypothesis
is the score (prototype port, same prompt styles).

Runs the ONNX export of MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli on CPU
through ONNX Runtime, so the worker never imports torch (ADR-0006). The
artifact is pinned to a commit of the Hub repository that holds the export.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from intentguard.domain.text import collapse_whitespace
from intentguard.scoring.artifacts import HubArtifact
from intentguard.scoring.protocol import ScorerError, ScoreResult

NAME = "zeroshot"
VERSION = "zeroshot-deberta-v3-base-mnli-fever-anli-onnx-v1"
KIND = "onnx"
LABEL = "Zero-shot NLI (DeBERTa-v3, ONNX)"
DESCRIPTION = (
    "NLI zero-shot classification with a selectable hypothesis prompt. Smarter on "
    "polite deflection; slower, and the worker downloads about 740 MB on first use."
)

# Transformers.js export of MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli, pinned by commit.
MODEL_REPO = "Xenova/DeBERTa-v3-base-mnli-fever-anli"
MODEL_REVISION = "72a1ce83a0144efaf828b3c3844320a61197a53d"
ONNX_FILE = "onnx/model.onnx"  # fp32; "onnx/model_quantized.onnx" is the int8 variant
ARTIFACT = HubArtifact(
    repo_id=MODEL_REPO,
    revision=MODEL_REVISION,
    files=("config.json", "tokenizer.json", ONNX_FILE),
)
MAX_CHARS = 2000
MAX_TOKENS = 512
PADDING = "[PAD]"  # the tokenizer's padding symbol


@dataclass(frozen=True, slots=True)
class PromptStyle:
    """How intent is phrased to the NLI model: a template and the two labels."""

    id: str
    label: str
    description: str
    template: str
    interested: str
    disengaged: str

    def hypotheses(self) -> tuple[str, str]:
        return (
            self.template.format(label=self.interested),
            self.template.format(label=self.disengaged),
        )


_DIRECT_INTERESTED = (
    "actively moving things forward by asking the agent questions, requesting "
    "materials, or agreeing to a follow-up the agent will perform"
)
_DIRECT_DISENGAGED = (
    "ending the conversation and leaving all follow-up to themselves with no firm commitment"
)

PROMPT_STYLES: dict[str, PromptStyle] = {
    "direct": PromptStyle(
        id="direct",
        label="Direct",
        description="Plain hypotheses about who owns the follow-up. Best measured accuracy.",
        template="This customer is {label}.",
        interested=_DIRECT_INTERESTED,
        disengaged=_DIRECT_DISENGAGED,
    ),
    "literal": PromptStyle(
        id="literal",
        label="Literal commitment",
        description=(
            "Strict bar: is the customer committing to the offer itself? Auto-stops "
            "engaged-but-hedged callers. Compare, don't deploy."
        ),
        template="This customer is {label}.",
        interested=(
            "saying yes to the offer itself by requesting it, agreeing to sign up, "
            "or confirming a next step"
        ),
        disengaged=(
            "saying no to the offer, putting off the decision, or merely answering "
            "an unrelated question"
        ),
    ),
    "role": PromptStyle(
        id="role",
        label="Role-framed (experimental)",
        description=(
            "Role-based framing ('as an expert analyst...'). Measured worse on polite "
            "brush-offs. Compare, don't assume."
        ),
        template=(
            "As an expert sales-conversation analyst, my assessment is that this "
            "customer is {label}."
        ),
        interested=_DIRECT_INTERESTED,
        disengaged=_DIRECT_DISENGAGED,
    ),
}
DEFAULT_PROMPT_STYLE = "direct"


def behaviour(prompt_style: str | None) -> dict[str, object]:
    """What defines this scorer's scores for a prompt style (ADR-0028): the pinned
    artifact, the style's hypotheses and the input limits."""
    style = PROMPT_STYLES[prompt_style or DEFAULT_PROMPT_STYLE]
    return {
        "artifact": {
            "repo_id": ARTIFACT.repo_id,
            "revision": ARTIFACT.revision,
            "files": list(ARTIFACT.files),
        },
        "prompt": {
            "template": style.template,
            "interested": style.interested,
            "disengaged": style.disengaged,
        },
        "max_chars": MAX_CHARS,
        "max_tokens": MAX_TOKENS,
    }


class NliSession(Protocol):
    """The part of the model the scorer needs: entailment logits per hypothesis."""

    def entailment_logits(self, premise: str, hypotheses: Sequence[str]) -> list[float]: ...


class OnnxNliSession:
    """ONNX Runtime session plus the fast tokenizer, built from the pinned artifact."""

    def __init__(self, paths: dict[str, Path]) -> None:
        # Lazy imports: these packages exist only where models run (ADR-0006).
        import json

        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self._np = np
        config = json.loads(paths["config.json"].read_text())
        self._entailment = int(config["label2id"]["entailment"])
        self._tokenizer = Tokenizer.from_file(str(paths["tokenizer.json"]))
        self._tokenizer.enable_truncation(MAX_TOKENS, strategy="only_first")
        pad_id = self._tokenizer.token_to_id(PADDING)
        self._tokenizer.enable_padding(
            pad_id=pad_id if pad_id is not None else 0, pad_token=PADDING
        )
        options = ort.SessionOptions()
        options.log_severity_level = 3
        self._session = ort.InferenceSession(
            str(paths[ONNX_FILE]), options, providers=["CPUExecutionProvider"]
        )
        self._inputs = {i.name for i in self._session.get_inputs()}

    def entailment_logits(self, premise: str, hypotheses: Sequence[str]) -> list[float]:
        np = self._np
        encodings = self._tokenizer.encode_batch([(premise, h) for h in hypotheses])
        feed: dict[str, Any] = {
            "input_ids": np.array([e.ids for e in encodings], dtype=np.int64),
            "attention_mask": np.array([e.attention_mask for e in encodings], dtype=np.int64),
        }
        if "token_type_ids" in self._inputs:
            feed["token_type_ids"] = np.array([e.type_ids for e in encodings], dtype=np.int64)
        logits = self._session.run(None, feed)[0]
        return [float(row[self._entailment]) for row in logits]


def default_session() -> NliSession:
    return OnnxNliSession(ARTIFACT.fetch())


def softmax(values: Sequence[float]) -> list[float]:
    top = max(values)
    weights = [math.exp(v - top) for v in values]
    total = sum(weights)
    return [w / total for w in weights]


class ZeroShotScorer:
    name = NAME
    version = VERSION
    kind = KIND
    remote = False  # scores in this process: the text goes nowhere

    def __init__(
        self,
        prompt_style: str = DEFAULT_PROMPT_STYLE,
        *,
        session_factory: Callable[[], NliSession] = default_session,
    ) -> None:
        if prompt_style not in PROMPT_STYLES:
            msg = f"Unknown prompt style {prompt_style!r}"
            raise ValueError(msg)
        self.prompt_style: str | None = prompt_style
        self._style = PROMPT_STYLES[prompt_style]
        self._session_factory = session_factory
        self._session: NliSession | None = None

    def load(self) -> None:
        if self._session is None:
            self._session = self._session_factory()

    def score(self, text: str) -> ScoreResult:
        self.load()
        assert self._session is not None  # noqa: S101 - established by load()
        premise = collapse_whitespace(text)[:MAX_CHARS]
        hyp_interested, hyp_disengaged = self._style.hypotheses()
        try:
            logits = self._session.entailment_logits(premise, [hyp_interested, hyp_disengaged])
        except Exception as exc:
            raise ScorerError(f"zero-shot inference failed: {type(exc).__name__}") from exc
        p_interested, p_disengaged = softmax(logits)
        verdict = f"Zero-shot P(interested)={p_interested:.2f} vs P(disengaged)={p_disengaged:.2f}"
        return ScoreResult(
            score=p_interested,
            verdict=verdict,
            prompt=(hyp_interested, hyp_disengaged),
            details={"p_interested": p_interested, "p_disengaged": p_disengaged},
        )
