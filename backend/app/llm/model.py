"""PydanticAI model construction and capability profiles for OpenAI-compatible APIs."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from openai import AsyncOpenAI
from pydantic_ai import ModelProfile, ModelSettings
from pydantic_ai.models import Model
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai_compatible import OpenAICompatibleProvider

from app.core.config import Settings
from app.llm.errors import LLMConfigurationError

PROVIDER_NAME = "openai_compatible"
REQUIRED_SETTINGS: tuple[str, ...] = (
    "EULE_LLM_BASE_URL",
    "EULE_LLM_API_KEY",
    "EULE_LLM_MODEL",
)


class LLMCapability(StrEnum):
    """Model capabilities that must be checked before using an LLM feature."""

    TOOL_CALLING = "tool_calling"
    STRUCTURED_OUTPUT = "structured_output"


@dataclass(frozen=True, slots=True)
class LLMCapabilities:
    """Resolved capabilities of the configured model."""

    tool_calling: bool
    structured_output: bool

    def supports(self, capability: LLMCapability) -> bool:
        return bool(getattr(self, capability.value))


def missing_llm_settings(settings: Settings | None) -> tuple[str, ...]:
    """Return missing EULE_LLM_* variables, in stable order."""

    if settings is None:
        return REQUIRED_SETTINGS
    missing: list[str] = []
    if settings.llm_base_url is None:
        missing.append("EULE_LLM_BASE_URL")
    if settings.llm_api_key is None:
        missing.append("EULE_LLM_API_KEY")
    if settings.llm_model is None:
        missing.append("EULE_LLM_MODEL")
    return tuple(missing)


def _profile_overrides(settings: Settings) -> ModelProfile | None:
    overrides: ModelProfile = {}
    if settings.llm_supports_tools is not None:
        overrides["supports_tools"] = settings.llm_supports_tools
    if settings.llm_supports_structured_output is not None:
        overrides["supports_json_schema_output"] = settings.llm_supports_structured_output
    return overrides or None


def resolve_capabilities(model: Model, settings: Settings) -> LLMCapabilities:
    """Derive supported capabilities from PydanticAI's profile plus explicit overrides."""

    profile = model.profile
    tool_calling = (
        settings.llm_supports_tools
        if settings.llm_supports_tools is not None
        else bool(profile.get("supports_tools", True))
    )
    if settings.llm_supports_structured_output is not None:
        structured_output = settings.llm_supports_structured_output
    else:
        mode = profile.get("default_structured_output_mode", "tool")
        if mode == "native":
            structured_output = bool(profile.get("supports_json_schema_output", False))
        elif mode == "prompted":
            structured_output = bool(profile.get("supports_text_output", True))
        else:
            # Tool-mode structured output sends an output tool, so it needs tool support.
            structured_output = tool_calling
    return LLMCapabilities(
        tool_calling=tool_calling,
        structured_output=structured_output,
    )


def create_llm_model(
    settings: Settings,
    *,
    client: AsyncOpenAI | None = None,
) -> tuple[OpenAIChatModel, AsyncOpenAI]:
    """Construct an explicit chat-completions model for an OpenAI-compatible endpoint.

    Returns the model together with the SDK client that carries the configured
    transport timeout and retry bound. ``client`` can be injected for tests or
    custom transports; the caller then owns its lifecycle.
    """

    missing = missing_llm_settings(settings)
    if missing:
        raise LLMConfigurationError("LLM is not configured; set " + ", ".join(missing))
    assert settings.llm_base_url is not None
    assert settings.llm_api_key is not None
    assert settings.llm_model is not None

    resolved_client = client or AsyncOpenAI(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key.get_secret_value(),
        timeout=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
    )
    provider = OpenAICompatibleProvider(
        PROVIDER_NAME,
        openai_client=resolved_client,
        profile=_profile_overrides(settings),
    )
    model = OpenAIChatModel(
        settings.llm_model,
        provider=provider,
        settings=ModelSettings(max_tokens=settings.llm_max_output_tokens),
    )
    return model, resolved_client
