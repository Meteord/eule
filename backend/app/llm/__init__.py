"""LLM configuration, model construction and error mapping (ADR 0021, ADR 0023)."""

from app.llm.errors import (
    LLMCapabilityError,
    LLMConfigurationError,
    LLMError,
    LLMResponseError,
    LLMTimeoutError,
    LLMUpstreamError,
    LLMUsageLimitError,
    map_llm_error,
)
from app.llm.model import (
    LLMCapabilities,
    LLMCapability,
    create_llm_model,
    missing_llm_settings,
    resolve_capabilities,
)
from app.llm.service import LLMService, run_agent

__all__ = [
    "LLMCapabilities",
    "LLMCapability",
    "LLMCapabilityError",
    "LLMConfigurationError",
    "LLMError",
    "LLMResponseError",
    "LLMService",
    "LLMTimeoutError",
    "LLMUpstreamError",
    "LLMUsageLimitError",
    "create_llm_model",
    "map_llm_error",
    "missing_llm_settings",
    "resolve_capabilities",
    "run_agent",
]
