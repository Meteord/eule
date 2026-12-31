"""Build embedding providers and services from configuration."""

from __future__ import annotations

from collections.abc import Mapping

from app.core.config import Settings
from app.graph.driver import GraphClient
from app.search.openai_compatible import (
    DEFAULT_BATCH_SIZE,
    PROVIDER_NAME,
    EmbeddingHttpTransport,
    OpenAICompatibleEmbeddingProvider,
)
from app.search.provider import (
    EmbeddingConfigurationError,
    EmbeddingProvider,
    EmbeddingProviders,
)
from app.search.registry import EmbeddingSpaceRegistry, parse_embedding_spaces
from app.search.service import EmbeddingService
from app.search.store import Neo4jVectorStore
from app.storage.blobs import BlobStore

REGISTERED_PROVIDER_NAMES: tuple[str, ...] = (PROVIDER_NAME,)


def build_embedding_providers(
    settings: Settings,
    *,
    transport: EmbeddingHttpTransport | None = None,
    providers: Mapping[str, EmbeddingProvider] | None = None,
) -> EmbeddingProviders:
    """Build the provider set needed by the configured spaces.

    An empty registry needs no provider. Configuration is validated eagerly:
    unknown provider names, modalities the adapter does not support and missing
    endpoint/key settings fail clearly instead of surfacing on first use.
    """

    registry = parse_embedding_spaces(settings.embedding_spaces)
    resolved: dict[str, EmbeddingProvider] = dict(providers or {})
    for spec in registry:
        if spec.provider not in REGISTERED_PROVIDER_NAMES and spec.provider not in resolved:
            known = ", ".join(REGISTERED_PROVIDER_NAMES)
            raise EmbeddingConfigurationError(
                f"Space {spec.name!r} names unknown embedding provider "
                f"{spec.provider!r}; available providers: {known}"
            )
    for provider_name in sorted({spec.provider for spec in registry}):
        if provider_name in resolved:
            continue
        if provider_name == PROVIDER_NAME:
            resolved[provider_name] = _build_openai_compatible(
                settings,
                registry=registry,
                transport=transport,
            )
    providers_set = EmbeddingProviders(resolved)
    _check_space_capabilities(registry, providers_set)
    return providers_set


def _build_openai_compatible(
    settings: Settings,
    *,
    registry: EmbeddingSpaceRegistry,
    transport: EmbeddingHttpTransport | None,
) -> OpenAICompatibleEmbeddingProvider:
    missing: list[str] = []
    if settings.embedding_api_url is None:
        missing.append("EULE_EMBEDDING_API_URL")
    if settings.embedding_api_key is None:
        missing.append("EULE_EMBEDDING_API_KEY")
    if missing:
        spaces = ", ".join(spec.name for spec in registry if spec.provider == PROVIDER_NAME)
        raise EmbeddingConfigurationError(
            f"Embedding provider {PROVIDER_NAME!r} (spaces: {spaces}) requires: "
            + ", ".join(missing)
        )
    assert settings.embedding_api_url is not None
    assert settings.embedding_api_key is not None
    return OpenAICompatibleEmbeddingProvider(
        base_url=settings.embedding_api_url,
        api_key=settings.embedding_api_key.get_secret_value(),
        transport=transport,
        timeout=settings.embedding_timeout_seconds,
        max_response_bytes=settings.embedding_max_response_bytes,
        max_retries=settings.embedding_max_retries,
        retry_base_delay_seconds=settings.embedding_retry_base_delay_seconds,
        max_retry_delay_seconds=settings.embedding_max_retry_delay_seconds,
        batch_size=settings.embedding_batch_size or DEFAULT_BATCH_SIZE,
    )


def _check_space_capabilities(
    registry: EmbeddingSpaceRegistry,
    providers: EmbeddingProviders,
) -> None:
    for spec in registry:
        provider = providers.for_space(spec)
        unsupported = [modality for modality in spec.modalities if not provider.supports(modality)]
        if unsupported:
            raise EmbeddingConfigurationError(
                f"Space {spec.name!r} requires modalities {', '.join(unsupported)} that "
                f"provider {provider.name!r} does not support"
            )


def build_embedding_service(
    settings: Settings,
    *,
    client: GraphClient,
    blob_store: BlobStore | None,
    transport: EmbeddingHttpTransport | None = None,
    providers: Mapping[str, EmbeddingProvider] | None = None,
) -> EmbeddingService:
    """Build the embedding service for the configured spaces and graph client."""

    registry = parse_embedding_spaces(settings.embedding_spaces)
    provider_set = build_embedding_providers(
        settings,
        transport=transport,
        providers=providers,
    )
    return EmbeddingService(
        registry=registry,
        providers=provider_set,
        store=Neo4jVectorStore(client),
        blob_store=blob_store,
        batch_size=settings.embedding_batch_size,
    )
