from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Annotated, Any

import pydantic_ai.models as pydantic_ai_models
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from openai import AsyncOpenAI
from pydantic import BaseModel, SecretStr
from pydantic_ai import Agent, ModelSettings, UsageLimits
from pydantic_ai.exceptions import (
    ModelEmptyResponseError,
    ModelFeatureUnsupportedError,
    ModelHTTPError,
    ModelInvalidResponseError,
    ModelQuotaExceededError,
    ModelRateLimitError,
    ModelTimeoutError,
    RunTimedOut,
    UsageLimitExceeded,
)
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.providers.openai_compatible import OpenAICompatibleProvider

from app.api.dependencies import get_llm_service
from app.core.config import Settings
from app.llm import (
    LLMCapabilities,
    LLMCapability,
    LLMCapabilityError,
    LLMConfigurationError,
    LLMResponseError,
    LLMService,
    LLMTimeoutError,
    LLMUpstreamError,
    LLMUsageLimitError,
    create_llm_model,
    map_llm_error,
    run_agent,
)
from app.main import create_app
from tests.fakes import FakeNeo4jClient, noop_schema_bootstrap

LLM_SECRET = "super-secret-llm-key"  # pragma: allowlist secret
pydantic_ai_models.ALLOW_MODEL_REQUESTS = False


