"""Neo4j driver lifecycle and small query helpers."""

from collections.abc import Callable, Mapping, Sequence
from typing import Any, LiteralString, Protocol, TypeVar, cast

from neo4j import Driver, GraphDatabase, ManagedTransaction, Record, Transaction

from app.core.config import Settings

CONNECTION_TIMEOUT_SECONDS = 5.0
CONNECTION_ACQUISITION_TIMEOUT_SECONDS = 10.0
HEALTH_CHECK_ACQUISITION_TIMEOUT_SECONDS = 2.0

T = TypeVar("T")


class GraphTransaction(Protocol):
    """Statement runner bound to one Neo4j read or write transaction."""

    def run(self, statement: str, parameters: Mapping[str, Any] | None = None) -> list[Any]: ...


class GraphClient(Protocol):
    """Client interface used by the API, schema and repository code.

    Implemented by Neo4jClient and by the in-memory test fakes.
    """

    def verify_connectivity(self) -> None: ...

    def ping(self) -> None: ...

    def query(
        self, statement: str, parameters: Mapping[str, Any] | None = None
    ) -> Sequence[Any]: ...

    def execute_write(
        self, statement: str, parameters: Mapping[str, Any] | None = None
    ) -> None: ...

    def run_read(self, work: Callable[[GraphTransaction], T]) -> T: ...

    def run_write(self, work: Callable[[GraphTransaction], T]) -> T: ...

    def execute_schema(self, statement: str) -> None: ...

    def close(self) -> None: ...


def _cypher(statement: str) -> LiteralString:
    """Mark an internal Cypher statement as a trusted literal for the driver stubs.

    All Cypher lives in app/graph or app/search and never contains user input
    (AGENTS.md), so statements are passed as plain strings.
    """

    return cast(LiteralString, statement)


class _Neo4jTransaction:
    def __init__(self, transaction: Transaction | ManagedTransaction) -> None:
        self._transaction = transaction

    def run(self, statement: str, parameters: Mapping[str, Any] | None = None) -> list[Any]:
        result = self._transaction.run(_cypher(statement), dict(parameters or {}))
        return list(result)


class Neo4jClient:
    """Thin wrapper around the synchronous Neo4j driver."""

    def __init__(self, driver: Driver) -> None:
        self._driver = driver

    @classmethod
    def from_settings(cls, settings: Settings) -> "Neo4jClient":
        driver = GraphDatabase.driver(
            settings.neo4j_uri,
            auth=(settings.neo4j_user, settings.neo4j_password.get_secret_value()),
            connection_timeout=CONNECTION_TIMEOUT_SECONDS,
            connection_acquisition_timeout=CONNECTION_ACQUISITION_TIMEOUT_SECONDS,
        )
        return cls(driver)

    def verify_connectivity(self) -> None:
        self._driver.verify_connectivity()

    def ping(self) -> None:
        with self._driver.session(
            connection_acquisition_timeout=HEALTH_CHECK_ACQUISITION_TIMEOUT_SECONDS
        ) as session:
            session.run("RETURN 1").consume()

    def query(self, statement: str, parameters: Mapping[str, Any] | None = None) -> list[Record]:
        with self._driver.session() as session:
            result = session.run(_cypher(statement), dict(parameters or {}))
            return list(result)

    def execute_write(self, statement: str, parameters: Mapping[str, Any] | None = None) -> None:
        with self._driver.session() as session:
            session.execute_write(
                lambda tx: tx.run(_cypher(statement), dict(parameters or {})).consume()
            )

    def run_read(self, work: Callable[[GraphTransaction], T]) -> T:
        with self._driver.session() as session:
            return session.execute_read(lambda tx: work(_Neo4jTransaction(tx)))

    def run_write(self, work: Callable[[GraphTransaction], T]) -> T:
        with self._driver.session() as session:
            return session.execute_write(lambda tx: work(_Neo4jTransaction(tx)))

    def execute_schema(self, statement: str) -> None:
        with self._driver.session() as session:
            session.run(_cypher(statement)).consume()

    def close(self) -> None:
        self._driver.close()
