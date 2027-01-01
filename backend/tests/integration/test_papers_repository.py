import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from neo4j.exceptions import ConstraintError

from app.graph.driver import Neo4jClient
from app.graph.papers import (
    AuthorRecord,
    InvalidManualFieldError,
    PaperConflictError,
    PaperIdentityConflictError,
    PapersRepository,
    PaperUpsertInput,
    PendingMetadata,
    PendingSource,
)
from app.graph.schema import apply_schema

pytestmark = pytest.mark.integration


@pytest.fixture
def repository(neo4j_client: Neo4jClient) -> PapersRepository:
    apply_schema(neo4j_client)
    return PapersRepository(neo4j_client)


def test_upsert_creates_paper_with_uuid_and_automatic_metadata(
    repository: PapersRepository,
) -> None:
    result = repository.upsert(
        PaperUpsertInput(
            title="A Paper",
            venue="A Venue",
            year=2024,
            abstract="An abstract",
            doi="10.1000/Example",
            status="queued",
            source="identifier",
        )
    )

    assert result.created is True
    paper = result.paper
    assert str(uuid.UUID(paper.id)) == paper.id
    assert paper.title == "A Paper"
    assert paper.venue == "A Venue"
    assert paper.year == 2024
    assert paper.abstract == "An abstract"
    assert paper.auto_title == "A Paper"
    assert paper.auto_venue == "A Venue"
    assert paper.auto_year == 2024
    assert paper.auto_abstract == "An abstract"
    assert paper.manual_fields == ()
    assert paper.doi == "10.1000/example"
    assert paper.status == "queued"
    assert paper.source == "identifier"
    assert paper.created_at == paper.updated_at
    assert repository.get(paper.id) == paper


def test_get_and_list_return_authors_ordered_by_position_without_fan_out(
    repository: PapersRepository, neo4j_client: Neo4jClient
) -> None:
    authored = repository.upsert(PaperUpsertInput(title="Authored", status="ready")).paper
    empty = repository.upsert(PaperUpsertInput(title="Empty", status="ready")).paper
    first_id = str(uuid.uuid4())
    second_id = str(uuid.uuid4())
    neo4j_client.execute_write(
        "MATCH (p:Paper {id: $paper_id}) "
        "CREATE (second:Author {id: $second_id, name: 'Grace Hopper'}) "
        "CREATE (first:Author {id: $first_id, name: 'Ada Lovelace', "
        "orcid: '0000-0002-1825-0097'}) "
        "CREATE (second)-[:AUTHORED {position: 1}]->(p) "
        "CREATE (first)-[:AUTHORED {position: 0}]->(p)",
        {
            "paper_id": authored.id,
            "first_id": first_id,
            "second_id": second_id,
        },
    )

    expected = (
        AuthorRecord(id=first_id, name="Ada Lovelace", orcid="0000-0002-1825-0097"),
        AuthorRecord(id=second_id, name="Grace Hopper"),
    )
    fetched = repository.get(authored.id)
    assert fetched is not None
    assert fetched.authors == expected

    listed = {item.id: item for item in repository.list(limit=100).items}
    assert listed[authored.id].authors == expected
    assert listed[empty.id].authors == ()

    patched = repository.update_manual_metadata(authored.id, {"title": "Renamed"})
    assert patched is not None
    assert patched.title == "Renamed"
    assert patched.authors == expected
    assert repository.get("missing-id") is None


@pytest.mark.parametrize(
    "variant",
    [
        "10.1000/abc",
        "  10.1000/ABC  ",
        "https://doi.org/10.1000/abc",
        "http://doi.org/10.1000/ABC",
        "https://dx.doi.org/10.1000/abc",
        "http://dx.doi.org/10.1000/abc",
        "doi:10.1000/abc",
        "DOI: 10.1000/AbC",
    ],
)
def test_upsert_matches_normalized_doi_variants(repository: PapersRepository, variant: str) -> None:
    created = repository.upsert(
        PaperUpsertInput(title="DOI paper", doi="10.1000/ABC", status="queued")
    )

    matched = repository.upsert(PaperUpsertInput(title="DOI paper", doi=variant))

    assert matched.created is False
    assert matched.paper.id == created.paper.id
    assert repository.list(limit=100).total == 1


