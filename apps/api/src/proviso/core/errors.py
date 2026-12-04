"""Exception hierarchy. Each class documents who is expected to handle it."""

from __future__ import annotations


class ProvisoError(Exception):
    """Base class for all Proviso errors."""


class ToolError(ProvisoError):
    """A tool rejected a call (unknown entity, invalid request).

    Returned to the calling agent as an error result; it never crashes a run.
    """


class IntegrityError(ToolError):
    """A change would break a hard data-integrity rule, e.g. refunding more than was paid.

    Raised before anything is modified, so a rejected change leaves the world untouched.
    """


class LLMError(ProvisoError):
    """A model call failed in a way that is not worth retrying (bad request, bad schema)."""


class RetryableLLMError(LLMError):
    """A model call failed in a way that may succeed later or on another model."""


class RateLimited(RetryableLLMError):
    """The provider answered 429. ``retry_after`` is in seconds when the provider said so."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class ProviderUnavailable(RetryableLLMError):
    """Timeouts, 5xx, connection failures, an open circuit, or a provider with no API key."""


class ProviderRejected(RetryableLLMError):
    """HTTP 401/403/404: this provider will not serve us (bad key, no access, unknown model).

    Retrying the same model is pointless; another provider may well work.
    """


class BudgetExceeded(RetryableLLMError):
    """Our own daily request budget for a model is used up.

    Retrying the same model is pointless; the gateway moves on to a fallback model.
    """


class CassetteMiss(LLMError):
    """Replay mode was requested but no recording exists for this exact request."""
