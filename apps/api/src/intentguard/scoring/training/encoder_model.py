"""A trained encoder and its head (ADR-0031): what the `setfit` and `finetune` rungs
return, scoring in process with torch and exporting an `onnx_classifier` bundle's
members.

The export writes the fp32 graph, checks parity against the model as trained (labels
equal and probabilities within 1e-4 on train and val, every text scored one at a
time as the worker scores) and refuses the export otherwise. When the base model asks
for int8 (the multilingual one) and the config allows it, the graph is quantized and
kept int8 only when its val labels equal the fp32 graph's; how far its probabilities
moved is recorded either way.
"""

from __future__ import annotations

import hashlib
import platform
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from intentguard.domain.decisions import PolicyParams
from intentguard.scoring import onnx_classifier
from intentguard.scoring.onnx_classifier import Head
from intentguard.scoring.protocol import Scorer
from intentguard.scoring.training import encoders
from intentguard.scoring.training.data import TRAIN, VAL, TrainingData, TrainingError
from intentguard.scoring.training.protocol import Export

FP32_FILE = "model.fp32.onnx"
INT8_FILE = "model.int8.onnx"


@dataclass
class TrainedEncoder:
    session: encoders.Session
    head: Head
    quantize: bool  # try int8, kept only when the val labels hold
    figures: Mapping[str, object] = field(default_factory=dict)
    family: str = onnx_classifier.FAMILY
    _digests: dict[str, str] = field(default_factory=dict, repr=False)

    @property
    def base_model(self) -> str:
        return self.session.snapshot.model.pin

    def details(self) -> Mapping[str, object]:
        """What training did, and digests of what it made: the head's numbers and the
        tuned encoder's weights, so two runs can be compared weight for weight."""
        if not self._digests:
            self._digests = {
                "head_sha256": hashlib.sha256(encoders.head_bytes(self.head)).hexdigest(),
                "encoder_sha256": encoders.state_sha256(self.session),
            }
        return {
            **self.figures,
            "max_tokens": self.head.max_tokens,
            "dim": self.head.dim,
            **self._digests,
        }

    def scorer(self, *, name: str, version: str) -> Scorer:
        return encoders.in_process_scorer(self.session, self.head, name=name, version=version)

    def export(self, workdir: Path, data: TrainingData, params: PolicyParams) -> Export:
        fp32 = encoders.export_onnx(self.session, workdir / FP32_FILE)
        exported = encoders.onnx_encoder(fp32, self.session.tokens, self.head)
        trained = encoders.TorchEncoder(self.session)
        texts = data.texts()
        parity = {
            split: encoders.compare(self.head, trained, exported, texts[split], params)
            for split in (TRAIN, VAL)
        }
        report = {split: agreement.describe() for split, agreement in parity.items()}
        if not encoders.parity_passed(parity):
            msg = f"the ONNX export differs from the trained model: {report}"
            raise TrainingError(msg)
        model, quantization = fp32, self._quantized(workdir, exported, texts[VAL], params)
        if quantization.get("kept"):
            model = (workdir / INT8_FILE).read_bytes()
        members = {
            onnx_classifier.MODEL: model,
            onnx_classifier.TOKENIZER: self.session.tokens.raw,
            onnx_classifier.HEAD: encoders.head_bytes(self.head),
        }
        checks = {
            "parity": {**report, "tolerance": encoders.PARITY_TOLERANCE, "passed": True},
            "quantization": quantization,
            "onnx": {
                "opset": encoders.OPSET,
                "inputs": [onnx_classifier.INPUT_IDS, onnx_classifier.ATTENTION_MASK],
                "precision": "int8" if quantization.get("kept") else "fp32",
                "fp32_bytes": len(fp32),
                "bytes": len(model),
            },
        }
        return Export(members=members, checks=checks)

    def _quantized(
        self,
        workdir: Path,
        exported: onnx_classifier.OnnxEncoder,
        val: Sequence[str],
        params: PolicyParams,
    ) -> dict[str, object]:
        if not self.quantize:
            return {"tried": False}
        int8 = encoders.quantize_int8(workdir / FP32_FILE, workdir / INT8_FILE)
        quantized = encoders.onnx_encoder(int8, self.session.tokens, self.head)
        agreement = encoders.compare(self.head, exported, quantized, val, params)
        kept = agreement.labels_equal and agreement.band_labels_equal
        return {
            "tried": True,
            "method": "onnxruntime quantize_dynamic, QInt8 weights",
            "val": agreement.describe(),
            "kept": kept,
            "bytes": len(int8),
            # int8 kernels differ by CPU (an x86 worker's U8S8 path can saturate where
            # this one does not): the labels were compared on this machine.
            "gated_on": {"machine": platform.machine(), "processor": platform.processor()},
        }