def test_upsert_matches_arxiv_openalex_and_zotero_identifiers(
    repository: PapersRepository,
) -> None:
    arxiv = repository.upsert(PaperUpsertInput(title="arXiv paper", arxiv_id="arXiv:2101.00001v2"))
    arxiv_match = repository.upsert(PaperUpsertInput(arxiv_id="https://arxiv.org/abs/2101.00001"))
    assert arxiv_match.created is False
    assert arxiv_match.paper.id == arxiv.paper.id
    assert arxiv_match.paper.arxiv_id == "2101.00001"

    openalex = repository.upsert(
        PaperUpsertInput(title="OpenAlex paper", openalex_id="https://openalex.org/W2741809807")
    )
    openalex_match = repository.upsert(PaperUpsertInput(openalex_id="openalex:w2741809807"))
    assert openalex_match.created is False
    assert openalex_match.paper.id == openalex.paper.id
    assert openalex_match.paper.openalex_id == "W2741809807"

    zotero = repository.upsert(PaperUpsertInput(title="Zotero paper", zotero_key="ABC12345"))
    zotero_match = repository.upsert(PaperUpsertInput(zotero_key="  ABC12345 "))
    assert zotero_match.created is False
    assert zotero_match.paper.id == zotero.paper.id

    assert repository.list(limit=100).total == 3


def test_upsert_conflicting_identifiers_raises_without_modifying_nodes(
    repository: PapersRepository,
) -> None:
    first = repository.upsert(
        PaperUpsertInput(title="First", doi="10.1000/first", status="queued")
    ).paper
    second = repository.upsert(
        PaperUpsertInput(title="Second", arxiv_id="2101.00002", status="queued")
    ).paper

    with pytest.raises(PaperConflictError) as exc_info:
        repository.upsert(
            PaperUpsertInput(
                title="Should not merge",
                doi="https://doi.org/10.1000/FIRST",
                arxiv_id="arXiv:2101.00002v1",
            )
        )

    assert set(exc_info.value.paper_ids) == {first.id, second.id}
    assert repository.list(limit=100).total == 2
    assert repository.get(first.id) == first
    assert repository.get(second.id) == second


def test_upsert_never_overwrites_non_empty_fields_with_empty_values(
    repository: PapersRepository,
) -> None:
    created = repository.upsert(
        PaperUpsertInput(
            title="Original title",
            venue="Original venue",
            year=2024,
            abstract="Original abstract",
            doi="10.1000/empty-protection",
        )
    ).paper

    emptied = repository.upsert(
        PaperUpsertInput(
            title="   ",
            venue="",
            year=None,
            abstract="",
            doi="10.1000/empty-protection",
        )
    )

    assert emptied.created is False
    assert emptied.paper.id == created.id
    assert emptied.paper.title == "Original title"
    assert emptied.paper.venue == "Original venue"
    assert emptied.paper.year == 2024
    assert emptied.paper.abstract == "Original abstract"
    assert emptied.paper.auto_title == "Original title"
    assert emptied.paper.auto_venue == "Original venue"
    assert emptied.paper.auto_year == 2024
    assert emptied.paper.auto_abstract == "Original abstract"

    refreshed = repository.upsert(
        PaperUpsertInput(
            title="New title",
            year=0,
            abstract="   ",
            doi="10.1000/empty-protection",
        )
    ).paper
    assert refreshed.title == "New title"
    assert refreshed.auto_title == "New title"
    assert refreshed.venue == "Original venue"
    assert refreshed.year == 2024
    assert refreshed.abstract == "Original abstract"


