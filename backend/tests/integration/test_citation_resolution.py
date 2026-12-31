from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, cast

import pytest

from app.graph.driver import GraphClient, GraphTransaction, Neo4jClient
from app.graph.papers import (
    PaperConflictError,
    PaperRecord,
    PapersRepository,
    PaperUpsertInput,
)
from app.graph.schema import apply_schema
from app.graph.structure import PaperStructureRepository
from app.ingest.parsing.models import (
    ParsedDocument,
    ParsedReference,
    ParsedSection,
)
from app.ingest.structure import (
    ReferenceCitationResolver,
    write_parsed_document_structure,
)

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class Repos:
    papers: PapersRepository
    structure: PaperStructureRepository


@pytest.fixture
def repos(neo4j_client: Neo4jClient) -> Repos:
    apply_schema(neo4j_client)
    return Repos(
        papers=PapersRepository(neo4j_client),
        structure=PaperStructureRepository(neo4j_client),
    )


def _make_paper(papers: PapersRepository, title: str, **kwargs: Any) -> PaperRecord:
    return papers.upsert(PaperUpsertInput(title=title, **kwargs)).paper


def _document(references: tuple[ParsedReference, ...]) -> ParsedDocument:
    return ParsedDocument(
        sections=(
            ParsedSection(kind="introduction", title="Introduction", order=0, text="Body text."),
        ),
        references=references,
    )


def _citation_rows(client: Neo4jClient, paper_id: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in client.query(
            "MATCH (p:Paper {id: $paper_id})-[r:CITES]->(t:Paper) "
            "RETURN t.id AS target_id, r.source AS source, r.context AS context "
            "ORDER BY t.id",
            {"paper_id": paper_id},
        )
    ]


def _stub_rows(client: Neo4jClient) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in client.query(
            "MATCH (p:Paper {status: 'stub'}) RETURN p {.*} AS paper ORDER BY p.id"
        )
    ]


def _author_names(client: Neo4jClient, paper_id: str) -> list[str]:
    return [
        str(row["name"])
        for row in client.query(
            "MATCH (a:Author)-[r:AUTHORED]->(:Paper {id: $paper_id}) "
            "RETURN a.name AS name ORDER BY r.position",
            {"paper_id": paper_id},
        )
    ]


