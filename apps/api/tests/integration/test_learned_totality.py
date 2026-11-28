"""The readers of stored learned numbers and of a recorded fusion block are total (slice
4.9): whatever a stored `config.learned` holds, the worker's `fusion_policy_of` fuses
(learned when the numbers validate, `average` otherwise) and never raises; whatever a
crafted export's block holds, the import's recomputation refuses it with a
`FusionRunError` (a ValueError the rules turn into a refusal), never another exception.
No database is read: the rows are unsaved."""

from __future__ import annotations

import contextlib
import uuid
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.catalog.models import Policy
from intentguard.decisions.services.fusing import fusion_policy_of
from intentguard.domain import fusion
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.research import RunPurpose
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services.rules import fusion_block_again
from intentguard.scoring.fusion_runs import FusionRunError, Settings

JUNK = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(min_value=-(10**400), max_value=10**400)
    | st.floats(allow_nan=True, allow_infinity=True)
    | st.text(max_size=8)
    | st.sampled_from(["call", "email", "form", "chat", "", "selection", "test"]),
    lambda inner: (
        st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=8), inner, max_size=4)
    ),
    max_leaves=12,
)
GOOD = {
    "schema": 1,
    "channels": ["call", "email", "form"],
    "intercept": 0.1,
    "score": {"call": 1.0, "email": 2.0, "form": 3.0},
    "presence": {"call": 0.0, "email": 0.0, "form": 0.0},
    "fitted_by": "",
}
TEXT = {
    "key": "c-call",
    "case": "c",
    "split": "val",
    "channel": "call",
    "order": 1,
    "label": "",
    "case_label": "INTERESTED",
    "score": 0.7,
    "guard": None,
}


@settings(max_examples=300, deadline=None)
@given(changes=st.dictionaries(st.sampled_from([*GOOD, "extra"]), JUNK, max_size=3), whole=JUNK)
def test_the_worker_fuses_whatever_a_stored_block_holds(
    changes: dict[str, Any], whole: object
) -> None:
    for config in ({"learned": {**GOOD, **changes}}, {"learned": whole}, whole):
        policy = Policy(fusion="learned", config=config, channel_weights={}, expected_channels=[])
        found = fusion_policy_of(policy)
        valid = fusion.learned_from_config(
            config.get("learned") if isinstance(config, dict) else None
        )
        assert found.method == (fusion.LEARNED if valid is not None else fusion.AVERAGE)


@settings(max_examples=200, deadline=None)
@given(
    field=st.sampled_from(sorted(TEXT)),
    value=JUNK,
    calibration=JUNK,
    chosen=JUNK,
    purpose=st.sampled_from([RunPurpose.SELECTION, RunPurpose.FINAL]),
)
def test_a_crafted_block_is_refused_never_raised_on(
    field: str, value: object, calibration: object, chosen: object, purpose: str
) -> None:
    texts = [{**TEXT, field: value}, {**TEXT, "key": "c-email", "channel": "email"}]
    if purpose == RunPurpose.FINAL:
        texts = [{**t, "split": "test"} for t in texts]
    selection = ExperimentRun(kind="fusion", metrics={"fusion": chosen})
    for recorded in ({"texts": texts, "calibration": calibration}, {"texts": value}, {}):
        with contextlib.suppress(FusionRunError):
            fusion_block_again(
                purpose=purpose,
                recorded=recorded,
                settings=Settings(5.0, 0.2, PolicyParams()),
                seed=1,
                run_id=uuid.uuid7(),
                selected_by=selection,
            )
