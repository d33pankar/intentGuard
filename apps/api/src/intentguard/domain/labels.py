"""The stable vocabulary of the WTS decision (spec sections 2.3 and 8.1)."""

from __future__ import annotations

from enum import StrEnum


class Label(StrEnum):
    """Model-level intent label for one communication."""

    INTERESTED = "INTERESTED"
    UNCERTAIN = "UNCERTAIN"
    DISENGAGED = "DISENGAGED"


class EngineResolution(StrEnum):
    """User-facing product-level state. `NOT_CONTACTED` is derived from
    contact history and is never a model output."""

    INTERESTED = "Interested"
    NOT_INTERESTED = "Not interested"
    NOT_CONTACTED = "Not contacted"


class DecisionStatus(StrEnum):
    DECIDED = "DECIDED"
    REQUIRES_REVIEW = "REQUIRES_REVIEW"


class DecisionSource(StrEnum):
    """Who wrote a decision version (ADR-0018): the engine, or a human whose verdict
    (`review`) or override is a new version that names the one it supersedes."""

    ENGINE = "engine"
    REVIEW = "review"
    OVERRIDE = "override"