def test_upsert_upgrades_stub_in_place_and_keeps_non_empty_metadata(
    repository: PapersRepository,
) -> None:
    stub = repository.upsert(
        PaperUpsertInput(
            title="Stub title",
            venue="Stub venue",
            year=2020,
            doi="10.1000/stub",
            status="stub",
        )
    ).paper
    assert stub.status == "stub"

    upgraded = repository.upsert(
        PaperUpsertInput(
            title="",
            venue="",
            year=None,
            abstract="Added abstract",
            doi="10.1000/stub",
            status="ready",
            source="identifier",
        )
    )

    assert upgraded.created is False
    assert upgraded.paper.id == stub.id
    assert upgraded.paper.status == "ready"
    assert upgraded.paper.source == "identifier"
    assert upgraded.paper.title == "Stub title"
    assert upgraded.paper.venue == "Stub venue"
    assert upgraded.paper.year == 2020
    assert upgraded.paper.abstract == "Added abstract"
    assert upgraded.paper.auto_abstract == "Added abstract"
    assert repository.list(limit=100).total == 1

    no_downgrade = repository.upsert(PaperUpsertInput(doi="10.1000/stub", status="stub")).paper
    assert no_downgrade.status == "ready"


def test_update_status_tracks_stage_failure_and_retry_clear(
    repository: PapersRepository, neo4j_client: Neo4jClient
) -> None:
    paper = repository.upsert(PaperUpsertInput(title="Pipeline", status="queued")).paper

    fetching = repository.update_status(paper.id, "fetching")
    assert fetching is not None
    assert fetching.status == "fetching"
    assert fetching.ingest_error is None

    failed = repository.update_status(paper.id, "failed", ingest_error="GROBID unavailable")
    assert failed is not None
    assert failed.status == "failed"
    assert failed.ingest_error == "GROBID unavailable"

    retried = repository.update_status(paper.id, "queued")
    assert retried is not None
    assert retried.status == "queued"
    assert retried.ingest_error is None
    keys = neo4j_client.query("MATCH (p:Paper {id: $id}) RETURN keys(p) AS keys", {"id": paper.id})[
        0
    ]["keys"]
    assert "ingest_error" not in keys

    assert repository.update_status("missing-id", "ready") is None
    with pytest.raises(ValueError):
        repository.update_status(" ", "ready")


def test_patch_sets_replaces_and_clears_manual_fields(
    repository: PapersRepository,
) -> None:
    created = repository.upsert(
        PaperUpsertInput(
            title="Auto title",
            venue="Auto venue",
            year=2024,
            abstract="Auto abstract",
        )
    ).paper

    manual = repository.update_manual_metadata(created.id, {"title": "Manual title"})
    assert manual is not None
    assert manual.title == "Manual title"
    assert manual.auto_title == "Auto title"
    assert manual.manual_fields == ("title",)

    replaced = repository.update_manual_metadata(created.id, {"title": "Manual title 2"})
    assert replaced is not None
    assert replaced.title == "Manual title 2"
    assert replaced.auto_title == "Auto title"
    assert replaced.manual_fields == ("title",)

    cleared = repository.update_manual_metadata(created.id, {"title": None})
    assert cleared is not None
    assert cleared.title == "Auto title"
    assert cleared.auto_title == "Auto title"
    assert cleared.manual_fields == ()

    several = repository.update_manual_metadata(
        created.id,
        {"abstract": "Manual abstract", "venue": "Manual venue", "year": 2030},
    )
    assert several is not None
    assert several.manual_fields == ("venue", "year", "abstract")
    assert several.venue == "Manual venue"
    assert several.year == 2030
    assert several.abstract == "Manual abstract"
    assert several.auto_venue == "Auto venue"
    assert several.auto_year == 2024
    assert several.auto_abstract == "Auto abstract"

    reverted = repository.update_manual_metadata(created.id, {"venue": None})
    assert reverted is not None
    assert reverted.venue == "Auto venue"
    assert reverted.manual_fields == ("year", "abstract")


