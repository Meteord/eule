"""FastAPI application entry point."""

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.categories import router as categories_router
from app.api.content import router as content_router
from app.api.errors import register_error_handlers
from app.api.health import router as health_router
from app.api.ingest import router as ingest_router
from app.api.jobs import router as jobs_router
from app.api.notes import router as notes_router
from app.api.papers import router as papers_router
from app.api.ratings import router as ratings_router
from app.api.search import router as search_router
from app.api.web_pages import router as web_pages_router
from app.core.config import (
    DEFAULT_RETRIEVAL_OVERFETCH_FACTOR,
    DEFAULT_RETRIEVAL_RRF_K,
    DEFAULT_RETRIEVAL_TOP_K,
    Settings,
    get_settings,
)
from app.graph.categories import CategoriesRepository, CategoryRepositoryProtocol
from app.graph.content import ContentRepository, ContentRepositoryProtocol
from app.graph.driver import GraphClient, Neo4jClient
from app.graph.notes import NoteRepositoryProtocol, NotesRepository
from app.graph.papers import PaperRepositoryProtocol, PapersRepository
from app.graph.ratings import RatingRepositoryProtocol, RatingsRepository
from app.graph.schema import apply_schema
from app.graph.web_pages import WebPagesRepository
from app.ingest.http import HttpClient
from app.ingest.lookup import IdentifierLookupProvider
from app.llm.service import LLMService
from app.search.anchors import EntityAnchorService
from app.search.factory import build_embedding_service
from app.search.graph_models import GraphRepositoryProtocol
from app.search.graph_repository import Neo4jGraphRepository
from app.search.registry import EmbeddingSpaceRegistry, parse_embedding_spaces
from app.search.related import RelatedPapersService
from app.search.repository import Neo4jSearchRepository
from app.search.retrieval import SearchService
from app.search.service import EmbeddingService
from app.search.store import Neo4jVectorStore
from app.search.walk import GraphWalkService, WalkConfig
from app.storage import BlobStore, create_blob_store
from app.workers.jobs import JobService

API_V1_PREFIX = "/api/v1"


def _connection_error_message(uri: str | None, exc: Exception) -> str:
    target = f" at {uri}" if uri else ""
    return (
        f"Could not connect to Neo4j{target}: {type(exc).__name__}: {exc}. "
        "Check that Neo4j is running and that EULE_NEO4J_URI, EULE_NEO4J_USER and "
        "EULE_NEO4J_PASSWORD are correct."
    )


def _schema_error_message(uri: str | None, exc: Exception) -> str:
    target = f" at {uri}" if uri else ""
    return f"Could not apply Neo4j schema{target}: {type(exc).__name__}: {exc}"


