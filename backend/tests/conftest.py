"""Shared pytest fixtures, including a disposable Neo4j test container."""

import os
import secrets
import shutil
import socket
import subprocess
import time
import uuid
from collections.abc import Iterator

# Keep PydanticAI offline and quiet in tests: no banner or version-check network calls.
os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")

import pytest
from neo4j import GraphDatabase

from app.core.config import Settings
from app.graph.driver import Neo4jClient
from app.graph.schema import (
    SCHEMA_CONSTRAINTS,
    SCHEMA_FULLTEXT_INDEXES,
    SHOW_INDEXES_QUERY,
)

NEO4J_IMAGE = "docker.io/library/neo4j:5-community"
READY_TIMEOUT_SECONDS = 120.0


def _free_localhost_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _podman(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["podman", *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _wait_until_ready(uri: str, user: str, password: str, container_name: str) -> None:
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        state = _podman("inspect", "--format", "{{.State.Running}}", container_name)
        if state.returncode != 0 or state.stdout.strip() != "true":
            logs = _podman("logs", container_name)
            pytest.fail(
                f"Disposable Neo4j container stopped unexpectedly:\n{logs.stdout}\n{logs.stderr}"
            )

        driver = GraphDatabase.driver(
            uri,
            auth=(user, password),
            connection_timeout=2.0,
            connection_acquisition_timeout=2.0,
        )
        try:
            driver.verify_connectivity()
            with driver.session() as session:
                session.run("RETURN 1").consume()
            return
        except Exception as exc:  # noqa: BLE001 - Neo4j raises several driver errors while starting
            last_error = exc
        finally:
            driver.close()
        time.sleep(1.0)

    logs = _podman("logs", container_name)
    pytest.fail(
        f"Disposable Neo4j did not become ready within {READY_TIMEOUT_SECONDS:.0f}s: "
        f"{last_error}\n{logs.stdout}\n{logs.stderr}"
    )


@pytest.fixture(scope="session")
def neo4j_settings() -> Iterator[Settings]:
    """Start a disposable Neo4j 5 container and yield settings pointing at it."""

    if shutil.which("podman") is None:
        pytest.skip("Podman is not available; skipping Neo4j integration test")

    image_check = _podman("image", "exists", NEO4J_IMAGE)
    if image_check.returncode != 0:
        pytest.skip(
            f"Neo4j image {NEO4J_IMAGE} is not available locally; "
            "pull it with podman before running integration tests"
        )

    password = secrets.token_urlsafe(24)
    port = _free_localhost_port()
    container_name = f"eule-test-neo4j-{uuid.uuid4().hex[:12]}"
    result = _podman(
        "run",
        "--rm",
        "-d",
        "--name",
        container_name,
        "--publish",
        f"127.0.0.1:{port}:7687",
        "--tmpfs",
        "/data:rw,mode=1777",
        "--env",
        f"NEO4J_AUTH=neo4j/{password}",
        "--env",
        "NEO4J_server_memory_pagecache_size=128m",
        "--env",
        "NEO4J_server_memory_heap_initial__size=256m",
        "--env",
        "NEO4J_server_memory_heap_max__size=512m",
        NEO4J_IMAGE,
    )
    if result.returncode != 0:
        pytest.skip(f"Could not start disposable Neo4j container: {result.stderr.strip()}")

    uri = f"bolt://127.0.0.1:{port}"
    try:
        _wait_until_ready(uri, "neo4j", password, container_name)
        yield Settings(
            _env_file=None,
            neo4j_uri=uri,
            neo4j_user="neo4j",
            neo4j_password=password,
        )
    finally:
        _podman("rm", "-f", container_name)


@pytest.fixture
def neo4j_client(neo4j_settings: Settings) -> Iterator[Neo4jClient]:
    """Yield a connected client with Eule schema and data removed first."""

    client = Neo4jClient.from_settings(neo4j_settings)
    try:
        for constraint in SCHEMA_CONSTRAINTS:
            client.execute_schema(constraint.drop_ddl)
        for index in SCHEMA_FULLTEXT_INDEXES:
            client.execute_schema(index.drop_ddl)
        for row in client.query(SHOW_INDEXES_QUERY):
            if row["type"] == "VECTOR":
                client.execute_schema(f"DROP INDEX {row['name']} IF EXISTS")
        client.execute_write("MATCH (n) DETACH DELETE n")
        yield client
    finally:
        client.close()
