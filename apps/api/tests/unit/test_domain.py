from dataclasses import FrozenInstanceError

import pytest

from intentguard.domain.labels import DecisionStatus, EngineResolution, Label
from intentguard.scoring.protocol import ScoreResult


def test_labels_are_the_documented_vocabulary() -> None:
    assert {label.value for label in Label} == {"INTERESTED", "UNCERTAIN", "DISENGAGED"}
    assert EngineResolution.NOT_CONTACTED.value == "Not contacted"
    assert set(DecisionStatus) == {DecisionStatus.DECIDED, DecisionStatus.REQUIRES_REVIEW}


def test_score_result_is_immutable_with_safe_defaults() -> None:
    result = ScoreResult(score=0.7, verdict="fixed 0.70")
    assert result.prompt == () and result.details == {}
    with pytest.raises(FrozenInstanceError):
        result.score = 0.1  # type: ignore[misc]
