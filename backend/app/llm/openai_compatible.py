"""Non-streaming chat completions over HTTP. Never execute returned tool calls."""

import json
import time
from collections.abc import Callable, Sequence
from typing import Any

import httpx
from pydantic import JsonValue, TypeAdapter

from app.core.config import Settings
from app.llm.provider import (
    Completion,
    LLMConfigurationError,
    LLMResponseError,
    LLMTimeoutError,
    LLMUpstreamError,
    Message,
    ToolCall,
    ToolDefinition,
    Usage,
)

_ARGUMENTS = TypeAdapter(dict[str, JsonValue], config={"allow_inf_nan": False})


def _encode(message: Message) -> dict[str, Any]:
    data = message.model_dump(exclude={"tool_calls"}, exclude_none=True)
    if message.tool_calls:
        data["tool_calls"] = [
            {
                "type": "function",
                "id": call.id,
                "function": {
                    "name": call.name,
                    "arguments": json.dumps(call.arguments, allow_nan=False),
                },
            }
            for call in message.tool_calls
        ]
    return data


def _tool_call(raw: dict[str, Any]) -> ToolCall:
    if raw["type"] != "function" or not isinstance(raw["function"]["arguments"], str):
        raise ValueError
    fn = raw["function"]
    return ToolCall(
        id=raw["id"],
        name=fn["name"],
        arguments=_ARGUMENTS.validate_json(fn["arguments"], strict=True),
    )


def _decode(body: bytes) -> Completion:
    try:
        data = json.loads(body)
        msg = data["choices"][0]["message"]
        if msg["role"] != "assistant":
            raise ValueError
        raw_calls = msg.get("tool_calls", [])
        if not isinstance(raw_calls, list):
            raise ValueError
        calls = tuple(_tool_call(call) for call in raw_calls)
        if len({call.id for call in calls}) != len(calls) or (not calls and not msg.get("content")):
            raise ValueError
        message = Message(role="assistant", content=msg.get("content"), tool_calls=calls)
        usage = data.get("usage")
        counts = (
            None
            if usage is None
            else Usage(
                input_tokens=usage["prompt_tokens"], output_tokens=usage["completion_tokens"]
            )
        )
        return Completion(model=data["model"], message=message, usage=counts)
    except (ValueError, TypeError, IndexError, KeyError, RecursionError):
        raise LLMResponseError("Invalid chat completion response") from None


class OpenAICompatibleProvider:
    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._sleep = sleep

    def chat(self, messages: Sequence[Message], tools: Sequence[ToolDefinition] = ()) -> Completion:
        cfg = self._settings
        if not cfg.llm_api_url or not cfg.llm_api_key or not cfg.llm_model:
            raise LLMConfigurationError("Missing LLM URL, API key or model")
        payload: dict[str, Any] = {
            "model": cfg.llm_model,
            "max_tokens": cfg.llm_max_output_tokens,
            "messages": [_encode(message) for message in messages],
        }
        if tools:
            payload["tools"] = [
                {"type": "function", "function": tool.model_dump()} for tool in tools
            ]
        headers = {"Authorization": f"Bearer {cfg.llm_api_key.get_secret_value()}"}
        with httpx.Client(
            transport=self._transport, timeout=cfg.llm_timeout_seconds, follow_redirects=False
        ) as client:
            for attempt in range(cfg.llm_max_retries + 1):
                if attempt:
                    self._sleep(0.25 * 2 ** (attempt - 1))
                try:
                    with client.stream(
                        "POST", cfg.llm_api_url + "/chat/completions", json=payload, headers=headers
                    ) as response:
                        if response.status_code == 429 or response.is_server_error:
                            continue
                        if not response.is_success:
                            raise LLMUpstreamError("Chat request rejected")
                        body = bytearray()
                        for chunk in response.iter_bytes():
                            if len(body) + len(chunk) > cfg.llm_max_response_bytes:
                                raise LLMResponseError("Chat response exceeds size limit")
                            body.extend(chunk)
                        return _decode(bytes(body))
                except httpx.TimeoutException:
                    if attempt == cfg.llm_max_retries:
                        raise LLMTimeoutError("Chat request timed out") from None
                except httpx.HTTPError:
                    raise LLMUpstreamError("Chat request failed") from None
        raise LLMUpstreamError("Chat retries exhausted")