def create_app(
    settings: Settings | None = None,
    neo4j_client: GraphClient | None = None,
    schema_bootstrap: Callable[[GraphClient], None] = apply_schema,
    papers_repository: PaperRepositoryProtocol | None = None,
    notes_repository: NoteRepositoryProtocol | None = None,
    categories_repository: CategoryRepositoryProtocol | None = None,
    ratings_repository: RatingRepositoryProtocol | None = None,
    content_repository: ContentRepositoryProtocol | None = None,
    job_service: JobService | None = None,
    blob_store: BlobStore | None = None,
    embedding_service: EmbeddingService | None = None,
    llm_service: LLMService | None = None,
    search_service: SearchService | None = None,
    graph_repository: GraphRepositoryProtocol | None = None,
    graph_walk_service: GraphWalkService | None = None,
    anchor_service: EntityAnchorService | None = None,
    related_papers_service: RelatedPapersService | None = None,
    identifier_lookup_provider: IdentifierLookupProvider | None = None,
    identifier_lookup_http: HttpClient | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        resolved_settings = settings
        if neo4j_client is not None:
            client = neo4j_client
            uri = resolved_settings.neo4j_uri if resolved_settings is not None else None
        else:
            resolved_settings = resolved_settings or get_settings()
            client = Neo4jClient.from_settings(resolved_settings)
            uri = resolved_settings.neo4j_uri

        resolved_blob_store = blob_store
        if resolved_blob_store is None and resolved_settings is not None:
            resolved_blob_store = create_blob_store(resolved_settings)

        try:
            client.verify_connectivity()
        except Exception as exc:
            client.close()
            raise RuntimeError(_connection_error_message(uri, exc)) from exc

        embedding_registry = (
            parse_embedding_spaces(resolved_settings.embedding_spaces)
            if resolved_settings is not None
            else EmbeddingSpaceRegistry()
        )

        try:
            if schema_bootstrap is apply_schema:
                apply_schema(client, embedding_registry)
            else:
                schema_bootstrap(client)
        except Exception as exc:
            client.close()
            raise RuntimeError(_schema_error_message(uri, exc)) from exc

        resolved_embedding_service = embedding_service
        if resolved_embedding_service is None:
            if resolved_settings is not None:
                resolved_embedding_service = build_embedding_service(
                    resolved_settings,
                    client=client,
                    blob_store=resolved_blob_store,
                )
            else:
                resolved_embedding_service = EmbeddingService(
                    registry=embedding_registry,
                    store=Neo4jVectorStore(client),
                    blob_store=resolved_blob_store,
                )

        resolved_llm_service = llm_service
        if resolved_llm_service is None:
            resolved_llm_service = LLMService(resolved_settings)
            if resolved_settings is not None and resolved_llm_service.configured:
                try:
                    resolved_llm_service.require_model()
                except Exception:
                    await resolved_llm_service.aclose()
                    client.close()
                    raise

        resolved_graph_repository = graph_repository or Neo4jGraphRepository(
            client,
            registry=embedding_registry,
        )
        walk_config = (
            WalkConfig.from_settings(resolved_settings)
            if resolved_settings is not None
            else WalkConfig()
        )
        resolved_graph_walk_service = graph_walk_service or GraphWalkService(
            repository=resolved_graph_repository,
            config=walk_config,
        )
        resolved_anchor_service = anchor_service or EntityAnchorService(
            repository=resolved_graph_repository,
        )
        resolved_related_papers_service = related_papers_service or RelatedPapersService(
            repository=resolved_graph_repository,
            walk_service=resolved_graph_walk_service,
        )

        resolved_search_service = search_service
        if resolved_search_service is None:
            resolved_search_service = SearchService(
                repository=Neo4jSearchRepository(client),
                embedding_service=resolved_embedding_service,
                rrf_k=(
                    resolved_settings.retrieval_rrf_k
                    if resolved_settings is not None
                    else DEFAULT_RETRIEVAL_RRF_K
                ),
                overfetch_factor=(
                    resolved_settings.retrieval_overfetch_factor
                    if resolved_settings is not None
                    else DEFAULT_RETRIEVAL_OVERFETCH_FACTOR
                ),
                default_top_k=(
                    resolved_settings.retrieval_top_k
                    if resolved_settings is not None
                    else DEFAULT_RETRIEVAL_TOP_K
                ),
            )

        app.state.neo4j = client
        app.state.papers_repository = papers_repository or PapersRepository(client)
        app.state.web_pages_repository = WebPagesRepository(client)
        app.state.notes_repository = notes_repository or NotesRepository(client)
        app.state.categories_repository = categories_repository or CategoriesRepository(client)
        app.state.ratings_repository = ratings_repository or RatingsRepository(client)
        app.state.content_repository = content_repository or ContentRepository(client)
        app.state.job_service = job_service
        app.state.blob_store = resolved_blob_store
        app.state.settings = resolved_settings
        app.state.embedding_registry = embedding_registry
        app.state.embedding_service = resolved_embedding_service
        app.state.llm_service = resolved_llm_service
        app.state.search_service = resolved_search_service
        app.state.graph_repository = resolved_graph_repository
        app.state.graph_walk_service = resolved_graph_walk_service
        app.state.anchor_service = resolved_anchor_service
        app.state.related_papers_service = resolved_related_papers_service
        app.state.identifier_lookup_provider = identifier_lookup_provider
        app.state.identifier_lookup_http = identifier_lookup_http
        try:
            yield
        finally:
            await resolved_llm_service.aclose()
            client.close()

    app = FastAPI(
        title="Eule API",
        version="0.1.0",
        docs_url="/api/docs",
        openapi_url="/openapi.json",
        redoc_url=None,
        lifespan=lifespan,
    )
    register_error_handlers(app)
    app.include_router(health_router, prefix=API_V1_PREFIX)
    app.include_router(ingest_router, prefix=API_V1_PREFIX)
    app.include_router(papers_router, prefix=API_V1_PREFIX)
    app.include_router(content_router, prefix=API_V1_PREFIX)
    app.include_router(jobs_router, prefix=API_V1_PREFIX)
    app.include_router(notes_router, prefix=API_V1_PREFIX)
    app.include_router(categories_router, prefix=API_V1_PREFIX)
    app.include_router(ratings_router, prefix=API_V1_PREFIX)
    app.include_router(search_router, prefix=API_V1_PREFIX)
    app.include_router(web_pages_router, prefix=API_V1_PREFIX)
    return app


app = create_app()