def _canonical(value: Any) -> Any:
    if isinstance(value, Mapping):
        return tuple(sorted((str(key), _canonical(item)) for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_canonical(item) for item in value)
    return value


def _graph_snapshot(client: Neo4jClient) -> tuple[Any, ...]:
    nodes = client.query("MATCH (n) RETURN labels(n) AS labels, properties(n) AS props")
    relationships = client.query(
        "MATCH (a)-[r]->(b) RETURN type(r) AS type, properties(r) AS props, "
        "labels(a) AS a_labels, a.id AS a_id, labels(b) AS b_labels, b.id AS b_id"
    )
    node_rows = sorted(
        (
            tuple(sorted(str(label) for label in row["labels"])),
            _canonical(row["props"].get("id")),
            _canonical(row["props"]),
        )
        for row in nodes
    )
    relation_rows = sorted(
        (
            str(row["type"]),
            tuple(sorted(str(label) for label in row["a_labels"])),
            str(row["a_id"]),
            tuple(sorted(str(label) for label in row["b_labels"])),
            str(row["b_id"]),
            _canonical(row["props"]),
        )
        for row in relationships
    )
    return (tuple(node_rows), tuple(relation_rows))


def test_resolver_links_existing_papers_and_creates_stub_with_metadata(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    existing = _make_paper(repos.papers, "Existing", doi="10.1000/existing")
    citing = _make_paper(repos.papers, "Citing", doi="10.1000/citing")
    document = _document(
        (
            ParsedReference(
                order=0,
                raw="Existing citation",
                doi="https://doi.org/10.1000/EXISTING",
            ),
            ParsedReference(order=1, raw="Self citation", doi="10.1000/CITING"),
            ParsedReference(
                order=2,
                raw="New stub citation",
                title="  New   Stub ",
                authors=(" Ada  Lovelace ", "Grace Hopper"),
                year=2022,
                venue=" Venue ",
                arxiv_id="arXiv:2201.00001v2",
            ),
            ParsedReference(order=3, raw="Duplicate stub", arxiv_id="2201.00001"),
        )
    )
    resolver = ReferenceCitationResolver(repos.papers)

    structure = write_parsed_document_structure(
        repos.structure,
        citing.id,
        document,
        citation_resolver=resolver,
    )

    assert len(structure.citations) == 2
    by_target = {citation.paper_id: citation for citation in structure.citations}
    assert by_target[existing.id].context == "Existing citation"
    stub_citation = next(
        citation for citation in structure.citations if citation.paper_id != existing.id
    )
    assert stub_citation.context == "New stub citation"
    assert stub_citation.stub is not None

    stub = repos.papers.get(stub_citation.paper_id)
    assert stub is not None
    assert stub.status == "stub"
    assert stub.title == "New Stub"
    assert stub.venue == "Venue"
    assert stub.year == 2022
    assert stub.arxiv_id == "2201.00001"
    assert stub.doi is None
    assert stub.source is None
    assert stub.manual_fields == ()
    assert stub.auto_title == "New Stub"
    assert stub.external_ids["reference_raw"] == "New stub citation"
    assert stub.external_ids["citation_reference_key"] == "arxiv:2201.00001"
    assert _author_names(neo4j_client, stub.id) == ["Ada Lovelace", "Grace Hopper"]
    assert len(_stub_rows(neo4j_client)) == 1
    assert _citation_rows(neo4j_client, citing.id) == sorted(
        [
            {
                "target_id": existing.id,
                "source": "parsed",
                "context": "Existing citation",
            },
            {
                "target_id": stub.id,
                "source": "parsed",
                "context": "New stub citation",
            },
        ],
        key=lambda row: row["target_id"],
    )


def test_reingest_with_resolver_preserves_manual_edges_and_is_idempotent(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    citing = _make_paper(repos.papers, "Citing")
    manual_target = _make_paper(repos.papers, "Manual target", doi="10.1000/manual")
    parsed_target = _make_paper(repos.papers, "Parsed target", doi="10.1000/parsed")
    assert repos.structure.add_manual_citation(
        citing.id, manual_target.id, context="manual context"
    )
    document = _document(
        (
            ParsedReference(
                order=0,
                raw="Parser mentions manual target",
                doi="10.1000/MANUAL",
            ),
            ParsedReference(
                order=1,
                raw="Parsed reference",
                doi="https://doi.org/10.1000/PARSED",
            ),
            ParsedReference(
                order=2,
                raw="Unresolved title-only reference",
                title="Unresolved work",
                authors=("Doe, J.",),
                year=2020,
            ),
        )
    )
    resolver = ReferenceCitationResolver(repos.papers)

    write_parsed_document_structure(
        repos.structure, citing.id, document, citation_resolver=resolver
    )
    first_edges = _citation_rows(neo4j_client, citing.id)
    first_stubs = _stub_rows(neo4j_client)
    assert len(first_stubs) == 1
    stub_id = str(first_stubs[0]["paper"]["id"])
    edges_by_target = {row["target_id"]: row for row in first_edges}
    assert edges_by_target[manual_target.id] == {
        "target_id": manual_target.id,
        "source": "manual",
        "context": "manual context",
    }
    assert edges_by_target[parsed_target.id] == {
        "target_id": parsed_target.id,
        "source": "parsed",
        "context": "Parsed reference",
    }
    assert edges_by_target[stub_id] == {
        "target_id": stub_id,
        "source": "parsed",
        "context": "Unresolved title-only reference",
    }
    paper_count = neo4j_client.query("MATCH (p:Paper) RETURN count(p) AS count")[0]["count"]

    write_parsed_document_structure(
        repos.structure, citing.id, document, citation_resolver=resolver
    )

    assert _citation_rows(neo4j_client, citing.id) == first_edges
    assert _stub_rows(neo4j_client) == first_stubs
    assert neo4j_client.query("MATCH (p:Paper) RETURN count(p) AS count")[0]["count"] == (
        paper_count
    )


def test_later_ingestion_upgrades_stub_keeping_identity_and_citation_edges(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    citing = _make_paper(repos.papers, "Citing")
    document = _document(
        (
            ParsedReference(
                order=0,
                raw="Stub reference",
                title="Stub title",
                authors=("Ada Lovelace",),
                year=2020,
                doi="10.1000/stub",
            ),
        )
    )
    resolver = ReferenceCitationResolver(repos.papers)
    write_parsed_document_structure(
        repos.structure, citing.id, document, citation_resolver=resolver
    )
    stub = repos.papers.get(_citation_rows(neo4j_client, citing.id)[0]["target_id"])
    assert stub is not None
    assert stub.status == "stub"

    upgraded = repos.papers.upsert(
        PaperUpsertInput(
            title="Real title",
            venue="Real venue",
            year=2023,
            doi="https://doi.org/10.1000/STUB",
            status="ready",
            source="identifier",
        )
    )

    assert upgraded.created is False
    assert upgraded.paper.id == stub.id
    assert upgraded.paper.status == "ready"
    assert upgraded.paper.title == "Real title"
    assert upgraded.paper.venue == "Real venue"
    assert upgraded.paper.year == 2023
    assert upgraded.paper.source == "identifier"
    assert _citation_rows(neo4j_client, citing.id) == [
        {"target_id": stub.id, "source": "parsed", "context": "Stub reference"}
    ]

    write_parsed_document_structure(
        repos.structure, citing.id, document, citation_resolver=resolver
    )
    assert _citation_rows(neo4j_client, citing.id) == [
        {"target_id": stub.id, "source": "parsed", "context": "Stub reference"}
    ]
    assert _stub_rows(neo4j_client) == []


def test_title_author_year_reference_never_auto_links_existing_paper(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    existing = _make_paper(repos.papers, "Same Title", year=2020, doi="10.1000/existing")
    citing = _make_paper(repos.papers, "Citing")
    document = _document(
        (
            ParsedReference(
                order=0,
                raw="Doe, J. (2020). Same Title.",
                title="Same Title",
                authors=("Doe, J.",),
                year=2020,
            ),
        )
    )

    structure = write_parsed_document_structure(
        repos.structure,
        citing.id,
        document,
        citation_resolver=ReferenceCitationResolver(repos.papers),
    )

    assert len(structure.citations) == 1
    citation = structure.citations[0]
    assert citation.paper_id != existing.id
    assert citation.stub is not None
    stubs = _stub_rows(neo4j_client)
    assert len(stubs) == 1
    assert stubs[0]["paper"]["id"] == citation.paper_id
    assert _citation_rows(neo4j_client, citing.id)[0]["target_id"] == citation.paper_id


def test_conflicting_reference_identifiers_abort_without_writing(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    first = _make_paper(repos.papers, "First", doi="10.1000/first")
    _make_paper(repos.papers, "Second", arxiv_id="2101.00001")
    citing = _make_paper(repos.papers, "Citing")
    before = _graph_snapshot(neo4j_client)

    with pytest.raises(PaperConflictError):
        write_parsed_document_structure(
            repos.structure,
            citing.id,
            _document(
                (
                    ParsedReference(
                        order=0,
                        raw="Conflicting identifiers",
                        doi=first.doi,
                        arxiv_id="2101.00001",
                    ),
                )
            ),
            citation_resolver=ReferenceCitationResolver(repos.papers),
        )

    assert _graph_snapshot(neo4j_client) == before


class _FailingTransaction:
    def __init__(
        self,
        inner: GraphTransaction,
        should_fail: Callable[[str], bool],
    ) -> None:
        self._inner = inner
        self._should_fail = should_fail
        self._failed = False

    def run(self, statement: str, parameters: Mapping[str, Any] | None = None) -> list[Any]:
        if not self._failed and self._should_fail(statement):
            self._failed = True
            raise RuntimeError("injected structure write failure")
        return self._inner.run(statement, parameters)


class _FailingClient:
    def __init__(self, client: Neo4jClient, should_fail: Callable[[str], bool]) -> None:
        self._client = client
        self._should_fail = should_fail

    def run_write(self, work: Callable[[GraphTransaction], Any]) -> Any:
        return self._client.run_write(lambda tx: work(_FailingTransaction(tx, self._should_fail)))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


@pytest.mark.parametrize(
    "should_fail",
    [
        lambda statement: "UNWIND $authors AS author" in statement,
        lambda statement: "CITES" in statement,
    ],
)
def test_failed_structure_write_rolls_back_resolved_stubs_and_citations(
    neo4j_client: Neo4jClient,
    repos: Repos,
    should_fail: Callable[[str], bool],
) -> None:
    citing = _make_paper(repos.papers, "Citing")
    document = _document(
        (
            ParsedReference(
                order=0,
                raw="Rolled back stub",
                title="Rolled back stub",
                authors=("Ada Lovelace",),
                doi="10.1000/rolled-back",
            ),
        )
    )
    before = _graph_snapshot(neo4j_client)
    failing_repository = PaperStructureRepository(
        cast(GraphClient, _FailingClient(neo4j_client, should_fail))
    )

    with pytest.raises(RuntimeError, match="injected structure write failure"):
        write_parsed_document_structure(
            failing_repository,
            citing.id,
            document,
            citation_resolver=ReferenceCitationResolver(repos.papers),
        )

    assert _graph_snapshot(neo4j_client) == before
    assert _citation_rows(neo4j_client, citing.id) == []
    assert _stub_rows(neo4j_client) == []
