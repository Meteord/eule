"""Configuration-driven OpenAI-compatible HTTP embedding provider.

This is the first real adapter behind the provider boundary. It sends text
batches to ``POST <EULE_EMBEDDING_API_URL>/embeddings`` using the configured
model name and bearer key from ``EULE_EMBEDDING_API_KEY``. Neither the model
nor credentials are hardcoded: model, version, dimensions and modalities come
from each registered space, and the endpoint/key come from configuration.

The OpenAI-compatible embeddings API is text-only. It has no image input
parameter or document/query task parameter, so this adapter declares support
for ``text`` only and accepts (but does not transmit) the task hint. Image
spaces require a different provider adapter; configuring an image space with
this provider is rejected explicitly instead of silently treating images as
text. Requests use explicit timeouts, bounded responses and bounded retries
for timeouts, transport errors, 429 and 5xx responses. Tests inject a fake
transport and never call the network.
"""

from __future__ import annotations

import contextlib
import json
import math
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.ingest.http import get_header, validate_http_url
from app.search.provider import (
    EmbeddingConfigurationError,
    EmbeddingInput,
    EmbeddingPermanentError,
    EmbeddingResponseError,
    EmbeddingTransientError,
    ImageInput,
    TextInput,
    validate_vectors,
)
from app.search.registry import EmbeddingSpaceSpec, EmbeddingTask, Modality

PROVIDER_NAME = "openai_compatible"
EMBEDDINGS_PATH = "/embeddings"
DEFAULT_USER_AGENT = "eule/0.1 (+https://github.com/Meteord/eule)"
SUPPORTED_MODALITIES: frozenset[Modality] = frozenset({"text"})
DEFAULT_BATCH_SIZE = 64
_RETRYABLE_STATUS_CODES = frozenset({408, 425, 429})


@dataclass(frozen=True, slots=True)
class EmbeddingHttpResponse:
    """Bounded HTTP response returned by an :class:`EmbeddingHttpTransport`."""

    status_code: int
    body: bytes = b""
    headers: Mapping[str, str] = field(default_factory=dict)


class EmbeddingHttpTransport(Protocol):
    """Injected HTTP transport used by the HTTP provider."""

    def post_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        body: bytes,
        timeout: float,
        max_response_bytes: int,
    ) -> EmbeddingHttpResponse: ...


class _ValidatedRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        validate_http_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _response_headers(response: Any) -> dict[str, str]:
    raw_headers = getattr(response, "headers", None)
    if raw_headers is None:
        return {}
    items = raw_headers.items() if hasattr(raw_headers, "items") else []
    return {str(key): str(value) for key, value in items}


def _read_bounded(response: Any, max_response_bytes: int, url: str) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = response.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_response_bytes:
            raise EmbeddingPermanentError(
                f"Embedding response from {url} exceeded {max_response_bytes} bytes"
            )
        chunks.append(bytes(chunk))
    return b"".join(chunks)


class UrllibEmbeddingHttpTransport:
    """urllib transport with validated redirects, timeout and response bound."""

    def __init__(self, *, user_agent: str = DEFAULT_USER_AGENT) -> None:
        self._user_agent = user_agent
        self._opener = urllib.request.build_opener(_ValidatedRedirectHandler())

    def post_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        body: bytes,
        timeout: float,
        max_response_bytes: int,
    ) -> EmbeddingHttpResponse:
        validated = validate_http_url(url)
        request_headers = {"User-Agent": self._user_agent, **dict(headers)}
        request = urllib.request.Request(
            validated,
            data=body,
            method="POST",
            headers=request_headers,
        )
        try:
            response = self._opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            response_headers = _response_headers(exc)
            with contextlib.suppress(OSError):
                exc.close()
            return EmbeddingHttpResponse(
                status_code=exc.code,
                body=b"",
                headers=response_headers,
            )
        except TimeoutError as exc:
            raise EmbeddingTransientError(f"Timed out requesting {validated}") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise EmbeddingTransientError(f"Timed out requesting {validated}") from exc
            raise EmbeddingTransientError(f"Failed to request {validated}: {exc.reason}") from exc
        except OSError as exc:
            raise EmbeddingTransientError(f"Failed to request {validated}: {exc}") from exc
        try:
            status = getattr(response, "status", None)
            if status is None:
                status = getattr(response, "code", 200)
            return EmbeddingHttpResponse(
                status_code=int(status),
                body=_read_bounded(response, max_response_bytes, validated),
                headers=_response_headers(response),
            )
        finally:
            with contextlib.suppress(OSError):
                response.close()


