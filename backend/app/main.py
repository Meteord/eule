"""FastAPI application entry point."""

from fastapi import FastAPI

from app.api.errors import register_error_handlers
from app.api.health import router as health_router

API_V1_PREFIX = "/api/v1"


def create_app() -> FastAPI:
    app = FastAPI(
        title="Eule API",
        version="0.1.0",
        docs_url="/api/docs",
        openapi_url="/openapi.json",
        redoc_url=None,
    )
    register_error_handlers(app)
    app.include_router(health_router, prefix=API_V1_PREFIX)
    return app


app = create_app()
