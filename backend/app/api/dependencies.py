"""Shared FastAPI dependencies for repositories and the acting user (ADR 0006)."""

from typing import cast

from fastapi import Request

from app.graph.categories import CategoryRepositoryProtocol
from app.graph.content import ContentRepositoryProtocol
from app.graph.notes import NoteRepositoryProtocol
from app.graph.papers import PaperRepositoryProtocol
from app.graph.ratings import RatingRepositoryProtocol
from app.graph.schema import LOCAL_USER_ID
from app.graph.web_pages import WebPageRepositoryProtocol
from app.ingest.http import HttpClient, UrllibHttpClient
from app.ingest.lookup import IdentifierLookupProvider, OpenAlexLookupProvider
from app.llm.service import LLMService
from app.search.anchors import EntityAnchorService
from app.search.related import RelatedPapersService
from app.search.retrieval import SearchService
from app.search.service import EmbeddingService
from app.search.walk import GraphWalkService
from app.storage.blobs import BlobStore
from app.workers.jobs import JobService


def get_papers_repository(request: Request) -> PaperRepositoryProtocol:
    return cast(PaperRepositoryProtocol, request.app.state.papers_repository)


def get_web_pages_repository(request: Request) -> WebPageRepositoryProtocol:
    return cast(WebPageRepositoryProtocol, request.app.state.web_pages_repository)


def get_content_repository(request: Request) -> ContentRepositoryProtocol:
    return cast(ContentRepositoryProtocol, request.app.state.content_repository)


def get_notes_repository(request: Request) -> NoteRepositoryProtocol:
    return cast(NoteRepositoryProtocol, request.app.state.notes_repository)


def get_categories_repository(request: Request) -> CategoryRepositoryProtocol:
    return cast(CategoryRepositoryProtocol, request.app.state.categories_repository)


def get_ratings_repository(request: Request) -> RatingRepositoryProtocol:
    return cast(RatingRepositoryProtocol, request.app.state.ratings_repository)


def get_current_user_id() -> str:
    """Return the acting user id; the seeded local user until auth exists (ADR 0006)."""

    return LOCAL_USER_ID


def get_blob_store(request: Request) -> BlobStore:
    store = getattr(request.app.state, "blob_store", None)
    if store is None:
        raise RuntimeError("Blob store is not configured")
    return cast(BlobStore, store)


def get_embedding_service(request: Request) -> EmbeddingService:
    service = getattr(request.app.state, "embedding_service", None)
    if service is None:
        raise RuntimeError("Embedding service is not configured")
    return cast(EmbeddingService, service)


def get_llm_service(request: Request) -> LLMService:
    service = getattr(request.app.state, "llm_service", None)
    if service is None:
        raise RuntimeError("LLM service is not configured")
    return cast(LLMService, service)


def get_search_service(request: Request) -> SearchService:
    service = getattr(request.app.state, "search_service", None)
    if service is None:
        raise RuntimeError("Search service is not configured")
    return cast(SearchService, service)


def get_graph_walk_service(request: Request) -> GraphWalkService:
    service = getattr(request.app.state, "graph_walk_service", None)
    if service is None:
        raise RuntimeError("Graph walk service is not configured")
    return cast(GraphWalkService, service)


def get_anchor_service(request: Request) -> EntityAnchorService:
    service = getattr(request.app.state, "anchor_service", None)
    if service is None:
        raise RuntimeError("Entity anchor service is not configured")
    return cast(EntityAnchorService, service)


def get_related_papers_service(request: Request) -> RelatedPapersService:
    service = getattr(request.app.state, "related_papers_service", None)
    if service is None:
        raise RuntimeError("Related papers service is not configured")
    return cast(RelatedPapersService, service)


def get_job_service(request: Request) -> JobService:
    service = getattr(request.app.state, "job_service", None)
    if service is None:
        # Import lazily so API tests that do not touch jobs never create a queue.
        from app.workers.huey import build_job_service

        service = build_job_service(getattr(request.app.state, "settings", None))
        request.app.state.job_service = service
    return cast(JobService, service)


def get_identifier_lookup_provider(request: Request) -> IdentifierLookupProvider:
    provider = getattr(request.app.state, "identifier_lookup_provider", None)
    if provider is None:
        provider = OpenAlexLookupProvider()
        request.app.state.identifier_lookup_provider = provider
    return cast(IdentifierLookupProvider, provider)


def get_identifier_lookup_http(request: Request) -> HttpClient:
    http = getattr(request.app.state, "identifier_lookup_http", None)
    if http is None:
        http = UrllibHttpClient()
        request.app.state.identifier_lookup_http = http
    return cast(HttpClient, http)
