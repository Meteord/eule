"""Embedding provider boundary (ADR 0009, ADR 0010).

All embedding calls go through :class:`EmbeddingProvider`. Inputs are typed
text or image values, every call carries a document versus query task hint,
and providers expose a maximum batch size. :func:`embed_in_batches` and
:func:`iter_embedding_batches` enforce batching and validate returned vectors
against the space dimension from the registry before callers store them.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from app.search.registry import (
    EmbeddingSpaceSpec,
    EmbeddingTask,
    Modality,
)


class EmbeddingError(RuntimeError):
    """Base error for embedding failures."""


class EmbeddingConfigurationError(EmbeddingError):
    """The configured provider or space cannot satisfy an embedding request."""


class EmbeddingPermanentError(EmbeddingError):
    """A failure that will not succeed by retrying."""


class EmbeddingTransientError(EmbeddingError):
    """A retryable provider/transport failure (timeouts, rate limits, 5xx)."""


class EmbeddingResponseError(EmbeddingPermanentError):
    """A provider returned a malformed response."""


class EmbeddingDimensionError(EmbeddingResponseError):
    """A provider returned a vector with the wrong dimension count."""

    def __init__(self, space: EmbeddingSpaceSpec, actual_dimensions: int) -> None:
        self.space = space.name
        self.expected_dimensions = space.dims
        self.actual_dimensions = actual_dimensions
        super().__init__(
            f"Embedding space {space.name!r} expects {space.dims} dimensions, "
            f"provider returned {actual_dimensions}"
        )


@dataclass(frozen=True, slots=True)
class TextInput:
    """Text passed to an embedding provider."""

    text: str

    def __post_init__(self) -> None:
        if not isinstance(self.text, str):
            raise TypeError("text input must be a string")


@dataclass(frozen=True, slots=True)
class ImageInput:
    """Encoded image bytes passed to a multimodal embedding provider."""

    data: bytes
    mime_type: str = "image/png"

    def __post_init__(self) -> None:
        if not isinstance(self.data, (bytes, bytearray, memoryview)):
            raise TypeError("image input data must be bytes-like")
        if not self.data:
            raise ValueError("image input data must not be empty")
        if not isinstance(self.mime_type, str) or "/" not in self.mime_type:
            raise ValueError("image input mime_type must be set")


EmbeddingInput = TextInput | ImageInput


def input_modality(value: EmbeddingInput) -> Modality:
    if isinstance(value, TextInput):
        return "text"
    return "image"


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Provider interface shared by real adapters and test fakes."""

    @property
    def name(self) -> str: ...

    @property
    def max_batch_size(self) -> int: ...

    def supports(self, modality: Modality) -> bool: ...

    def embed_batch(
        self,
        space: EmbeddingSpaceSpec,
        inputs: Sequence[EmbeddingInput],
        *,
        task: EmbeddingTask = "document",
    ) -> tuple[tuple[float, ...], ...]: ...


@dataclass(frozen=True, slots=True)
class EmbeddingProviders:
    """A set of providers keyed by the provider name configured in spaces."""

    providers: Mapping[str, EmbeddingProvider]

    def get(self, provider_name: str) -> EmbeddingProvider:
        provider = self.providers.get(provider_name)
        if provider is None:
            known = ", ".join(sorted(self.providers)) or "(none)"
            raise EmbeddingConfigurationError(
                f"No embedding provider configured for {provider_name!r}; available: {known}"
            )
        if provider.name != provider_name:
            raise EmbeddingConfigurationError(
                f"Embedding provider {provider_name!r} registered under mismatched name "
                f"{provider.name!r}"
            )
        return provider

    def for_space(self, space: EmbeddingSpaceSpec) -> EmbeddingProvider:
        return self.get(space.provider)


def validate_vectors(
    space: EmbeddingSpaceSpec,
    vectors: Sequence[Sequence[float]],
    *,
    expected_count: int,
) -> tuple[tuple[float, ...], ...]:
    """Validate provider output count, dimensions and finite numeric values."""

    if len(vectors) != expected_count:
        raise EmbeddingResponseError(
            f"Embedding space {space.name!r}: provider returned {len(vectors)} vectors "
            f"for {expected_count} inputs"
        )
    validated: list[tuple[float, ...]] = []
    for index, vector in enumerate(vectors):
        if isinstance(vector, (str, bytes)) or not isinstance(vector, Sequence):
            raise EmbeddingResponseError(
                f"Embedding space {space.name!r}: vector {index} is not a list of numbers"
            )
        if len(vector) != space.dims:
            raise EmbeddingDimensionError(space, len(vector))
        values: list[float] = []
        for value in vector:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise EmbeddingResponseError(
                    f"Embedding space {space.name!r}: vector {index} contains a non-numeric value"
                )
            coordinate = float(value)
            if not math.isfinite(coordinate):
                raise EmbeddingResponseError(
                    f"Embedding space {space.name!r}: vector {index} contains a non-finite value"
                )
            values.append(coordinate)
        validated.append(tuple(values))
    return tuple(validated)


def _provider_batch_size(provider: EmbeddingProvider) -> int:
    batch_size = provider.max_batch_size
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise EmbeddingConfigurationError(
            f"Embedding provider {provider.name!r} has an invalid max_batch_size"
        )
    return batch_size


def iter_embedding_batches(
    provider: EmbeddingProvider,
    space: EmbeddingSpaceSpec,
    inputs: Sequence[EmbeddingInput],
    *,
    task: EmbeddingTask = "document",
    batch_size: int | None = None,
) -> Iterator[tuple[int, tuple[tuple[float, ...], ...]]]:
    """Embed inputs in provider-sized batches, validating each result.

    Yields ``(start_index, vectors)`` pairs so callers can persist progress per
    batch. An empty input sequence yields nothing and performs no provider call.
    """

    if task not in ("document", "query"):
        raise ValueError(f"Unknown embedding task: {task!r}")
    if batch_size is not None and (
        isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1
    ):
        raise ValueError("batch_size must be a positive integer")
    provider_limit = _provider_batch_size(provider)
    effective_batch_size = (
        min(provider_limit, batch_size) if batch_size is not None else provider_limit
    )
    for input_item in inputs:
        modality = input_modality(input_item)
        if modality not in space.modalities:
            raise EmbeddingConfigurationError(
                f"Embedding space {space.name!r} does not accept {modality} inputs"
            )
        if not provider.supports(modality):
            raise EmbeddingConfigurationError(
                f"Embedding provider {provider.name!r} does not support {modality} inputs "
                f"required by space {space.name!r}"
            )
    for start in range(0, len(inputs), effective_batch_size):
        batch = inputs[start : start + effective_batch_size]
        vectors = provider.embed_batch(space, batch, task=task)
        validated = validate_vectors(space, vectors, expected_count=len(batch))
        yield start, validated


def embed_in_batches(
    provider: EmbeddingProvider,
    space: EmbeddingSpaceSpec,
    inputs: Sequence[EmbeddingInput],
    *,
    task: EmbeddingTask = "document",
    batch_size: int | None = None,
) -> tuple[tuple[float, ...], ...]:
    """Collect :func:`iter_embedding_batches` into a single ordered tuple."""

    vectors: list[tuple[float, ...]] = []
    for _, batch_vectors in iter_embedding_batches(
        provider,
        space,
        inputs,
        task=task,
        batch_size=batch_size,
    ):
        vectors.extend(batch_vectors)
    return tuple(vectors)
