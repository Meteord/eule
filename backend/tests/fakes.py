"""Test doubles for graph access."""

from collections.abc import Callable, Mapping
from typing import Any

from app.graph.schema import SHOW_CONSTRAINTS_QUERY, SHOW_INDEXES_QUERY


def noop_schema_bootstrap(_client: object) -> None:
    pass


class FakeNeo4jClient:
    def __init__(
        self,
        *,
        verify_error: Exception | None = None,
        ping_error: Exception | None = None,
    ) -> None:
        self.verify_error = verify_error
        self.ping_error = ping_error
        self.verify_calls = 0
        self.ping_calls = 0
        self.closed = False
        self.queries: list[tuple[str, dict[str, Any]]] = []
        self.writes: list[tuple[str, dict[str, Any]]] = []
        self.schema_statements: list[str] = []

    def verify_connectivity(self) -> None:
        self.verify_calls += 1
        if self.verify_error is not None:
            raise self.verify_error

    def ping(self) -> None:
        self.ping_calls += 1
        if self.ping_error is not None:
            raise self.ping_error

    def query(self, statement: str, parameters: Mapping[str, Any] | None = None) -> list[Any]:
        self.queries.append((statement, dict(parameters or {})))
        return []

    def execute_write(self, statement: str, parameters: Mapping[str, Any] | None = None) -> None:
        self.writes.append((statement, dict(parameters or {})))

    def execute_schema(self, statement: str) -> None:
        self.schema_statements.append(statement)

    def close(self) -> None:
        self.closed = True


class FakeSchemaClient(FakeNeo4jClient):
    """Fake that answers schema introspection queries from in-memory rows."""

    def __init__(
        self,
        *,
        constraints: list[dict[str, Any]] | None = None,
        indexes: list[dict[str, Any]] | None = None,
        on_execute_schema: Callable[["FakeSchemaClient", str], None] | None = None,
    ) -> None:
        super().__init__()
        self.constraints = list(constraints or [])
        self.indexes = list(indexes or [])
        self.on_execute_schema = on_execute_schema

    def query(self, statement: str, parameters: Mapping[str, Any] | None = None) -> list[Any]:
        if statement == SHOW_CONSTRAINTS_QUERY:
            return list(self.constraints)
        if statement == SHOW_INDEXES_QUERY:
            return list(self.indexes)
        return super().query(statement, parameters)

    def execute_schema(self, statement: str) -> None:
        super().execute_schema(statement)
        if self.on_execute_schema is not None:
            self.on_execute_schema(self, statement)
