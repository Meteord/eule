import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast

import pytest

from app.core.config import Settings
from app.search.factory import build_embedding_providers, build_embedding_service
from app.search.openai_compatible import (
    EmbeddingHttpResponse,
    OpenAICompatibleEmbeddingProvider,
)
from app.search.provider import (
    EmbeddingConfigurationError,
    EmbeddingDimensionError,
    EmbeddingPermanentError,
    EmbeddingProviders,
    EmbeddingResponseError,
    EmbeddingTransientError,
    ImageInput,
    TextInput,
    embed_in_batches,
    iter_embedding_batches,
    validate_vectors,
)
from app.search.registry import parse_embedding_spaces
from tests.embedding_fakes import FakeEmbeddingProvider
from tests.fakes import FakeNeo4jClient

TEXT_SPACE: dict[str, Any] = {
    "provider": "openai_compatible",
    "model": "configured-model",
    "version": "2026-01",
    "dims": 4,
    "modalities": ["text"],
}
IMAGE_SPACE: dict[str, Any] = {
    "provider": "openai_compatible",
    "model": "configured-mm-model",
    "version": "1",
    "dims": 4,
    "modalities": ["text", "image"],
}


def _registry():
    return parse_embedding_spaces({"text": TEXT_SPACE})


@dataclass(frozen=True, slots=True)
class TransportCall:
    url: str
    headers: dict[str, str]
    body: bytes
    timeout: float
    max_response_bytes: int


class FakeTransport:
    def __init__(self, responses: list[EmbeddingHttpResponse | BaseException]) -> None:
        self.responses = list(responses)
        self.calls: list[TransportCall] = []

    def post_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        body: bytes,
        timeout: float,
        max_response_bytes: int,
    ) -> EmbeddingHttpResponse:
        self.calls.append(
            TransportCall(
                url=url,
                headers=dict(headers),
                body=body,
                timeout=timeout,
                max_response_bytes=max_response_bytes,
            )
        )
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


def _embedding_response(
    vectors: list[list[float]],
    *,
    indices: list[int] | None = None,
    status: int = 200,
    headers: Mapping[str, str] | None = None,
):
    data = []
    order = indices if indices is not None else list(range(len(vectors)))
    for index, vector in zip(order, vectors, strict=True):
        data.append({"index": index, "embedding": vector})
    body = json.dumps({"data": data}).encode()
    return EmbeddingHttpResponse(status_code=status, body=body, headers=headers or {})


def _provider(
    transport: FakeTransport,
    *,
    max_retries: int = 0,
    batch_size: int = 4,
    sleep: list[float] | None = None,
) -> OpenAICompatibleEmbeddingProvider:
    return OpenAICompatibleEmbeddingProvider(
        base_url="https://embed.example/v1",
        api_key="test-key",  # pragma: allowlist secret
        transport=transport,
        timeout=5.0,
        max_response_bytes=4096,
        max_retries=max_retries,
        retry_base_delay_seconds=1.0,
        max_retry_delay_seconds=10.0,
        batch_size=batch_size,
        sleep=(sleep.append if sleep is not None else lambda _: None),
    )


def test_embed_in_batches_splits_by_provider_limit_and_task_hint() -> None:
    registry = parse_embedding_spaces({"text": {**TEXT_SPACE, "provider": "fake"}})
    space = registry.require("text")
    provider = FakeEmbeddingProvider(max_batch_size=2)

    vectors = embed_in_batches(
        provider,
        space,
        [TextInput(f"text-{index}") for index in range(5)],
        task="query",
    )

    assert len(vectors) == 5
    assert all(len(vector) == space.dims for vector in vectors)
    assert [len(call.inputs) for call in provider.calls] == [2, 2, 1]
    assert {call.task for call in provider.calls} == {"query"}


def test_embed_in_batches_accepts_smaller_explicit_batch_size() -> None:
    space = _registry().require("text")
    provider = FakeEmbeddingProvider(name="openai_compatible", max_batch_size=10)

    list(iter_embedding_batches(provider, space, [TextInput("a"), TextInput("b")], batch_size=1))

    assert [len(call.inputs) for call in provider.calls] == [1, 1]


def test_embed_in_batches_skips_provider_for_empty_inputs() -> None:
    space = _registry().require("text")
    provider = FakeEmbeddingProvider(name="openai_compatible")

    assert embed_in_batches(provider, space, []) == ()
    assert provider.calls == []


def test_embed_in_batches_rejects_unsupported_modality() -> None:
    space = _registry().require("text")
    provider = FakeEmbeddingProvider(name="openai_compatible")

    with pytest.raises(EmbeddingConfigurationError, match="does not accept image"):
        embed_in_batches(provider, space, [ImageInput(b"png")])
    provider_text_only = FakeEmbeddingProvider(name="openai_compatible", modalities=("image",))
    with pytest.raises(EmbeddingConfigurationError, match="does not support text"):
        embed_in_batches(provider_text_only, space, [TextInput("hello")])


