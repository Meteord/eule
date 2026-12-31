"""Category CRUD, taxonomy tree and paper/note membership endpoints (ADR 0004, ADR 0015)."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.api.dependencies import get_categories_repository
from app.api.errors import ApiError, ErrorResponse
from app.graph.categories import (
    CategoryCreateInput,
    CategoryRecord,
    CategoryRepositoryProtocol,
    CategoryTreeNode,
    CategoryUpdateInput,
)

router = APIRouter(tags=["categories"])


class CategoryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    description: str | None = None
    parent_id: str | None = Field(default=None, min_length=1)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value

    @field_validator("parent_id")
    @classmethod
    def _validate_parent_id(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value


class CategoryUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1)
    description: str | None = None
    parent_id: str | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value

    @field_validator("parent_id")
    @classmethod
    def _validate_parent_id(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value

    @model_validator(mode="after")
    def _reject_explicit_null_name(self) -> "CategoryUpdateRequest":
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("name must not be null")
        return self


class CategoryResponse(BaseModel):
    id: str
    name: str
    description: str | None = None
    parent_id: str | None = None


class CategoryTreeNodeResponse(CategoryResponse):
    children: list["CategoryTreeNodeResponse"] = Field(default_factory=list)


class CategoryListResponse(BaseModel):
    items: list[CategoryTreeNodeResponse]
    total: int


CategoryTreeNodeResponse.model_rebuild()


def _category_response(record: CategoryRecord) -> CategoryResponse:
    return CategoryResponse(
        id=record.id,
        name=record.name,
        description=record.description,
        parent_id=record.parent_id,
    )


def _tree_node_response(node: CategoryTreeNode) -> CategoryTreeNodeResponse:
    record = node.category
    return CategoryTreeNodeResponse(
        id=record.id,
        name=record.name,
        description=record.description,
        parent_id=record.parent_id,
        children=[_tree_node_response(child) for child in node.children],
    )


def _count_tree_nodes(nodes: list[CategoryTreeNode]) -> int:
    return sum(1 + _count_tree_nodes(list(node.children)) for node in nodes)


def _create_input(payload: CategoryCreateRequest) -> CategoryCreateInput:
    return CategoryCreateInput(
        name=payload.name,
        description=payload.description,
        parent_id=payload.parent_id,
    )


def _update_input(payload: CategoryUpdateRequest) -> CategoryUpdateInput:
    fields = payload.model_fields_set
    return CategoryUpdateInput(
        name=payload.name if "name" in fields else None,
        description=payload.description if "description" in fields else None,
        set_description="description" in fields,
        parent_id=payload.parent_id if "parent_id" in fields else None,
        set_parent="parent_id" in fields,
    )


@router.post(
    "/categories",
    response_model=CategoryResponse,
    status_code=201,
    summary="Create a category",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
def create_category(
    payload: CategoryCreateRequest,
    repository: Annotated[CategoryRepositoryProtocol, Depends(get_categories_repository)],
) -> CategoryResponse:
    return _category_response(repository.create(_create_input(payload)))


@router.get(
    "/categories",
    response_model=CategoryListResponse,
    summary="List the category tree",
)
def list_categories(
    repository: Annotated[CategoryRepositoryProtocol, Depends(get_categories_repository)],
) -> CategoryListResponse:
    nodes = list(repository.list_tree())
    return CategoryListResponse(
        items=[_tree_node_response(node) for node in nodes],
        total=_count_tree_nodes(nodes),
    )


@router.patch(
    "/categories/{category_id}",
    response_model=CategoryResponse,
    summary="Update or reparent a category",
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
def update_category(
    category_id: str,
    payload: CategoryUpdateRequest,
    repository: Annotated[CategoryRepositoryProtocol, Depends(get_categories_repository)],
) -> CategoryResponse:
    record = repository.update(category_id, _update_input(payload))
    if record is None:
        raise ApiError(404, "not_found", "Category not found", {"id": category_id})
    return _category_response(record)


@router.delete(
    "/categories/{category_id}",
    status_code=204,
    summary="Delete a leaf category",
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
    },
)
def delete_category(
    category_id: str,
    repository: Annotated[CategoryRepositoryProtocol, Depends(get_categories_repository)],
) -> None:
    if not repository.delete(category_id):
        raise ApiError(404, "not_found", "Category not found", {"id": category_id})
    return None


@router.post(
    "/papers/{paper_id}/categories/{category_id}",
    status_code=204,
    summary="Add a paper to a category",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
def add_paper_category(
    paper_id: str,
    category_id: str,
    repository: Annotated[CategoryRepositoryProtocol, Depends(get_categories_repository)],
) -> None:
    repository.add_membership("paper", paper_id, category_id)
    return None


@router.delete(
    "/papers/{paper_id}/categories/{category_id}",
    status_code=204,
    summary="Remove a paper from a category",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
def remove_paper_category(
    paper_id: str,
    category_id: str,
    repository: Annotated[CategoryRepositoryProtocol, Depends(get_categories_repository)],
) -> None:
    repository.remove_membership("paper", paper_id, category_id)
    return None


@router.post(
    "/notes/{note_id}/categories/{category_id}",
    status_code=204,
    summary="Add a note to a category",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
def add_note_category(
    note_id: str,
    category_id: str,
    repository: Annotated[CategoryRepositoryProtocol, Depends(get_categories_repository)],
) -> None:
    repository.add_membership("note", note_id, category_id)
    return None


@router.delete(
    "/notes/{note_id}/categories/{category_id}",
    status_code=204,
    summary="Remove a note from a category",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
def remove_note_category(
    note_id: str,
    category_id: str,
    repository: Annotated[CategoryRepositoryProtocol, Depends(get_categories_repository)],
) -> None:
    repository.remove_membership("note", note_id, category_id)
    return None