@pytest.fixture(autouse=True)
def _offline_test_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.upper().startswith("EULE_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(pydantic_ai_models, "ALLOW_MODEL_REQUESTS", False)


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "neo4j_password": SecretStr("fixture-password"),
        "llm_base_url": "https://llm.example/v1/",
        "llm_api_key": SecretStr(LLM_SECRET),
        "llm_model": "test-model",
        "llm_timeout_seconds": 12.5,
        "llm_max_retries": 3,
        "llm_max_output_tokens": 256,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


class Answer(BaseModel):
    answer: str


def lookup(query: str) -> str:
    """A tiny tool used to exercise tool-calling capability checks."""

    return query


def test_missing_configuration_fails_clearly_without_secrets() -> None:
    service = LLMService(None)

    assert not service.configured
    assert service.missing_configuration() == (
        "EULE_LLM_BASE_URL",
        "EULE_LLM_API_KEY",
        "EULE_LLM_MODEL",
    )
    with pytest.raises(LLMConfigurationError) as exc_info:
        service.require_model()

    message = str(exc_info.value)
    assert "EULE_LLM_BASE_URL" in message
    assert "EULE_LLM_API_KEY" in message
    assert "EULE_LLM_MODEL" in message
    assert LLM_SECRET not in message
    assert LLM_SECRET not in repr(service)
    assert LLM_SECRET not in str(service)


def test_partial_configuration_names_only_missing_variables() -> None:
    settings = make_settings(llm_api_key=None)
    service = LLMService(settings)

    assert not service.configured
    assert service.missing_configuration() == ("EULE_LLM_API_KEY",)
    with pytest.raises(LLMConfigurationError) as exc_info:
        service.require_model()
    assert "EULE_LLM_API_KEY" in str(exc_info.value)
    assert "EULE_LLM_BASE_URL" not in str(exc_info.value)
    assert "EULE_LLM_MODEL" not in str(exc_info.value)


def test_blank_llm_model_and_key_are_unset() -> None:
    settings = make_settings(llm_model="   ", llm_api_key="  ")
    service = LLMService(settings)

    assert service.missing_configuration() == ("EULE_LLM_API_KEY", "EULE_LLM_MODEL")


def test_model_construction_uses_openai_compatible_chat_completions_config() -> None:
    settings = make_settings()
    service = LLMService(settings)

    model = service.require_model()

    assert isinstance(model, OpenAIChatModel)
    assert model.model_name == "test-model"
    provider = model.provider
    assert isinstance(provider, OpenAICompatibleProvider)
    assert provider.name == "openai_compatible"
    assert str(provider.base_url).rstrip("/") == "https://llm.example/v1"
    client = provider.client
    assert isinstance(client, AsyncOpenAI)
    assert client.api_key == LLM_SECRET
    assert client.timeout == 12.5
    assert client.max_retries == 3
    assert model.settings == {"max_tokens": 256}
    assert service.model_settings == ModelSettings(max_tokens=256)
    assert service.require_model() is model
    assert service.configured


def test_create_llm_model_accepts_injected_client() -> None:
    client = AsyncOpenAI(base_url="https://llm.example/v1", api_key="injected-key")
    settings = make_settings()

    model, returned_client = create_llm_model(settings, client=client)

    assert returned_client is client
    assert isinstance(model, OpenAIChatModel)
    assert model.provider is not None
    assert model.provider.client is client


def test_service_closes_owned_client() -> None:
    service = LLMService(make_settings())
    model = service.require_model()
    assert model.provider is not None
    client = model.provider.client
    assert isinstance(client, AsyncOpenAI)
    assert not client.is_closed()

    asyncio.run(service.aclose())

    assert client.is_closed()


def test_default_capabilities_support_tools_and_structured_output() -> None:
    service = LLMService(make_settings())

    capabilities = service.capabilities

    assert capabilities == LLMCapabilities(tool_calling=True, structured_output=True)
    assert capabilities.supports(LLMCapability.TOOL_CALLING)
    assert capabilities.supports(LLMCapability.STRUCTURED_OUTPUT)
    service.require_tool_calling()
    service.require_structured_output()


def test_capability_overrides_disable_tools_and_structured_output() -> None:
    settings = make_settings(
        llm_supports_tools=False,
        llm_supports_structured_output=False,
    )
    service = LLMService(settings)

    model = service.require_model()
    assert model.profile.get("supports_tools") is False
    assert model.profile.get("supports_json_schema_output") is False
    assert service.capabilities == LLMCapabilities(
        tool_calling=False,
        structured_output=False,
    )
    with pytest.raises(LLMCapabilityError, match="tool calling"):
        service.require_tool_calling()
    with pytest.raises(LLMCapabilityError, match="structured output"):
        service.require_structured_output()
    with pytest.raises(LLMCapabilityError, match="structured output"):
        service.create_agent(output_type=Answer)
    with pytest.raises(LLMCapabilityError, match="tool calling"):
        service.create_agent(tools=[lookup])


def test_structured_output_override_keeps_tool_calling_available() -> None:
    service = LLMService(make_settings(llm_supports_structured_output=False))

    assert service.capabilities.tool_calling is True
    assert service.capabilities.structured_output is False
    service.require_tool_calling()
    with pytest.raises(LLMCapabilityError, match="structured output"):
        service.require_structured_output()


def test_create_agent_wires_model_and_default_settings() -> None:
    service = LLMService(make_settings())

    agent = service.create_agent(instructions="Answer briefly.")
    with agent.override(model=TestModel(custom_output_text="ok")):
        result = asyncio.run(run_agent(agent, "hello"))

    assert result.output == "ok"
    asyncio.run(service.aclose())


def test_function_model_tool_call_runs_offline() -> None:
    calls: list[str] = []

    def record(query: str) -> str:
        calls.append(query)
        return "evidence"

    def model_fn(messages: Any, info: Any) -> ModelResponse:
        has_tool_result = any(
            type(part).__name__ == "ToolReturnPart"
            for message in messages
            for part in message.parts
        )
        if not has_tool_result:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name="record",
                        args={"query": "graph"},
                        tool_call_id="call-1",
                    )
                ]
            )
        return ModelResponse(parts=[TextPart("answer")])

    agent = Agent(TestModel(), tools=[record])
    with agent.override(model=FunctionModel(model_fn)):
        result = asyncio.run(run_agent(agent, "question"))

    assert result.output == "answer"
    assert calls == ["graph"]


def test_run_agent_success_works_with_override_model() -> None:
    agent = Agent(TestModel())

    with agent.override(
        model=FunctionModel(lambda messages, info: ModelResponse(parts=[TextPart("scripted")]))
    ):
        result = asyncio.run(run_agent(agent, "prompt"))

    assert result.output == "scripted"