def test_clear_removes_field_when_no_automatic_value_exists(
    repository: PapersRepository, neo4j_client: Neo4jClient
) -> None:
    created = repository.upsert(PaperUpsertInput(title="Only title")).paper
    assert created.venue is None

    manual = repository.update_manual_metadata(created.id, {"venue": "Manual venue"})
    assert manual is not None
    assert manual.venue == "Manual venue"

    cleared = repository.update_manual_metadata(created.id, {"venue": None})
    assert cleared is not None
    assert cleared.venue is None
    assert cleared.manual_fields == ()
    keys = neo4j_client.query(
        "MATCH (p:Paper {id: $id}) RETURN keys(p) AS keys", {"id": created.id}
    )[0]["keys"]
    assert "venue" not in keys
    assert "auto_venue" not in keys


def test_upsert_respects_manual_fields_and_updates_auto_shadow(
    repository: PapersRepository,
) -> None:
    created = repository.upsert(
        PaperUpsertInput(
            title="Auto title",
            venue="Auto venue",
            abstract="Auto abstract",
            doi="10.1000/manual-protection",
        )
    ).paper
    repository.update_manual_metadata(
        created.id, {"title": "Manual title", "venue": "Manual venue"}
    )

    updated = repository.upsert(
        PaperUpsertInput(
            title="Auto title 2",
            venue="Auto venue 2",
            abstract="Auto abstract 2",
            doi="10.1000/manual-protection",
        )
    ).paper
    assert updated.title == "Manual title"
    assert updated.venue == "Manual venue"
    assert updated.abstract == "Auto abstract 2"
    assert updated.auto_title == "Auto title 2"
    assert updated.auto_venue == "Auto venue 2"
    assert updated.auto_abstract == "Auto abstract 2"
    assert updated.manual_fields == ("title", "venue")

    emptied = repository.upsert(
        PaperUpsertInput(title="", venue="", abstract="", doi="10.1000/manual-protection")
    ).paper
    assert emptied.auto_title == "Auto title 2"
    assert emptied.auto_venue == "Auto venue 2"
    assert emptied.auto_abstract == "Auto abstract 2"
    assert emptied.title == "Manual title"
    assert emptied.venue == "Manual venue"

    reverted = repository.update_manual_metadata(created.id, {"title": None})
    assert reverted is not None
    assert reverted.title == "Auto title 2"
    assert reverted.manual_fields == ("venue",)


def test_patch_rejects_unknown_fields_and_missing_papers(
    repository: PapersRepository,
) -> None:
    created = repository.upsert(PaperUpsertInput(title="Paper", doi="10.1000/patch")).paper

    with pytest.raises(InvalidManualFieldError):
        repository.update_manual_metadata(created.id, {"doi": "10.1000/other"})
    with pytest.raises(InvalidManualFieldError):
        repository.update_manual_metadata(created.id, {"manual_fields": ["title"]})

    assert repository.get(created.id) == created
    assert repository.update_manual_metadata("missing-id", {"title": "New"}) is None
    assert repository.update_manual_metadata("missing-id", {}) is None


def test_patch_with_no_changes_returns_existing_paper(
    repository: PapersRepository,
) -> None:
    created = repository.upsert(PaperUpsertInput(title="Paper")).paper

    unchanged = repository.update_manual_metadata(created.id, {})

    assert unchanged == created


