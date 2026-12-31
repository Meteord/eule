"""Neo4j driver lifecycle and small query helpers."""

from collections.abc import Mapping
from typing import Any

from neo4j import Driver, GraphDatabase, Record

from app.core.config import Settings

CONNECTION_TIMEOUT_SECONDS = 5.0
CONNECTION_ACQUISITION_TIMEOUT_SECONDS = 10.0
HEALTH_CHECK_ACQUISITION_TIMEOUT_SECONDS = 2.0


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
            result = session.run(statement, dict(parameters or {}))
            return list(result)

    def execute_write(self, statement: str, parameters: Mapping[str, Any] | None = None) -> None:
        with self._driver.session() as session:
            session.execute_write(lambda tx: tx.run(statement, dict(parameters or {})).consume())

    def execute_schema(self, statement: str) -> None:
        with self._driver.session() as session:
            session.run(statement).consume()

    def close(self) -> None:
        self._driver.close()