@pytest.mark.parametrize(
    ("factory", "expected_type"),
    [
        (
            lambda: ModelHTTPError(
                503,
                "test-model",
                body={"prompt": "secret prompt", "api_key": LLM_SECRET},
            ),
            LLMUpstreamError,
        ),
        (
            lambda: ModelTimeoutError("test-model", "timed out with secret prompt"),
            LLMTimeoutError,
        ),
        (lambda: RunTimedOut("agent run timed out"), LLMTimeoutError),
        (lambda: UsageLimitExceeded("limit with secret prompt"), LLMUsageLimitError),
        (
            lambda: ModelRateLimitError("test-model", "rate limit with secret prompt"),
            LLMUsageLimitError,
        ),
        (
            lambda: ModelQuotaExceededError("test-model", "quota with secret prompt"),
            LLMUsageLimitError,
        ),
        (
            lambda: ModelFeatureUnsupportedError(
                "test-model", "native_output", "unsupported with secret prompt"
            ),
            LLMCapabilityError,
        ),
        (
            lambda: ModelInvalidResponseError("test-model", "invalid with secret prompt"),
            LLMResponseError,
        ),
        (
            lambda: ModelEmptyResponseError("test-model", "empty with secret prompt"),
            LLMResponseError,
        ),
    ],
)
def test_map_llm_error_maps_pydanticai_exceptions_without_leaking_details(
    factory: Any,
    expected_type: type[Exception],
) -> None:
    mapped = map_llm_error(factory())

    assert mapped is not None
    assert isinstance(mapped, expected_type)
    message = str(mapped)
    assert "secret prompt" not in message
    assert LLM_SECRET not in message


def test_map_llm_error_preserves_eule_errors_and_returns_none_for_unknown() -> None:
    existing = LLMTimeoutError("already mapped")
    assert map_llm_error(existing) is existing
    assert map_llm_error(ValueError("not an LLM error")) is None


@pytest.mark.parametrize(
    ("factory", "expected_type"),
    [
        (
            lambda: ModelHTTPError(503, "test-model", body={"prompt": "secret prompt"}),
            LLMUpstreamError,
        ),
        (
            lambda: ModelTimeoutError("test-model", "timed out with secret prompt"),
            LLMTimeoutError,
        ),
        (lambda: UsageLimitExceeded("secret prompt limit"), LLMUsageLimitError),
    ],
)
def test_run_agent_maps_provider_errors(
    factory: Any,
    expected_type: type[Exception],
) -> None:
    def failing_model(messages: Any, info: Any) -> ModelResponse:
        raise factory()

    agent = Agent(FunctionModel(failing_model))
    with pytest.raises(expected_type) as exc_info:
        asyncio.run(run_agent(agent, "private prompt"))

    assert "secret prompt" not in str(exc_info.value)
    assert "private prompt" not in str(exc_info.value)


def test_run_agent_maps_actual_usage_limit_exhaustion() -> None:
    calls = 0

    def record(query: str) -> str:
        return query

    def model_fn(messages: Any, info: Any) -> ModelResponse:
        nonlocal calls
        calls += 1
        if calls == 1:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name="record",
                        args={"query": "x"},
                        tool_call_id="call-1",
                    )
                ]
            )
        return ModelResponse(parts=[TextPart("done")])

    agent = Agent(FunctionModel(model_fn), tools=[record])
    with pytest.raises(LLMUsageLimitError):
        asyncio.run(run_agent(agent, "question", usage_limits=UsageLimits(request_limit=1)))


def test_secrets_and_prompts_are_not_logged_or_exposed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings = make_settings()
    service = LLMService(settings)
    model = service.require_model()

    rendered = [
        repr(settings),
        str(settings),
        repr(service),
        str(service),
        repr(model),
        repr(model.provider),
    ]
    assert all(LLM_SECRET not in value for value in rendered)

    prompt = f"private prompt containing {LLM_SECRET}"

    def failing_model(messages: Any, info: Any) -> ModelResponse:
        raise ModelHTTPError(
            503,
            "test-model",
            body={"prompt": prompt, "api_key": LLM_SECRET},
        )

    agent = Agent(FunctionModel(failing_model))
    with caplog.at_level(logging.DEBUG), pytest.raises(LLMUpstreamError) as exc_info:
        asyncio.run(run_agent(agent, prompt))

    assert LLM_SECRET not in str(exc_info.value)
    assert prompt not in str(exc_info.value)
    assert LLM_SECRET not in caplog.text
    assert prompt not in caplog.text
    asyncio.run(service.aclose())


