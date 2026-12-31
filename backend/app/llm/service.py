"""Configured LLM service and agent wiring helpers (ADR 0021, ADR 0023)."""

from __future__ import annotations

from typing import Any

from openai import AsyncOpenAI
from pydantic_ai import Agent, AgentRunResult, ModelSettings, UsageLimits
from pydantic_ai.models import Model

from app.core.config import Settings
from app.llm.errors import LLMCapabilityError, LLMConfigurationError, map_llm_error
from app.llm.model import (
    LLMCapabilities,
    LLMCapability,
    create_llm_model,
    missing_llm_settings,
    resolve_capabilities,
)


class LLMService:
    """Owns EULE_LLM_* configuration and constructs the PydanticAI model on demand."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        openai_client: AsyncOpenAI | None = None,
    ) -> None:
        self._settings = settings
        self._injected_client = openai_client
        self._owned_client: AsyncOpenAI | None = None
        self._model: Model | None = None
        self._capabilities: LLMCapabilities | None = None

    @property
    def configured(self) -> bool:
        return not self.missing_configuration()

    @property
    def model_name(self) -> str | None:
        return self._settings.llm_model if self._settings is not None else None

    def missing_configuration(self) -> tuple[str, ...]:
        """Return missing EULE_LLM_* variables required to use the LLM."""

        return missing_llm_settings(self._settings)

    def _require_settings(self) -> Settings:
        missing = self.missing_configuration()
        if missing:
            raise LLMConfigurationError("LLM is not configured; set " + ", ".join(missing))
        assert self._settings is not None
        return self._settings

    def require_model(self) -> Model:
        """Return the configured PydanticAI model, constructing it on first use."""

        if self._model is not None:
            return self._model
        settings = self._require_settings()
        try:
            model, client = create_llm_model(settings, client=self._injected_client)
        except LLMConfigurationError:
            raise
        except Exception as exc:
            raise LLMConfigurationError(
                "Could not construct the configured LLM model; check EULE_LLM_* settings."
            ) from exc
        self._model = model
        if self._injected_client is None:
            self._owned_client = client
        self._capabilities = resolve_capabilities(model, settings)
        return model

    @property
    def capabilities(self) -> LLMCapabilities:
        """Resolved capability profile of the configured model."""

        self.require_model()
        assert self._capabilities is not None
        return self._capabilities

    def require_capability(self, capability: LLMCapability) -> None:
        if self.capabilities.supports(capability):
            return
        name = self.model_name or "(unconfigured)"
        label = capability.value.replace("_", " ")
        raise LLMCapabilityError(f"The configured LLM model {name!r} does not support {label}.")

    def require_tool_calling(self) -> None:
        self.require_capability(LLMCapability.TOOL_CALLING)

    def require_structured_output(self) -> None:
        self.require_capability(LLMCapability.STRUCTURED_OUTPUT)

    @property
    def model_settings(self) -> ModelSettings:
        settings = self._require_settings()
        return ModelSettings(max_tokens=settings.llm_max_output_tokens)

    def create_agent(self, **kwargs: Any) -> Agent[Any, Any]:
        """Create a PydanticAI agent wired to the configured model.

        Capability checks run before the agent is created when the agent asks
        for tools or a non-text structured output type.
        """

        output_type = kwargs.get("output_type")
        if output_type is not None and output_type is not str:
            self.require_structured_output()
        if kwargs.get("tools") or kwargs.get("toolsets"):
            self.require_tool_calling()
        model = self.require_model()
        kwargs.setdefault("model_settings", self.model_settings)
        return Agent(model, **kwargs)

    async def aclose(self) -> None:
        """Close the SDK client created for this service, if any."""

        client = self._owned_client
        self._owned_client = None
        self._model = None
        self._capabilities = None
        if client is not None:
            await client.close()

    def __repr__(self) -> str:
        return f"LLMService(configured={self.configured}, model={self.model_name!r})"


async def run_agent(
    agent: Agent[Any, Any],
    user_prompt: Any = None,
    *,
    timeout: float | None = None,
    usage_limits: UsageLimits | None = None,
    **kwargs: Any,
) -> AgentRunResult[Any]:
    """Run a PydanticAI agent and map provider errors to Eule LLM errors.

    Agents can still be constructed and run directly; this helper centralizes
    error mapping and guarantees no provider exception or response body leaks
    through the API error envelope.
    """

    try:
        return await agent.run(
            user_prompt,
            timeout=timeout,
            usage_limits=usage_limits,
            **kwargs,
        )
    except Exception as exc:
        mapped = map_llm_error(exc)
        if mapped is None:
            raise
        raise mapped from exc
