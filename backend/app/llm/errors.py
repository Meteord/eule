"""Application errors for LLM access and PydanticAI exception mapping (ADR 0021, ADR 0023)."""

from __future__ import annotations

from pydantic_ai.exceptions import (
    AgentRunError,
    ModelAPIError,
    ModelConnectionError,
    ModelEmptyResponseError,
    ModelFeatureUnsupportedError,
    ModelHTTPError,
    ModelInvalidResponseError,
    ModelQuotaExceededError,
    ModelRateLimitError,
    ModelRequestTimeout,
    ModelTimeoutError,
    OutputTokenLimitExceeded,
    RunTimedOut,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
)


class LLMError(RuntimeError):
    """Base error for LLM configuration and request failures."""


class LLMConfigurationError(LLMError):
    """The LLM is not configured or cannot be constructed."""


class LLMCapabilityError(LLMConfigurationError):
    """The configured model lacks a required capability profile feature."""


class LLMUpstreamError(LLMError):
    """The LLM provider failed to complete a request."""


class LLMTimeoutError(LLMUpstreamError):
    """An LLM request timed out."""


class LLMUsageLimitError(LLMUpstreamError):
    """A provider rate/quota limit or the configured usage budget was exhausted."""


class LLMResponseError(LLMUpstreamError):
    """The provider returned a malformed, empty or truncated response."""


def map_llm_error(exc: BaseException) -> LLMError | None:
    """Translate PydanticAI/provider exceptions into Eule LLM errors.

    Messages are fixed and intentionally omit provider response bodies, prompts
    and credentials. Unknown exceptions return ``None`` so callers can re-raise
    programming errors unchanged.
    """

    if isinstance(exc, LLMError):
        return exc
    if isinstance(exc, ModelFeatureUnsupportedError):
        return LLMCapabilityError(
            "The configured LLM model does not support the requested capability."
        )
    if isinstance(exc, (UsageLimitExceeded, ModelRateLimitError, ModelQuotaExceededError)):
        return LLMUsageLimitError("LLM usage limit exceeded")
    if isinstance(exc, (ModelTimeoutError, ModelRequestTimeout, RunTimedOut, TimeoutError)):
        return LLMTimeoutError("LLM request timed out")
    if isinstance(exc, ModelHTTPError):
        return LLMUpstreamError(f"LLM provider returned HTTP {exc.status_code}")
    if isinstance(
        exc,
        (
            ModelInvalidResponseError,
            ModelEmptyResponseError,
            OutputTokenLimitExceeded,
            UnexpectedModelBehavior,
        ),
    ):
        return LLMResponseError("LLM provider returned an invalid response")
    if isinstance(exc, ModelConnectionError):
        return LLMUpstreamError("LLM provider connection failed")
    if isinstance(exc, ModelAPIError):
        return LLMUpstreamError("LLM provider request failed")
    if isinstance(exc, AgentRunError):
        return LLMUpstreamError("LLM request failed")
    if isinstance(exc, ConnectionError):
        return LLMUpstreamError("LLM provider connection failed")
    return None
