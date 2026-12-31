"""Vendor-independent messages and one-turn completions."""

from collections.abc import Iterable, Sequence
from typing import Literal, Protocol, Self

from pydantic import BaseModel, Field, JsonValue, model_validator


class LLMError(RuntimeError):
    """A chat completion failed."""


class LLMConfigurationError(LLMError):
    """The requested provider is not configured."""


class LLMUpstreamError(LLMError):
    """The provider could not complete the request."""


class LLMTimeoutError(LLMUpstreamError):
    """The provider timed out."""


class LLMResponseError(LLMUpstreamError):
    """The response was oversized or malformed."""


class ToolDefinition(BaseModel):
    name: str = Field(min_length=1)
    description: str
    parameters: dict[str, JsonValue]


class ToolCall(BaseModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    arguments: dict[str, JsonValue]


class Message(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def check_role(self) -> Self:
        if (self.role == "tool") != (self.tool_call_id is not None):
            raise ValueError("Only tool results require a tool call ID")
        if self.tool_calls and self.role != "assistant":
            raise ValueError("Only assistant messages can request tools")
        if not self.tool_calls and self.content is None:
            raise ValueError("A message needs content or tool calls")
        return self


class Usage(BaseModel):
    input_tokens: int = Field(ge=0, strict=True)
    output_tokens: int = Field(ge=0, strict=True)


class Completion(BaseModel):
    model: str = Field(min_length=1)
    message: Message
    usage: Usage | None = None


class ChatProvider(Protocol):
    def chat(self, messages: Sequence[Message], tools: Sequence[ToolDefinition] = ()) -> Completion:
        """Return one assistant turn without executing any tool."""
        ...


class ScriptedProvider:
    """Offline provider that consumes one scripted result per call."""

    def __init__(self, script: Iterable[Completion | LLMError]) -> None:
        self._script = iter(script)
        self.requests: list[tuple[list[Message], list[ToolDefinition]]] = []

    def chat(self, messages: Sequence[Message], tools: Sequence[ToolDefinition] = ()) -> Completion:
        self.requests.append((list(messages), list(tools)))
        item = next(self._script, None)
        if item is None:
            raise AssertionError("No scripted chat response remains")
        if isinstance(item, LLMError):
            raise item
        return item