def test_list_pagination_and_filters(repository: PapersRepository) -> None:
    ready_2024 = [
        repository.upsert(PaperUpsertInput(title=f"Ready {index}", year=2024, status="ready")).paper
        for index in range(3)
    ]
    stub = repository.upsert(PaperUpsertInput(title="Stub", year=2024, status="stub")).paper
    ready_2023 = repository.upsert(
        PaperUpsertInput(title="Old ready", year=2023, status="ready")
    ).paper

    default_page = repository.list()
    assert default_page.limit == 20
    assert default_page.offset == 0
    assert default_page.total == 5
    assert len(default_page.items) == 5

    first_page = repository.list(limit=2, offset=0)
    second_page = repository.list(limit=2, offset=2)
    last_page = repository.list(limit=2, offset=4)
    beyond = repository.list(limit=2, offset=10)
    assert first_page.total == second_page.total == last_page.total == 5
    assert len(first_page.items) == len(second_page.items) == 2
    assert len(last_page.items) == 1
    assert beyond.items == ()
    first_ids = {item.id for item in first_page.items}
    second_ids = {item.id for item in second_page.items}
    assert first_ids.isdisjoint(second_ids)

    by_status = repository.list(status="ready")
    assert {item.id for item in by_status.items} == {
        *[item.id for item in ready_2024],
        ready_2023.id,
    }
    assert by_status.total == 4

    by_year = repository.list(year=2024)
    assert by_year.total == 4
    assert stub.id in {item.id for item in by_year.items}

    combined = repository.list(status="ready", year=2024, limit=2, offset=1)
    assert combined.total == 3
    assert len(combined.items) == 2
    assert all(item.status == "ready" and item.year == 2024 for item in combined.items)

    with pytest.raises(ValueError):
        repository.list(limit=0)
    with pytest.raises(ValueError):
        repository.list(limit=101)
    with pytest.raises(ValueError):
        repository.list(offset=-1)


def test_fuzzy_title_match_only_suggests_and_never_merges(
    repository: PapersRepository,
) -> None:
    first = repository.upsert(
        PaperUpsertInput(title="Attention Is All You Need", year=2017, status="queued")
    )
    second = repository.upsert(
        PaperUpsertInput(title="Attention Is All You Need", year=2017, status="queued")
    )
    repository.upsert(PaperUpsertInput(title="Unrelated work", year=2024, status="queued"))

    assert first.created is True
    assert second.created is True
    assert first.paper.id != second.paper.id
    assert repository.list(limit=100).total == 3

    candidates = repository.suggest_candidates(title="attention is all you need", year=2017)
    assert {candidate.id for candidate in candidates} == {
        first.paper.id,
        second.paper.id,
    }
    assert repository.list(limit=100).total == 3


def test_uniqueness_constraint_rejects_duplicate_doi_directly(
    repository: PapersRepository, neo4j_client: Neo4jClient
) -> None:
    paper = repository.upsert(PaperUpsertInput(title="Paper", doi="10.1000/unique")).paper

    with pytest.raises(ConstraintError):
        neo4j_client.execute_write(
            "CREATE (:Paper {id: $id, doi: $doi})",
            {"id": str(uuid.uuid4()), "doi": paper.doi},
        )


def test_concurrent_upserts_do_not_create_duplicate_papers(
    repository: PapersRepository,
) -> None:
    workers = 4
    barrier = threading.Barrier(workers)

    def worker() -> tuple[str, bool]:
        barrier.wait(timeout=10)
        result = repository.upsert(
            PaperUpsertInput(title="Concurrent paper", doi="10.1000/race", status="queued")
        )
        return result.paper.id, result.created

    with ThreadPoolExecutor(max_workers=workers) as executor:
        results = list(executor.map(lambda _: worker(), range(workers)))

    ids = {paper_id for paper_id, _ in results}
    assert len(ids) == 1
    assert sum(created for _, created in results) == 1
    assert repository.list(limit=100).total == 1


