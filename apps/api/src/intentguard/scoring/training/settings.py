"""What a `train` config's `[train]` table says (ADR-0031): the rung and its settings,
validated by frozen models that refuse unknown keys. The H1 grid varies the base model,
`num_iterations` and `seed`; everything else has the default written here, so a
config names only what it chooses.

- `tfidf`: TF-IDF and a multinomial logistic regression, scikit-learn's.
- `setfit`: the SetFit method on this project's own code: seeded pairs, contrastive
  tuning of the encoder with a cosine-similarity loss, then a logistic-regression head
  on the tuned embeddings.
- `finetune`: the encoder and a three-label linear head trained end to end; only with
  200 or more training items, and only when the probe predicts under 30 minutes.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

TFIDF = "tfidf"
SETFIT = "setfit"
FINETUNE = "finetune"
RUNGS = (TFIDF, SETFIT, FINETUNE)


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TfidfSettings(_Frozen):
    rung: Literal["tfidf"]
    seed: int = Field(default=0, ge=0)
    ngram_max: int = Field(default=1, ge=1, le=3)
    sublinear_tf: bool = True
    min_df: int = Field(default=1, ge=1)
    c: float = Field(default=4.0, gt=0, le=1e4)
    max_iter: int = Field(default=1000, ge=10, le=100_000)


class _EncoderSettings(_Frozen):
    base_model: str = Field(min_length=1, max_length=64)
    seed: int = Field(default=0, ge=0, le=2**32 - 1)
    epochs: int = Field(default=1, ge=1, le=20)
    batch_size: int = Field(default=16, ge=2, le=256)
    learning_rate: float = Field(default=2e-5, gt=0, le=1e-2)
    warmup_proportion: float = Field(default=0.1, ge=0, le=0.5)
    # The token budget; the base model's max_seq_length when not given.
    max_tokens: int | None = Field(default=None, ge=8, le=512)
    # "auto": int8 where the base model asks for it and its val labels hold; "never": fp32.
    quantize: Literal["auto", "never"] = "auto"


class SetFitSettings(_EncoderSettings):
    rung: Literal["setfit"]
    # Pairs per training item and per side: one positive (same label) and one negative
    # (another label) each iteration.
    num_iterations: int = Field(default=20, ge=1, le=100)
    head_c: float = Field(default=1.0, gt=0, le=1e4)
    head_max_iter: int = Field(default=1000, ge=10, le=100_000)


class FinetuneSettings(_EncoderSettings):
    rung: Literal["finetune"]
    epochs: int = Field(default=3, ge=1, le=20)
    learning_rate: float = Field(default=3e-5, gt=0, le=1e-2)
    weight_decay: float = Field(default=0.01, ge=0, le=1)


TrainSettings = Annotated[
    TfidfSettings | SetFitSettings | FinetuneSettings, Field(discriminator="rung")
]