def test_embed_in_batches_validates_dimensions_and_values() -> None:
    space = _registry().require("text")
    provider = FakeEmbeddingProvider(name="openai_compatible", response_dimensions=3)

    with pytest.raises(EmbeddingDimensionError, match="expects 4 dimensions"):
        embed_in_batches(provider, space, [TextInput("hello")])

    with pytest.raises(EmbeddingResponseError, match="returned 1 vectors for 2 inputs"):
        validate_vectors(space, [[1.0, 2.0, 3.0, 4.0]], expected_count=2)
    with pytest.raises(EmbeddingResponseError, match="non-numeric"):
        bad = cast(Any, [[1.0, "x", 3.0, 4.0]])
        validate_vectors(space, bad, expected_count=1)
    with pytest.raises(EmbeddingResponseError, match="non-finite"):
        validate_vectors(space, [[1.0, float("nan"), 3.0, 4.0]], expected_count=1)


def test_provider_set_rejects_unknown_or_mismatched_provider() -> None:
    space = _registry().require("text")
    provider = FakeEmbeddingProvider(name="fake")
    with pytest.raises(EmbeddingConfigurationError, match="No embedding provider"):
        EmbeddingProviders({}).for_space(space)
    with pytest.raises(EmbeddingConfigurationError, match="mismatched name"):
        EmbeddingProviders({"openai_compatible": provider}).for_space(space)


def test_openai_compatible_provider_posts_configured_model_and_inputs() -> None:
    transport = FakeTransport(
        [
            _embedding_response(
                [[0.5, 0.6, 0.7, 0.8], [0.1, 0.2, 0.3, 0.4]],
                indices=[1, 0],
            )
        ]
    )
    provider = _provider(transport)
    space = _registry().require("text")

    vectors = provider.embed_batch(space, [TextInput("first"), TextInput("second")])

    assert provider.name == "openai_compatible"
    assert provider.max_batch_size == 4
    assert provider.endpoint_url == "https://embed.example/v1/embeddings"
    assert provider.supports("text")
    assert not provider.supports("image")
    assert vectors == ((0.1, 0.2, 0.3, 0.4), (0.5, 0.6, 0.7, 0.8))
    assert len(transport.calls) == 1
    call = transport.calls[0]
    assert call.url == "https://embed.example/v1/embeddings"
    assert call.headers["Authorization"] == "Bearer test-key"
    assert call.headers["Content-Type"] == "application/json"
    assert call.timeout == 5.0
    assert call.max_response_bytes == 4096
    assert json.loads(call.body) == {
        "model": "configured-model",
        "input": ["first", "second"],
    }


def test_openai_compatible_provider_is_text_only_and_rejects_images() -> None:
    transport = FakeTransport([])
    provider = _provider(transport)
    text_space = _registry().require("text")
    image_space = parse_embedding_spaces(
        {"image": {**IMAGE_SPACE, "provider": "openai_compatible"}}
    ).require("image")

    assert provider.embed_batch(text_space, []) == ()
    with pytest.raises(EmbeddingConfigurationError, match="does not support image"):
        provider.embed_batch(text_space, [ImageInput(b"png")])
    with pytest.raises(EmbeddingConfigurationError, match="does not support the modalities"):
        provider.embed_batch(image_space, [TextInput("hello")])
    with pytest.raises(EmbeddingPermanentError, match="must not be blank"):
        provider.embed_batch(text_space, [TextInput("   ")])
    assert transport.calls == []


def test_openai_compatible_provider_rejects_other_provider_space() -> None:
    provider = _provider(FakeTransport([]))
    space = parse_embedding_spaces({"text": {**TEXT_SPACE, "provider": "fake"}}).require("text")

    with pytest.raises(EmbeddingConfigurationError, match="cannot serve space"):
        provider.embed_batch(space, [TextInput("hello")])


def test_openai_compatible_provider_retries_transient_errors_with_backoff() -> None:
    success = _embedding_response([[0.1, 0.2, 0.3, 0.4]])
    transport = FakeTransport(
        [
            EmbeddingHttpResponse(status_code=503),
            EmbeddingHttpResponse(status_code=429, headers={"Retry-After": "3"}),
            success,
        ]
    )
    sleeps: list[float] = []
    provider = _provider(transport, max_retries=2, sleep=sleeps)
    space = _registry().require("text")

    vectors = provider.embed_batch(space, [TextInput("hello")])

    assert vectors == ((0.1, 0.2, 0.3, 0.4),)
    assert sleeps == [1.0, 3.0]
    assert len(transport.calls) == 3


def test_openai_compatible_provider_retries_transport_timeout_and_connection_errors() -> None:
    success = _embedding_response([[0.1, 0.2, 0.3, 0.4]])
    transport = FakeTransport(
        [
            TimeoutError("slow"),
            EmbeddingTransientError("connection reset"),
            success,
        ]
    )
    provider = _provider(transport, max_retries=2)
    space = _registry().require("text")

    assert provider.embed_batch(space, [TextInput("hello")])[0][0] == 0.1
    assert len(transport.calls) == 3


