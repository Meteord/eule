"""Note CRUD endpoints (ADR 0005, ADR 0006, ADR 0015)."""

import logging
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.api.dependencies import (
    get_categories_repository,
    get_current_user_id,
    get_embedding_service,
    get_notes_repository,
    get_ratings_repository,
)
from app.api.errors import ApiError, ErrorResponse
from app.graph.categories import CategoryRepositoryProtocol
from app.graph.notes import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    NoteCreateInput,
    NoteKind,
    NoteLink,
    NoteLinkType,
    NoteParent,
    NoteRecord,
    NoteRepositoryProtocol,
    NoteUpdateInput,
    ParentType,
)
from app.graph.ratings import RatingRepositoryProtocol
from app.search.service import EmbeddingService

logger = logging.getLogger(__name__)

router = APIRouter(tags=["notes"])

PARENT_QUERY_DESCRIPTION = (
    "Parent reference as `<type>:<id>`, where `<type>` is one of `paper`, `section`, "
    "`figure` or `note` and `<id>` is the parent node's UUID. Example: "
    "`paper:11111111-1111-1111-1111-111111111111`. Lists direct notes whose single "
    "`PART_OF` edge points at that parent."
)
PARENT_QUERY_PATTERN = r"^(paper|section|figure|note):[^:]+$"


class NoteParentModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: ParentType
    id: str = Field(min_length=1)

    @field_validator("id")
    @classmethod
    def _strip_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be blank")
        return cleaned


class NoteLinkModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: NoteLinkType
    note_id: str = Field(min_length=1)

    @field_validator("note_id")
    @classmethod
    def _strip_note_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be blank")
        return cleaned