def test_apply_automatic_metadata_updates_by_id_without_duplicating_or_overwriting_manual(
    repository: PapersRepository,
) -> None:
    paper = repository.upsert(
        PaperUpsertInput(title="Initial", source="upload", status="queued")
    ).paper
    manual = repository.update_manual_metadata(paper.id, {"title": "Manual title"})
    assert manual is not None
    other = repository.upsert(
        PaperUpsertInput(title="Other", arxiv_id="2101.00002", status="ready")
    ).paper

    updated = repository.apply_automatic_metadata(
        paper.id,
        PaperUpsertInput(
            title="Parsed title",
            venue="Parsed venue",
            year=2024,
            abstract="Parsed abstract",
            doi="10.1000/parsed",
            arxiv_id="2101.00001",
        ),
    )

    assert updated is not None
    assert updated.id == paper.id
    assert repository.list(limit=100).total == 2
    assert updated.title == "Manual title"
    assert updated.auto_title == "Parsed title"
    assert updated.manual_fields == ("title",)
    assert updated.venue == "Parsed venue"
    assert updated.year == 2024
    assert updated.abstract == "Parsed abstract"
    assert updated.doi == "10.1000/parsed"
    assert updated.arxiv_id == "2101.00001"
    assert updated.source == "upload"
    assert updated.status == "queued"

    with pytest.raises(PaperConflictError) as exc_info:
        repository.apply_automatic_metadata(
            paper.id,
            PaperUpsertInput(arxiv_id="2101.00002"),
        )
    assert other.id in exc_info.value.paper_ids
    unchanged = repository.get(paper.id)
    assert unchanged is not None
    assert unchanged.arxiv_id == "2101.00001"
    assert repository.apply_automatic_metadata("missing", PaperUpsertInput(title="x")) is None


def test_pending_source_roundtrip_and_verified_commit(
    repository: PapersRepository, neo4j_client: Neo4jClient
) -> None:
    stub = repository.upsert(
        PaperUpsertInput(title="Stub", doi="10.1000/stub", status="stub")
    ).paper
    manual = repository.update_manual_metadata(stub.id, {"title": "Manual title"})
    assert manual is not None
    pending = PendingSource(
        source="upload",
        pdf_blob="a" * 64,
        metadata=PendingMetadata(title="Form title", venue="Form venue", year=2024),
        previous_status="stub",
    )
    queued = repository.set_pending_source(stub.id, pending, status="queued")
    assert queued is not None
    assert queued.status == "queued"
    assert queued.source is None
    assert queued.doi == "10.1000/stub"
    assert queued.pdf_blob is None
    assert queued.pending_source == pending

    raw = neo4j_client.query(
        "MATCH (p:Paper {id: $id}) RETURN p.pending_source AS pending_source",
        {"id": stub.id},
    )
    assert isinstance(raw[0]["pending_source"], str)
    assert "upload" in raw[0]["pending_source"]

    with pytest.raises(PaperIdentityConflictError) as contradiction:
        repository.verify_identity(stub.id, PaperUpsertInput(doi="10.1000/other"))
    assert contradiction.value.details["paper_id"] == stub.id

    other = repository.upsert(
        PaperUpsertInput(title="Other", arxiv_id="2101.00002", status="ready")
    ).paper
    with pytest.raises(PaperIdentityConflictError) as owned:
        repository.verify_identity(stub.id, PaperUpsertInput(arxiv_id="2101.00002"))
    assert owned.value.details["paper_id"] == other.id
    assert owned.value.details["paper_ids"] == [other.id]

    completed = repository.complete_pending_ingest(
        stub.id,
        PaperUpsertInput(
            title="Parsed title",
            venue="Parsed venue",
            year=2024,
            doi="10.1000/stub",
            arxiv_id="2101.00001",
        ),
        source="upload",
        pdf_blob="a" * 64,
    )
    assert completed is not None
    assert completed.pending_source is None
    assert completed.source == "upload"
    assert completed.pdf_blob == "a" * 64
    assert completed.doi == "10.1000/stub"
    assert completed.arxiv_id == "2101.00001"
    assert completed.title == "Manual title"
    assert completed.manual_fields == ("title",)
    assert completed.auto_title == "Parsed title"
    assert completed.venue == "Parsed venue"
    cleared = repository.clear_pending_source(stub.id)
    assert cleared is not None
    assert cleared.pending_source is None
