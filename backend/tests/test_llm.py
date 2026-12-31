import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.api.errors import register_error_handlers
from app.core.config import Settings
from app.llm.openai_compatible import OpenAICompatibleProvider
from app.llm.provider import (
    ChatProvider,
    Completion,
    LLMConfigurationError,
    LLMResponseError,
    LLMTimeoutError,
    LLMUpstreamError,
    Message,
    ScriptedProvider,
    ToolDefinition,
    Usage,
)


def settings(**overrides):
    return Settings.model_validate(
        {
            "neo4j_password": SecretStr("fixture"),
            "llm_api_url": "https://example.test/v1/",
            "llm_api_key": SecretStr("test-only"),
            "llm_model": "local",
            **overrides,
        }
    )


QUESTION = Message(role="user", content="private question")
REPLY = {"model": "local", "choices": [{"message": {"role": "assistant", "content": "ok"}}]}


def test_tool_roundtrip(caplog):
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer test-only"
        if len(requests) == 1:
            return httpx.Response(
                200,
                json={
                    "model": "local",
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "type": "function",
                                        "id": "a",
                                        "function": {"name": "lookup", "arguments": '{"k": 1}'},
                                    }
                                ],
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 4},
                },
            )
        return httpx.Response(200, json=REPLY)

    provider: ChatProvider = OpenAICompatibleProvider(
        settings(), transport=httpx.MockTransport(respond)
    )
    tool = ToolDefinition(
        name="lookup", description="Retrieve a paper", parameters={"type": "object"}
    )
    response = provider.chat([Message(role="system", content="help"), QUESTION], [tool])
    assert len(requests) == 1
    assert requests[0]["tools"] == [{"type": "function", "function": tool.model_dump()}]
    assert requests[0]["max_tokens"] == 1024
    assert response.usage == Usage(input_tokens=10, output_tokens=4)
    assert response.message.tool_calls[0].arguments == {"k": 1}
    result = Message(role="tool", content="found", tool_call_id="a")
    assert provider.chat([QUESTION, response.message, result]).message.content == "ok"
    assert requests[1]["messages"][2]["tool_call_id"] == "a"
    assert json.loads(requests[1]["messages"][1]["tool_calls"][0]["function"]["arguments"]) == {
        "k": 1
    }
    assert "tools" not in requests[1]
    assert "test-only" not in caplog.text and "private question" not in caplog.text


@pytest.mark.parametrize("status", [400, 401, 403, 408, 429, 500, 503, 302, "timeout"])
def test_retries(status):
    delays = []

    def respond(request):
        if status == "timeout":
            raise httpx.ReadTimeout("private question")
        return httpx.Response(status, text="test-only")

    provider = OpenAICompatibleProvider(
        settings(), transport=httpx.MockTransport(respond), sleep=delays.append
    )
    with pytest.raises(LLMTimeoutError if status == "timeout" else LLMUpstreamError) as err:
        provider.chat([QUESTION])
    assert delays == ([0.25, 0.5] if status in {429, 500, 503, "timeout"} else [])
    assert "private question" not in str(err.value) and "test-only" not in str(err.value)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"choices": []},
        {**REPLY, "usage": {"prompt_tokens": -1}},
        {**REPLY, "choices": [{"message": {"role": "user", "content": "wrong"}}]},
        {
            **REPLY,
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "type": "function",
                                "id": "x",
                                "function": {"name": "a", "arguments": "[]"},
                            }
                        ],
                    }
                }
            ],
        },
    ],
)
def test_invalid(payload):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
    with pytest.raises(LLMResponseError):
        OpenAICompatibleProvider(settings(), transport=transport).chat([QUESTION])


def test_recovers_then_enforces_size():
    responses = iter([httpx.Response(429), httpx.Response(200, json=REPLY)])
    delays = []
    with pytest.raises(LLMResponseError, match="size"):
        OpenAICompatibleProvider(
            settings(llm_max_response_bytes=4),
            transport=httpx.MockTransport(lambda request: next(responses)),
            sleep=delays.append,
        ).chat([QUESTION])
    assert delays == [0.25]


def test_scripted_provider():
    reply = Completion(model="fake", message=Message(role="assistant", content="ok"))
    fake = ScriptedProvider([reply, LLMTimeoutError()])
    assert fake.chat([QUESTION]) == reply
    assert fake.requests == [([QUESTION], [])]
    with pytest.raises(LLMTimeoutError):
        fake.chat([QUESTION])
    with pytest.raises(AssertionError):
        fake.chat([QUESTION])


def test_configuration_and_envelopes():
    with pytest.raises(ValidationError):
        settings(llm_max_retries=-1)
    with pytest.raises(LLMConfigurationError):
        OpenAICompatibleProvider(settings(llm_api_key=None)).chat([QUESTION])
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/demo")
    def demo(config: bool):
        if config:
            raise LLMConfigurationError("private")
        raise LLMResponseError("private")

    client = TestClient(app)
    for config, status, code in [(True, 503, "llm_not_configured"), (False, 502, "upstream_error")]:
        response = client.get("/demo", params={"config": config})
        assert response.status_code == status
        assert response.json()["error"]["code"] == code
        assert "private" not in response.text


def test_environment_and_retry_recovery(monkeypatch):
    monkeypatch.setenv("EULE_LLM_MODEL", " demo ")
    monkeypatch.setenv("EULE_LLM_API_URL", "https://example.test/v1/")
    monkeypatch.setenv("EULE_LLM_API_KEY", "fixture")
    cfg = Settings.model_validate({"neo4j_password": SecretStr("fixture")})
    assert cfg.llm_model == "demo"
    assert cfg.llm_api_url == "https://example.test/v1"
    with pytest.raises(ValidationError):
        settings(llm_api_key=SecretStr("bad\nkey"))
    responses = iter([httpx.Response(503), httpx.Response(200, json=REPLY)])
    provider = OpenAICompatibleProvider(
        cfg,
        transport=httpx.MockTransport(lambda request: next(responses)),
        sleep=lambda _: None,
    )
    assert provider.chat([QUESTION]).message.content == "ok"