def _validate_title(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return value


def _validate_citation_ids(value: list[str]) -> list[str]:
    cleaned_ids: list[str] = []
    for item in value:
        cleaned = item.strip()
        if not cleaned:
            raise ValueError("citation ids must not be blank")
        cleaned_ids.append(cleaned)
    return cleaned_ids


class NoteCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: NoteKind
    title: str = Field(min_length=1)
    body: str
    parent: NoteParentModel
    citations: list[str] = Field(default_factory=list)
    links: list[NoteLinkModel] = Field(default_factory=list)

    @field_validator("title")
    @classmethod
    def _validate_title(cls, value: str) -> str:
        return _validate_title(value)

    @field_validator("citations")
    @classmethod
    def _validate_citations(cls, value: list[str]) -> list[str]:
        return _validate_citation_ids(value)


class NoteUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: NoteKind | None = None
    title: str | None = Field(default=None, min_length=1)
    body: str | None = None
    parent: NoteParentModel | None = None
    citations: list[str] | None = None
    links: list[NoteLinkModel] | None = None

    @field_validator("title")
    @classmethod
    def _validate_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_title(value)

    @field_validator("citations")
    @classmethod
    def _validate_citations(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _validate_citation_ids(value)

    @model_validator(mode="after")
    def _reject_explicit_nulls(self) -> "NoteUpdateRequest":
        null_fields = sorted(
            field_name for field_name in self.model_fields_set if getattr(self, field_name) is None
        )
        if null_fields:
            raise ValueError(f"Fields must not be null: {', '.join(null_fields)}")
        return self


class NoteResponse(BaseModel):
    id: str
    kind: NoteKind
    title: str
    body: str
    parent: NoteParentModel
    citations: list[str] = Field(default_factory=list)
    links: list[NoteLinkModel] = Field(default_factory=list)
    created_at: str
    updated_at: str
    detached_from_type: str | None = None
    detached_from_id: str | None = None
    detached_from_label: str | None = None
    detached_from_snapshot: str | None = None
    category_ids: list[str] = Field(default_factory=list)
    rating: int | None = None


class NoteListResponse(BaseModel):
    items: list[NoteResponse]
    limit: int
    offset: int
    total: int


def _note_response(
    record: NoteRecord,
    *,
    category_ids: list[str] | None = None,
    rating: int | None = None,
) -> NoteResponse:
    return NoteResponse(
        id=record.id,
        kind=record.kind,
        title=record.title,
        body=record.body,
        parent=NoteParentModel(type=record.parent.type, id=record.parent.id),
        citations=list(record.citations),
        links=[NoteLinkModel(type=link.type, note_id=link.note_id) for link in record.links],
        created_at=record.created_at,
        updated_at=record.updated_at,
        detached_from_type=record.detached_from_type,
        detached_from_id=record.detached_from_id,
        detached_from_label=record.detached_from_label,
        detached_from_snapshot=record.detached_from_snapshot,
        category_ids=list(category_ids or []),
        rating=rating,
    )


def _enrich_notes(
    records: list[NoteRecord] | tuple[NoteRecord, ...],
    *,
    categories: CategoryRepositoryProtocol,
    ratings: RatingRepositoryProtocol,
    user_id: str,
) -> list[NoteResponse]:
    ids = [record.id for record in records]
    category_map = categories.category_ids_for_targets("note", ids)
    rating_map = ratings.get_ratings("note", ids, user_id=user_id) if ids else {}
    return [
        _note_response(
            record,
            category_ids=list(category_map.get(record.id, ())),
            rating=(rating_map[record.id].relevance if record.id in rating_map else None),
        )
        for record in records
    ]


def _parent_input(model: NoteParentModel) -> NoteParent:
    return NoteParent(type=model.type, id=model.id)


def _link_inputs(models: list[NoteLinkModel]) -> tuple[NoteLink, ...]:
    return tuple(NoteLink(type=model.type, note_id=model.note_id) for model in models)


def _create_input(payload: NoteCreateRequest) -> NoteCreateInput:
    return NoteCreateInput(
        kind=payload.kind,
        title=payload.title,
        body=payload.body,
        parent=_parent_input(payload.parent),
        citations=tuple(payload.citations),
        links=_link_inputs(payload.links),
    )


def _update_input(payload: NoteUpdateRequest) -> NoteUpdateInput:
    fields = payload.model_fields_set
    parent = payload.parent
    citations = payload.citations
    links = payload.links
    return NoteUpdateInput(
        kind=payload.kind if "kind" in fields else None,
        title=payload.title if "title" in fields else None,
        body=payload.body if "body" in fields else None,
        parent=_parent_input(parent) if "parent" in fields and parent is not None else None,
        citations=tuple(citations) if "citations" in fields and citations is not None else None,
        links=_link_inputs(links) if "links" in fields and links is not None else None,
    )


def _embed_note_best_effort(service: EmbeddingService, record: NoteRecord) -> None:
    """Embed a committed note; failures are logged and repaired by backfill."""

    try:
        service.embed_note(record.id, title=record.title, body=record.body)
    except Exception as exc:  # noqa: BLE001 - embedding must never reject a saved note
        logger.warning(
            "Embedding note %s failed (%s); run the embedding backfill to repair it",
            record.id,
            type(exc).__name__,
        )


def _parse_parent_query(value: str) -> NoteParent:
    parent_type, separator, parent_id = value.partition(":")
    if not separator or not parent_id:
        raise ApiError(
            422,
            "validation_error",
            "Request validation failed",
            {"errors": [{"loc": ["query", "parent"], "msg": "must be <type>:<id>"}]},
        )
    return NoteParent(type=cast(ParentType, parent_type), id=parent_id)


@router.post(
    "/notes",
    response_model=NoteResponse,
    status_code=201,
    summary="Create a note",
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
def create_note(
    payload: NoteCreateRequest,
    repository: Annotated[NoteRepositoryProtocol, Depends(get_notes_repository)],
    user_id: Annotated[str, Depends(get_current_user_id)],
    embedding_service: Annotated[EmbeddingService, Depends(get_embedding_service)],
) -> NoteResponse:
    record = repository.create(_create_input(payload), user_id=user_id)
    _embed_note_best_effort(embedding_service, record)
    return _note_response(record)


@router.get(
    "/notes",
    response_model=NoteListResponse,
    summary="List notes by parent",
    responses={404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def list_notes(
    repository: Annotated[NoteRepositoryProtocol, Depends(get_notes_repository)],
    categories: Annotated[CategoryRepositoryProtocol, Depends(get_categories_repository)],
    ratings: Annotated[RatingRepositoryProtocol, Depends(get_ratings_repository)],
    user_id: Annotated[str, Depends(get_current_user_id)],
    parent: Annotated[
        str,
        Query(
            description=PARENT_QUERY_DESCRIPTION,
            pattern=PARENT_QUERY_PATTERN,
            examples=["paper:11111111-1111-1111-1111-111111111111"],
        ),
    ],
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> NoteListResponse:
    page = repository.list_by_parent(_parse_parent_query(parent), limit=limit, offset=offset)
    return NoteListResponse(
        items=_enrich_notes(
            page.items,
            categories=categories,
            ratings=ratings,
            user_id=user_id,
        ),
        limit=page.limit,
        offset=page.offset,
        total=page.total,
    )


@router.get(
    "/notes/{note_id}",
    response_model=NoteResponse,
    summary="Get a note",
    responses={404: {"model": ErrorResponse}},
)
def get_note(
    note_id: str,
    repository: Annotated[NoteRepositoryProtocol, Depends(get_notes_repository)],
    categories: Annotated[CategoryRepositoryProtocol, Depends(get_categories_repository)],
    ratings: Annotated[RatingRepositoryProtocol, Depends(get_ratings_repository)],
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> NoteResponse:
    record = repository.get(note_id)
    if record is None:
        raise ApiError(404, "not_found", "Note not found", {"id": note_id})
    return _enrich_notes(
        [record],
        categories=categories,
        ratings=ratings,
        user_id=user_id,
    )[0]


@router.patch(
    "/notes/{note_id}",
    response_model=NoteResponse,
    summary="Update a note",
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
def update_note(
    note_id: str,
    payload: NoteUpdateRequest,
    repository: Annotated[NoteRepositoryProtocol, Depends(get_notes_repository)],
    categories: Annotated[CategoryRepositoryProtocol, Depends(get_categories_repository)],
    ratings: Annotated[RatingRepositoryProtocol, Depends(get_ratings_repository)],
    user_id: Annotated[str, Depends(get_current_user_id)],
    embedding_service: Annotated[EmbeddingService, Depends(get_embedding_service)],
) -> NoteResponse:
    record = repository.update(note_id, _update_input(payload))
    if record is None:
        raise ApiError(404, "not_found", "Note not found", {"id": note_id})
    _embed_note_best_effort(embedding_service, record)
    return _enrich_notes(
        [record],
        categories=categories,
        ratings=ratings,
        user_id=user_id,
    )[0]


@router.delete(
    "/notes/{note_id}",
    status_code=204,
    summary="Delete a leaf note",
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
    },
)
def delete_note(
    note_id: str,
    repository: Annotated[NoteRepositoryProtocol, Depends(get_notes_repository)],
) -> None:
    if not repository.delete(note_id):
        raise ApiError(404, "not_found", "Note not found", {"id": note_id})
    return None