def test_openai_compatible_provider_stops_after_bounded_retries() -> None:
    transport = FakeTransport([EmbeddingHttpResponse(status_code=500) for _ in range(4)])
    sleeps: list[float] = []
    provider = _provider(transport, max_retries=3, sleep=sleeps)
    space = _registry().require("text")

    with pytest.raises(EmbeddingTransientError, match="HTTP 500"):
        provider.embed_batch(space, [TextInput("hello")])

    assert sleeps == [1.0, 2.0, 4.0]
    assert len(transport.calls) == 4


def test_openai_compatible_provider_does_not_retry_client_errors() -> None:
    transport = FakeTransport([EmbeddingHttpResponse(status_code=400)])
    sleeps: list[float] = []
    provider = _provider(transport, max_retries=3, sleep=sleeps)
    space = _registry().require("text")

    with pytest.raises(EmbeddingPermanentError, match="HTTP 400"):
        provider.embed_batch(space, [TextInput("hello")])

    assert sleeps == []
    assert len(transport.calls) == 1


@pytest.mark.parametrize(
    ("body", "match"),
    [
        (b"", "empty response"),
        (b"not-json", "Malformed"),
        (b"[]", "JSON object"),
        (json.dumps({"data": "nope"}).encode(), "missing data"),
        (json.dumps({"data": []}).encode(), "returned 0 embeddings"),
        (
            json.dumps({"data": [{"index": 0, "embedding": [1, 2]}]}).encode(),
            "expects 4 dimensions",
        ),
        (
            json.dumps({"data": [{"index": 0, "embedding": [1, True, 3, 4]}]}).encode(),
            "non-numeric",
        ),
        (
            json.dumps({"data": [{"index": 1, "embedding": [1, 2, 3, 4]}]}).encode(),
            "indices are invalid",
        ),
    ],
)
def test_openai_compatible_provider_rejects_malformed_responses(
    body: bytes,
    match: str,
) -> None:
    transport = FakeTransport([EmbeddingHttpResponse(status_code=200, body=body)])
    provider = _provider(transport)
    space = _registry().require("text")

    with pytest.raises(EmbeddingResponseError, match=match):
        provider.embed_batch(space, [TextInput("hello")])


def test_openai_compatible_provider_rejects_oversized_response() -> None:
    transport = FakeTransport([EmbeddingHttpResponse(status_code=200, body=b" " * 5000)])
    provider = _provider(transport)
    space = _registry().require("text")

    with pytest.raises(EmbeddingPermanentError, match="exceeded 4096 bytes"):
        provider.embed_batch(space, [TextInput("hello")])


def test_provider_configuration_validation() -> None:
    with pytest.raises(EmbeddingConfigurationError, match="EULE_EMBEDDING_API_URL"):
        OpenAICompatibleEmbeddingProvider(
            base_url="not-a-url",
            api_key="key",  # pragma: allowlist secret
        )
    with pytest.raises(EmbeddingConfigurationError, match="API key"):
        OpenAICompatibleEmbeddingProvider(base_url="https://embed.example", api_key=" ")


def _settings(**kwargs: Any) -> Settings:
    return Settings(_env_file=None, neo4j_password="secret", **kwargs)  # pragma: allowlist secret


def test_build_embedding_providers_validates_configuration() -> None:
    empty = _settings(embedding_spaces={})
    assert build_embedding_providers(empty).providers == {}

    configured = _settings(
        embedding_spaces={"text": TEXT_SPACE},
        embedding_api_url="https://embed.example/v1",
        embedding_api_key=" key ",  # pragma: allowlist secret
        embedding_batch_size=12,
    )
    transport = FakeTransport([])
    provider_set = build_embedding_providers(configured, transport=transport)
    provider = provider_set.get("openai_compatible")
    assert isinstance(provider, OpenAICompatibleEmbeddingProvider)
    assert provider.max_batch_size == 12

    missing_credentials = _settings(embedding_spaces={"text": TEXT_SPACE})
    with pytest.raises(EmbeddingConfigurationError) as exc_info:
        build_embedding_providers(missing_credentials)
    message = str(exc_info.value)
    assert "EULE_EMBEDDING_API_URL" in message
    assert "EULE_EMBEDDING_API_KEY" in message
    assert "text" in message

    unknown = _settings(embedding_spaces={"text": {**TEXT_SPACE, "provider": "unknown_provider"}})
    with pytest.raises(EmbeddingConfigurationError, match="unknown embedding provider"):
        build_embedding_providers(unknown)

    image_space = _settings(
        embedding_spaces={"image": IMAGE_SPACE},
        embedding_api_url="https://embed.example/v1",
        embedding_api_key="key",  # pragma: allowlist secret
    )
    with pytest.raises(EmbeddingConfigurationError, match="does not support"):
        build_embedding_providers(image_space)


def test_build_embedding_service_uses_configured_registry_and_provider() -> None:
    settings = _settings(
        embedding_spaces={"text": {**TEXT_SPACE, "provider": "fake"}},
        embedding_batch_size=7,
    )
    provider = FakeEmbeddingProvider(name="fake", max_batch_size=2)
    service = build_embedding_service(
        settings,
        client=FakeNeo4jClient(),
        blob_store=None,
        providers={"fake": provider},
    )

    assert service.registry.names() == ("text",)
