"""FastAPI application entry point."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.errors import register_error_handlers
from app.api.health import router as health_router
from app.core.config import Settings, get_settings
from app.graph.driver import Neo4jClient

API_V1_PREFIX = "/api/v1"


def _startup_error_message(uri: str | None, exc: Exception) -> str:
    target = f" at {uri}" if uri else ""
    return (
        f"Could not connect to Neo4j{target}: {type(exc).__name__}: {exc}. "
        "Check that Neo4j is running and that EULE_NEO4J_URI, EULE_NEO4J_USER and "
        "EULE_NEO4J_PASSWORD are correct."
    )


def create_app(
    settings: Settings | None = None,
    neo4j_client: Neo4jClient | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        resolved_settings = settings
        if neo4j_client is not None:
            client = neo4j_client
            uri = resolved_settings.neo4j_uri if resolved_settings is not None else None
        else:
            resolved_settings = resolved_settings or get_settings()
            client = Neo4jClient.from_settings(resolved_settings)
            uri = resolved_settings.neo4j_uri

        try:
            client.verify_connectivity()
        except Exception as exc:
            client.close()
            raise RuntimeError(_startup_error_message(uri, exc)) from exc

        app.state.neo4j = client
        try:
            yield
        finally:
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
    return app


app = create_app()
