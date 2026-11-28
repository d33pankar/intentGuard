"""How an LLM call ends when it gives no answer (ADR-0036).

Every error has a fixed `code` (what a communication's `error` field and a log line
keep), a fixed `title`, and says whether the job may run again (`retryable`), how often
at most (`retry_limit`, retries after the first run; none: the job's own budget) and
when (`retry_after`, from the provider's `Retry-After`, capped; the job's backoff is the
floor). None carries the provider's error body, the request, the URL or the key: an
error is made from an outcome alone.

- A refusal before the call (`LlmRefusedError`): nothing was sent and no call row is
  written. A person's refusals (no consent for the host, a revoked credential, the day's
  cap) are final: running again changes nothing until a person does, and
  `retry_failed_scoring` runs it then. An operator's (the feature off, a host the
  allowlist no longer lists, a job on a queue that may not call out) retry with backoff,
  up to the job's runs: a redeploy that lost a setting heals itself.
- A call that was made and failed: refused by the model, an auth failure, or a status
  no retry can fix (a 3xx, a 400, 404, 413, 415, 422: `llm_rejected`) are final; rate
  limited, a timeout, a provider error (408, 425, 5xx) or a transport failure retry; an
  answer that breaks the schema retries once.
"""

from __future__ import annotations

from typing import ClassVar

from intentguard.scoring.protocol import ScorerError

LLM_QUEUE = "llm"  # the queue whose worker may call a provider (ADR-0036)


class LlmCallError(ScorerError):
    """An LLM call that gave no answer the pipeline can use."""

    code: ClassVar[str] = "llm_error"
    title = "The LLM provider failed"
    retryable: bool = True
    retry_limit: ClassVar[int | None] = None

    def __init__(self, retry_after: float | None = None) -> None:
        super().__init__(self.title)
        self.retry_after = retry_after


class LlmRefusedError(LlmCallError):
    """A check before the call refused it: nothing was sent."""

    code: ClassVar[str] = "llm_refused_before_call"
    title = "The LLM call was refused before anything was sent"
    retryable: bool = False


class LlmConsentMissingError(LlmRefusedError):
    code: ClassVar[str] = "llm_consent_missing"
    title = "No owner has consented to sending text to this host"


class LlmCredentialRevokedError(LlmRefusedError):
    code: ClassVar[str] = "llm_credential_revoked"
    title = "The LLM credential is revoked"


class LlmDailyCapReachedError(LlmRefusedError):
    code: ClassVar[str] = "llm_daily_cap_reached"
    title = "The LLM credential reached its daily request cap"


class LlmPromptVersionError(LlmRefusedError):
    code: ClassVar[str] = "llm_prompt_version"
    title = "The model version's prompt is not one this build has"


class LlmHostNotAllowedError(LlmRefusedError):
    """The operator's: retried, so a redeploy that lost a host heals itself."""

    code: ClassVar[str] = "llm_host_not_allowed"
    title = "The operator's allowlist no longer lists the credential's host"
    retryable: bool = True


class LlmUnavailableError(LlmRefusedError):
    """The operator's: retried, so a redeploy that lost `CREDENTIALS_KEYS` heals itself."""

    code: ClassVar[str] = "llm_unavailable"
    title = "LLM scorers are not configured on this server"
    retryable: bool = True


class LlmWrongQueueError(LlmRefusedError):
    """A remote version's job on a queue whose worker may not call out: it runs again on
    the `llm` queue (`retry_queue`), never here."""

    code: ClassVar[str] = "llm_wrong_queue"
    title = "An LLM version's job ran on a queue that may not call a provider"
    retryable: bool = True
    retry_queue: ClassVar[str] = LLM_QUEUE


class LlmProviderRefusalError(LlmCallError):
    """The model declined to answer (a refusal in its reply)."""

    code: ClassVar[str] = "llm_refused"
    title = "The LLM declined to answer"
    retryable: bool = False


class LlmAuthError(LlmCallError):
    code: ClassVar[str] = "llm_auth"
    title = "The LLM provider refused the credential"
    retryable: bool = False


class LlmRateLimitedError(LlmCallError):
    code: ClassVar[str] = "llm_rate_limited"
    title = "The LLM provider is rate limiting this credential"


class LlmTimeoutError(LlmCallError):
    code: ClassVar[str] = "llm_timeout"
    title = "The LLM provider did not answer in time"


class LlmInvalidOutputError(LlmCallError):
    """Retried once: a model at temperature 0 that broke the schema twice will again."""

    code: ClassVar[str] = "llm_invalid_output"
    title = "The LLM's answer broke its schema"
    retry_limit: ClassVar[int | None] = 1


class LlmProviderError(LlmCallError):
    code: ClassVar[str] = "llm_error"
    title = "The LLM provider failed"


class LlmRejectedError(LlmProviderError):
    """A status no retry fixes (a 3xx, never followed; a 400, 404, 413, 415, 422)."""

    code: ClassVar[str] = "llm_rejected"
    title = "The LLM provider rejected the request"
    retryable: bool = False


# The adapter's outcome -> the error a call with that outcome ends with.
OUTCOME_ERRORS: dict[str, type[LlmCallError]] = {
    "invalid_output": LlmInvalidOutputError,
    "refused": LlmProviderRefusalError,
    "rate_limited": LlmRateLimitedError,
    "auth": LlmAuthError,
    "timeout": LlmTimeoutError,
    "error": LlmProviderError,
}


def error_for(
    outcome: str, retry_after: float | None = None, *, retryable: bool = True
) -> LlmCallError:
    """The error of a call that ended with `outcome` (anything but `ok`); an `error` the
    adapter called not retryable (a status no retry fixes) is `llm_rejected`."""
    if outcome == "error" and not retryable:
        return LlmRejectedError(retry_after)
    return OUTCOME_ERRORS.get(outcome, LlmProviderError)(retry_after)
