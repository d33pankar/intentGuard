"""Shadow scoring (ADR-0032) as pure rules: which communications a rule samples, the
names a shadow job and its evidence text go by, and the vocabulary of a replayed
decision.

A shadow rule scores a sample of a campaign's live communications with another model
version beside the one that decides. Sampling hashes the communication's id with the
rule's, so the same communication is always in or out of the same rule's sample: a
retried scoring job, or the job itself when it runs, answers as the deferral did.
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Final

SHADOW_LIMIT: Final = 3  # enabled rules per campaign
SAMPLE_MIN: Final = 1
SAMPLE_MAX: Final = 100
_BUCKETS: Final = 100

# A replayed decision's outcome: the engine's three answers.
CONTINUE: Final = "continue"
STOP: Final = "stop"
REVIEW: Final = "review"
OUTCOMES: Final = (CONTINUE, STOP, REVIEW)
# Every change of outcome, the costly one first: a customer the active model would keep
# contacting whom the candidate would stop.
TRANSITIONS: Final = (
    (CONTINUE, STOP),
    (STOP, CONTINUE),
    (CONTINUE, REVIEW),
    (STOP, REVIEW),
    (REVIEW, STOP),
    (REVIEW, CONTINUE),
)


def samples_in(communication_id: uuid.UUID, rule_id: uuid.UUID, percent: int) -> bool:
    """Whether the rule's sample of `percent` in 100 takes the communication: the first
    eight bytes of SHA-256 over the two ids, modulo 100, below `percent`."""
    if not SAMPLE_MIN <= percent <= SAMPLE_MAX:
        msg = f"a sample is {SAMPLE_MIN} to {SAMPLE_MAX} percent"
        raise ValueError(msg)
    digest = hashlib.sha256(f"{rule_id}:{communication_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") % _BUCKETS < percent


def job_key(
    communication_id: uuid.UUID, model_version_id: uuid.UUID, prompt_style: str = ""
) -> str:
    """A shadow job's key, its lock and its queueing lock: one job per communication, model
    version and prompt style, which is what makes a shadow row unique
    (`uniq_shadowassessment_model_style`). A model that takes no style (an LLM, a tfidf
    bundle) has the style `''`, whose key has no suffix: a live rule's job and a backfill's
    share it, so they queue one job between them."""
    key = f"shadow:{communication_id}:{model_version_id}"
    return f"{key}:{prompt_style}" if prompt_style else key


def evidence_key(shadow_id: uuid.UUID) -> str:
    """Where a shadow assessment's evidence text lives in its communication's
    `evidence_text`, beside the assessments' (keyed by their bare ids)."""
    return f"shadow:{shadow_id}"


def outcome_of(*, in_review: bool, to_stop: bool | None) -> str:
    """A decision's outcome: in review, or decided to stop or to continue."""
    if in_review:
        return REVIEW
    return STOP if to_stop else CONTINUE