def test_error_handlers_return_standard_envelopes_without_secret_details() -> None:
    app = create_app(
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
    )

    @app.get("/api/v1/_test/llm/{kind}")
    def fail_llm(kind: str) -> None:
        if kind == "upstream":
            raise LLMUpstreamError("upstream body with secret prompt")
        if kind == "timeout":
            raise LLMTimeoutError("timeout with secret prompt")
        if kind == "usage":
            raise LLMUsageLimitError("usage with secret prompt")
        if kind == "response":
            raise LLMResponseError("response with secret prompt")
        if kind == "capability":
            raise LLMCapabilityError("The configured LLM model 'm' does not support tool calling.")
        if kind == "config":
            raise LLMConfigurationError(
                "LLM is not configured; set EULE_LLM_BASE_URL, EULE_LLM_API_KEY"
            )
        raise RuntimeError("unreachable")

    expected = {
        "upstream": (502, "upstream_error", "LLM request failed."),
        "timeout": (502, "upstream_error", "LLM request timed out."),
        "usage": (502, "upstream_error", "LLM usage limit exceeded."),
        "response": (502, "upstream_error", "LLM provider returned an invalid response."),
        "capability": (
            503,
            "llm_capability_unsupported",
            "The configured LLM model 'm' does not support tool calling.",
        ),
        "config": (
            503,
            "llm_not_configured",
            "LLM is not configured; set EULE_LLM_BASE_URL, EULE_LLM_API_KEY",
        ),
    }
    with TestClient(app, raise_server_exceptions=False) as client:
        for kind, (status, code, message) in expected.items():
            response = client.get(f"/api/v1/_test/llm/{kind}")
            assert response.status_code == status
            body = response.json()
            assert body["error"]["code"] == code
            assert body["error"]["message"] == message
            assert body["error"]["details"] == {}
            assert "secret prompt" not in response.text


def test_app_llm_dependency_reports_missing_configuration() -> None:
    app = create_app(
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
    )

    @app.get("/api/v1/_test/llm")
    def llm_model(service: Annotated[LLMService, Depends(get_llm_service)]) -> dict[str, str]:
        return {"model": service.require_model().model_name}

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/_test/llm")

    assert response.status_code == 503
    assert response.json() == {
        "error": {
            "code": "llm_not_configured",
            "message": (
                "LLM is not configured; set EULE_LLM_BASE_URL, EULE_LLM_API_KEY, EULE_LLM_MODEL"
            ),
            "details": {},
        }
    }


def test_app_wires_configured_llm_service_at_startup(tmp_path: Path) -> None:
    settings = make_settings(
        blob_backend="filesystem",
        blob_dir=tmp_path / "blobs",
    )
    app = create_app(
        settings=settings,
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
    )

    @app.get("/api/v1/_test/llm")
    def llm_model(service: Annotated[LLMService, Depends(get_llm_service)]) -> dict[str, str]:
        return {"model": service.require_model().model_name}

    with TestClient(app) as client:
        response = client.get("/api/v1/_test/llm")
        assert response.status_code == 200
        assert response.json() == {"model": "test-model"}
        assert app.state.llm_service.model_name == "test-model"


def test_app_partial_llm_configuration_fails_first_llm_request(tmp_path: Path) -> None:
    settings = make_settings(
        blob_backend="filesystem",
        blob_dir=tmp_path / "blobs",
        llm_base_url=None,
    )
    app = create_app(
        settings=settings,
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
    )

    @app.get("/api/v1/_test/llm")
    def llm_model(service: Annotated[LLMService, Depends(get_llm_service)]) -> dict[str, str]:
        return {"model": service.require_model().model_name}

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/_test/llm")

    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == "llm_not_configured"
    assert "EULE_LLM_BASE_URL" in body["error"]["message"]
    assert "EULE_LLM_API_KEY" not in body["error"]["message"]
    assert LLM_SECRET not in response.text


def test_app_accepts_injected_llm_service() -> None:
    service = LLMService(make_settings())
    app = create_app(
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
        llm_service=service,
    )

    @app.get("/api/v1/_test/llm")
    def llm_service_is_injected(
        injected: Annotated[LLMService, Depends(get_llm_service)],
    ) -> dict[str, bool]:
        return {"injected": injected is service}

    with TestClient(app) as client:
        response = client.get("/api/v1/_test/llm")

    assert response.status_code == 200
    assert response.json() == {"injected": True}
