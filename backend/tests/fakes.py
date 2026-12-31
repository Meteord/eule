"""Test doubles for graph access."""

from collections.abc import Mapping
from typing import Any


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

    def close(self) -> None:
        self.closed = True
