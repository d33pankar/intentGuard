"""Why an annotation write is refused (ADR-0029, and the case items of slice 4.9): each a
problem code of its own. `services.annotation` and `services.cases` raise them, and
`datasets.services` re-exports them."""

from __future__ import annotations

from intentguard.core.errors import ConflictError, InvalidInputError
from intentguard.domain.annotation import Refusal
from intentguard.domain.cases import CASE_MAX_TEXTS, CASE_TASK_MAX_ITEMS


class TaskClosedError(ConflictError):
    code = Refusal.TASK_CLOSED.value
    title = "The annotation task is closed"


class ItemUnavailableError(ConflictError):
    code = Refusal.ITEM_UNAVAILABLE.value
    title = "The item's text was purged; it can no longer be read"


class AlreadyAnnotatedError(ConflictError):
    code = Refusal.ALREADY_ANNOTATED.value
    title = "You have already annotated this item"


class ItemCompleteError(ConflictError):
    code = Refusal.ITEM_COMPLETE.value
    title = "The item already has its two annotations"


class NotDisputedError(ConflictError):
    code = Refusal.NOT_DISPUTED.value
    title = "Only a disputed item takes an adjudication"


class TaskHasDisputesError(ConflictError):
    code = Refusal.TASK_HAS_DISPUTES.value
    title = "Disputed items wait for an adjudication"


class TaskEmptyError(InvalidInputError):
    code = "task_empty"
    title = "No communication with text matches the selection"


class TaskKindMismatchError(InvalidInputError):
    code = "task_kind_mismatch"
    title = "The task holds items of another kind"


class CaseNotWindowedError(InvalidInputError):
    code = "case_not_windowed"
    title = "A case is a window of a campaign that decides by windows"


class CaseEmptyError(InvalidInputError):
    code = "case_empty"
    title = "The case's window holds no communication"


class CaseTooLargeError(ConflictError):
    code = "case_too_large"
    title = f"A case holds at most {CASE_MAX_TEXTS} communications"


class CaseInTaskError(ConflictError):
    code = "case_in_task"
    title = "The task already holds this case"


class TaskFullError(ConflictError):
    code = "task_full"
    title = f"A case task holds at most {CASE_TASK_MAX_ITEMS:,} cases"


class AdderNotBlindError(ConflictError):
    code = "adder_not_blind"
    title = "You added this case from its decision, so another person labels it"


class CaseChangedError(ConflictError):
    code = "case_changed"
    title = "The case's texts changed since you read them; read it again"


_REFUSED: dict[Refusal, type[ConflictError]] = {
    Refusal.TASK_CLOSED: TaskClosedError,
    Refusal.ITEM_UNAVAILABLE: ItemUnavailableError,
    Refusal.ALREADY_ANNOTATED: AlreadyAnnotatedError,
    Refusal.ITEM_COMPLETE: ItemCompleteError,
    Refusal.NOT_DISPUTED: NotDisputedError,
    Refusal.TASK_HAS_DISPUTES: TaskHasDisputesError,
}


def refused(refusal: Refusal) -> ConflictError:
    """The refusal's error, to raise."""
    return _REFUSED[refusal]()


def refuse(refusal: Refusal | None) -> None:
    """Raise the refusal's error, if any."""
    if refusal is not None:
        raise refused(refusal)