def _parse_retry_after(headers: Mapping[str, str]) -> float | None:
    value = get_header(headers, "retry-after")
    if value is None:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        return None
    if seconds < 0 or not math.isfinite(seconds):
        return None
    return seconds


def _parse_embedding_response(
    space: EmbeddingSpaceSpec,
    payload: bytes,
    *,
    expected_count: int,
) -> tuple[tuple[float, ...], ...]:
    if not payload.strip():
        raise EmbeddingResponseError("Embedding provider returned an empty response")
    try:
        parsed = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EmbeddingResponseError(f"Malformed embedding provider JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise EmbeddingResponseError("Embedding provider response must be a JSON object")
    data = parsed.get("data")
    if not isinstance(data, list):
        raise EmbeddingResponseError("Embedding provider response is missing data")
    if len(data) != expected_count:
        raise EmbeddingResponseError(
            f"Embedding provider returned {len(data)} embeddings for {expected_count} inputs"
        )
    indexed: dict[int, Any] = {}
    for position, item in enumerate(data):
        if not isinstance(item, dict):
            raise EmbeddingResponseError("Embedding provider data entries must be objects")
        raw_index = item.get("index", position)
        if isinstance(raw_index, bool) or not isinstance(raw_index, int):
            raise EmbeddingResponseError("Embedding provider entry index must be an integer")
        if raw_index in indexed or not 0 <= raw_index < expected_count:
            raise EmbeddingResponseError("Embedding provider entry indices are invalid")
        indexed[raw_index] = item.get("embedding")
    ordered = [indexed[index] for index in range(expected_count)]
    for embedding in ordered:
        if not isinstance(embedding, list):
            raise EmbeddingResponseError("Embedding provider entry is missing an embedding list")
    return validate_vectors(space, ordered, expected_count=expected_count)


class OpenAICompatibleEmbeddingProvider:
    """Text-only HTTP provider for OpenAI-compatible embedding endpoints."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        transport: EmbeddingHttpTransport | None = None,
        timeout: float = 60.0,
        max_response_bytes: int = 20 * 1024 * 1024,
        max_retries: int = 3,
        retry_base_delay_seconds: float = 1.0,
        max_retry_delay_seconds: float = 30.0,
        batch_size: int = DEFAULT_BATCH_SIZE,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        try:
            validated = validate_http_url(base_url)
        except ValueError as exc:
            raise EmbeddingConfigurationError(
                f"Invalid embedding API URL (EULE_EMBEDDING_API_URL): {exc}"
            ) from exc
        if not isinstance(api_key, str) or not api_key.strip():
            raise EmbeddingConfigurationError("Embedding provider API key must not be empty")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if isinstance(max_response_bytes, bool) or max_response_bytes < 1:
            raise ValueError("max_response_bytes must be positive")
        if isinstance(max_retries, bool) or max_retries < 0:
            raise ValueError("max_retries must not be negative")
        if retry_base_delay_seconds < 0 or max_retry_delay_seconds < 0:
            raise ValueError("retry delays must not be negative")
        if isinstance(batch_size, bool) or batch_size < 1:
            raise ValueError("batch_size must be positive")
        self._base_url = validated.rstrip("/")
        self._api_key = api_key.strip()
        self._transport = transport or UrllibEmbeddingHttpTransport()
        self._timeout = timeout
        self._max_response_bytes = max_response_bytes
        self._max_retries = max_retries
        self._retry_base_delay_seconds = retry_base_delay_seconds
        self._max_retry_delay_seconds = max_retry_delay_seconds
        self._batch_size = batch_size
        self._sleep = sleep

    @property
    def name(self) -> str:
        return PROVIDER_NAME

    @property
    def max_batch_size(self) -> int:
        return self._batch_size

    @property
    def endpoint_url(self) -> str:
        return f"{self._base_url}{EMBEDDINGS_PATH}"

    def supports(self, modality: Modality) -> bool:
        return modality in SUPPORTED_MODALITIES

    def embed_batch(
        self,
        space: EmbeddingSpaceSpec,
        inputs: Sequence[EmbeddingInput],
        *,
        task: EmbeddingTask = "document",
    ) -> tuple[tuple[float, ...], ...]:
        del task  # The OpenAI-compatible API has no document/query parameter.
        if space.provider != PROVIDER_NAME:
            raise EmbeddingConfigurationError(
                f"Provider {PROVIDER_NAME!r} cannot serve space {space.name!r} "
                f"configured for provider {space.provider!r}"
            )
        if any(not self.supports(modality) for modality in space.modalities):
            raise EmbeddingConfigurationError(
                f"Provider {PROVIDER_NAME!r} does not support the modalities of space "
                f"{space.name!r} ({', '.join(space.modalities)}); it is text-only"
            )
        if not inputs:
            return ()
        texts: list[str] = []
        for item in inputs:
            if isinstance(item, ImageInput):
                raise EmbeddingConfigurationError(
                    f"Provider {PROVIDER_NAME!r} does not support image inputs; "
                    "use an image-capable provider adapter for image spaces"
                )
            if not isinstance(item, TextInput):
                raise EmbeddingPermanentError("Unsupported embedding input type")
            if not item.text.strip():
                raise EmbeddingPermanentError("Embedding text input must not be blank")
            texts.append(item.text)

        payload = json.dumps(
            {"model": space.model, "input": texts},
            separators=(",", ":"),
        ).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Content-Length": str(len(payload)),
        }
        url = self.endpoint_url
        attempts = self._max_retries + 1
        for attempt in range(attempts):
            retry_after: float | None = None
            try:
                response = self._transport.post_json(
                    url,
                    headers=headers,
                    body=payload,
                    timeout=self._timeout,
                    max_response_bytes=self._max_response_bytes,
                )
            except EmbeddingPermanentError:
                raise
            except EmbeddingTransientError as exc:
                error = exc
            except TimeoutError:
                error = EmbeddingTransientError(f"Timed out requesting {url}")
            except (ConnectionError, OSError) as exc:
                error = EmbeddingTransientError(f"Failed to request {url}: {exc}")
            else:
                status = response.status_code
                if 200 <= status < 300:
                    body = bytes(response.body)
                    if len(body) > self._max_response_bytes:
                        raise EmbeddingPermanentError(
                            f"Embedding response from {url} exceeded "
                            f"{self._max_response_bytes} bytes"
                        )
                    return _parse_embedding_response(
                        space,
                        body,
                        expected_count=len(texts),
                    )
                retry_after = _parse_retry_after(response.headers)
                if status in _RETRYABLE_STATUS_CODES or status >= 500:
                    error = EmbeddingTransientError(
                        f"Embedding provider returned HTTP {status} for {url}"
                    )
                else:
                    raise EmbeddingPermanentError(
                        f"Embedding provider returned HTTP {status} for {url}"
                    )
            if attempt + 1 >= attempts:
                raise error
            if retry_after is not None:
                delay = min(self._max_retry_delay_seconds, retry_after)
            else:
                delay = min(
                    self._max_retry_delay_seconds,
                    self._retry_base_delay_seconds * (2**attempt),
                )
            self._sleep(delay)
        raise EmbeddingTransientError(f"Embedding request failed for {url}")
