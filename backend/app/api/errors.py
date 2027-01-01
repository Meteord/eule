"""Uniform API error envelope handling (ADR 0015)."""

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.graph.categories import (
    CategoryHasChildrenError,
    CategoryHierarchyCycleError,
    CategoryTargetNotFoundError,
    CategoryValidationError,
)
from app.graph.notes import (
    NoteHasChildrenError,
    NoteHierarchyCycleError,
    NoteTargetNotFoundError,
    NoteValidationError,
)
from app.graph.papers import PaperConflictError
from app.graph.ratings import RatingTargetNotFoundError, RatingValidationError
from app.llm.errors import (
    LLMCapabilityError,
    LLMConfigurationError,
    LLMError,
    LLMResponseError,
    LLMTimeoutError,
    LLMUpstreamError,
    LLMUsageLimitError,
)
from app.search.retrieval import QueryEmbeddingError

logger = logging.getLogger(__name__)


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    error: ErrorDetail


_STATUS_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    422: "validation_error",
    502: "upstream_error",
    503: "service_unavailable",
}


class ApiError(Exception):
    """Application error returned through the standard error envelope."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}
        self.headers = headers


def error_payload(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details or {}}}


def error_response(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=error_payload(code, message, details),
        headers=headers,
    )


def _http_error_code(status_code: int) -> str:
    return _STATUS_CODES.get(status_code, f"http_{status_code}")


def sanitized_validation_errors(
    errors: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Return safe validation error entries without echoing request input.

    Pydantic includes the rejected ``input`` and exception ``ctx`` by default.
    Public API errors must not echo submitted values (which may contain internal
    blob keys or other sensitive data), so only the error type, location and
    message are exposed. Extra-field errors also omit the rejected field name.
    """
    sanitized: list[dict[str, Any]] = []
    for error in errors:
        loc = list(error.get("loc", ()))
        if error.get("type") == "extra_forbidden" and loc:
            loc = loc[:-1]
        sanitized.append(
            {
                "type": error.get("type", "value_error"),
                "loc": loc,
                "msg": error.get("msg", "Invalid value"),
            }
        )
    return sanitized


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(LLMConfigurationError)
    async def _handle_llm_configuration(_: Request, exc: LLMConfigurationError) -> JSONResponse:
        return error_response(503, "llm_not_configured", str(exc))

    @app.exception_handler(LLMCapabilityError)
    async def _handle_llm_capability(_: Request, exc: LLMCapabilityError) -> JSONResponse:
        return error_response(503, "llm_capability_unsupported", str(exc))

    @app.exception_handler(LLMTimeoutError)
    async def _handle_llm_timeout(_: Request, exc: LLMTimeoutError) -> JSONResponse:
        return error_response(502, "upstream_error", "LLM request timed out.")

    @app.exception_handler(LLMUsageLimitError)
    async def _handle_llm_usage_limit(_: Request, exc: LLMUsageLimitError) -> JSONResponse:
        return error_response(502, "upstream_error", "LLM usage limit exceeded.")

    @app.exception_handler(LLMResponseError)
    async def _handle_llm_response(_: Request, exc: LLMResponseError) -> JSONResponse:
        return error_response(502, "upstream_error", "LLM provider returned an invalid response.")

    @app.exception_handler(LLMUpstreamError)
    async def _handle_llm_upstream(_: Request, exc: LLMUpstreamError) -> JSONResponse:
        return error_response(502, "upstream_error", "LLM request failed.")

    @app.exception_handler(LLMError)
    async def _handle_llm_error(_: Request, exc: LLMError) -> JSONResponse:
        return error_response(502, "upstream_error", "LLM request failed.")

    @app.exception_handler(ApiError)
    async def _handle_api_error(_: Request, exc: ApiError) -> JSONResponse:
        return error_response(exc.status_code, exc.code, exc.message, exc.details, exc.headers)

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_exception(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        message = exc.detail if isinstance(exc.detail, str) else "HTTP error"
        details = exc.detail if isinstance(exc.detail, dict) else {}
        return error_response(
            exc.status_code,
            _http_error_code(exc.status_code),
            message,
            details,
            exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return error_response(
            422,
            "validation_error",
            "Request validation failed",
            {"errors": jsonable_encoder(sanitized_validation_errors(exc.errors()))},
        )

    @app.exception_handler(PaperConflictError)
    async def _handle_paper_conflict(_: Request, exc: PaperConflictError) -> JSONResponse:
        return error_response(409, "paper_conflict", str(exc), exc.details)

    @app.exception_handler(NoteValidationError)
    async def _handle_note_validation(_: Request, exc: NoteValidationError) -> JSONResponse:
        return error_response(422, "validation_error", str(exc), exc.details)

    @app.exception_handler(NoteTargetNotFoundError)
    async def _handle_note_target_missing(_: Request, exc: NoteTargetNotFoundError) -> JSONResponse:
        return error_response(404, "not_found", str(exc), exc.details)

    @app.exception_handler(NoteHierarchyCycleError)
    async def _handle_note_cycle(_: Request, exc: NoteHierarchyCycleError) -> JSONResponse:
        return error_response(409, "note_hierarchy_cycle", str(exc), exc.details)

    @app.exception_handler(NoteHasChildrenError)
    async def _handle_note_children(_: Request, exc: NoteHasChildrenError) -> JSONResponse:
        return error_response(409, "note_has_children", str(exc), exc.details)

    @app.exception_handler(CategoryValidationError)
    async def _handle_category_validation(_: Request, exc: CategoryValidationError) -> JSONResponse:
        return error_response(422, "validation_error", str(exc), exc.details)

    @app.exception_handler(CategoryTargetNotFoundError)
    async def _handle_category_target_missing(
        _: Request, exc: CategoryTargetNotFoundError
    ) -> JSONResponse:
        return error_response(404, "not_found", str(exc), exc.details)

    @app.exception_handler(CategoryHierarchyCycleError)
    async def _handle_category_cycle(_: Request, exc: CategoryHierarchyCycleError) -> JSONResponse:
        return error_response(409, "category_hierarchy_cycle", str(exc), exc.details)

    @app.exception_handler(CategoryHasChildrenError)
    async def _handle_category_children(_: Request, exc: CategoryHasChildrenError) -> JSONResponse:
        return error_response(409, "category_has_children", str(exc), exc.details)

    @app.exception_handler(RatingValidationError)
    async def _handle_rating_validation(_: Request, exc: RatingValidationError) -> JSONResponse:
        return error_response(422, "validation_error", str(exc), exc.details)

    @app.exception_handler(RatingTargetNotFoundError)
    async def _handle_rating_target_missing(
        _: Request, exc: RatingTargetNotFoundError
    ) -> JSONResponse:
        return error_response(404, "not_found", str(exc), exc.details)

    @app.exception_handler(QueryEmbeddingError)
    async def _handle_query_embedding_error(_: Request, exc: QueryEmbeddingError) -> JSONResponse:
        return error_response(502, "embedding_error", str(exc), exc.details)

    @app.exception_handler(Exception)
    async def _handle_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error while processing request", exc_info=exc)
        return error_response(500, "internal_error", "Internal server error")
