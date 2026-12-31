import time
import uuid
from datetime import datetime
from typing import Any

import pytest

from app.graph.driver import Neo4jClient
from app.graph.notes import NoteCreateInput, NoteParent, NotesRepository
from app.graph.papers import PapersRepository, PaperUpsertInput
from app.graph.ratings import (
    RatingsRepository,
    RatingTargetNotFoundError,
    RatingValidationError,
)
from app.graph.schema import LOCAL_USER_ID, apply_schema

pytestmark = pytest.mark.integration


@pytest.fixture
def repository(neo4j_client: Neo4jClient) -> RatingsRepository:
    apply_schema(neo4j_client)
    return RatingsRepository(neo4j_client)


@pytest.fixture
def targets(neo4j_client: Neo4jClient, repository: RatingsRepository) -> tuple[str, str]:
    papers = PapersRepository(neo4j_client)
    notes = NotesRepository(neo4j_client)
    paper = papers.upsert(PaperUpsertInput(title="Paper", status="ready")).paper
    note = notes.create(
        NoteCreateInput(
            kind="note",
            title="Note",
            body="Body",
            parent=NoteParent(type="paper", id=paper.id),
        ),
        user_id=LOCAL_USER_ID,
    )
    return paper.id, note.id


def test_set_update_and_read_paper_and_note_ratings(
    neo4j_client: Neo4jClient,
    repository: RatingsRepository,
    targets: tuple[str, str],
) -> None:
    paper_id, note_id = targets

    first = repository.set_rating("paper", paper_id, 4, user_id=LOCAL_USER_ID)
    assert first.relevance == 4
    datetime.fromisoformat(first.created_at)
    assert repository.get_rating("paper", paper_id, user_id=LOCAL_USER_ID) == first

    edges = neo4j_client.query(
        "MATCH (:User {id: $user})-[r:RATED]->(:Paper {id: $paper}) "
        "RETURN count(r) AS count, collect(properties(r)) AS properties",
        {"user": LOCAL_USER_ID, "paper": paper_id},
    )
    assert edges[0]["count"] == 1
    assert edges[0]["properties"] == [{"relevance": 4, "created_at": first.created_at}]

    time.sleep(0.002)
    updated = repository.set_rating("paper", paper_id, 2, user_id=LOCAL_USER_ID)
    assert updated.relevance == 2
    assert updated.created_at != first.created_at
    assert repository.get_rating("paper", paper_id, user_id=LOCAL_USER_ID) == updated
    edges = neo4j_client.query(
        "MATCH (:User {id: $user})-[r:RATED]->(:Paper {id: $paper}) "
        "RETURN count(r) AS count, collect(r.relevance) AS relevances",
        {"user": LOCAL_USER_ID, "paper": paper_id},
    )
    assert edges[0]["count"] == 1
    assert edges[0]["relevances"] == [2]

    note_rating = repository.set_rating("note", note_id, 5, user_id=LOCAL_USER_ID)
    assert note_rating.relevance == 5
    assert repository.get_rating("note", note_id, user_id=LOCAL_USER_ID) == note_rating

    batch = repository.get_ratings("paper", [paper_id, "missing-paper"], user_id=LOCAL_USER_ID)
    assert batch == {paper_id: updated}
    assert repository.get_ratings("note", [note_id], user_id=LOCAL_USER_ID) == {
        note_id: note_rating
    }
    assert repository.get_ratings("paper", [], user_id=LOCAL_USER_ID) == {}
    assert repository.get_rating("note", "missing-note", user_id=LOCAL_USER_ID) is None


def test_rating_uses_explicit_user_id_and_never_hardcodes_local(
    neo4j_client: Neo4jClient,
    repository: RatingsRepository,
    targets: tuple[str, str],
) -> None:
    paper_id, _ = targets
    custom_user_id = str(uuid.uuid4())
    neo4j_client.execute_write(
        "CREATE (:User {id: $id, name: 'other', created_at: '2026-01-01T00:00:00+00:00'})",
        {"id": custom_user_id},
    )

    rating = repository.set_rating("paper", paper_id, 3, user_id=custom_user_id)
    assert repository.get_rating("paper", paper_id, user_id=custom_user_id) == rating
    assert repository.get_rating("paper", paper_id, user_id=LOCAL_USER_ID) is None

    rows = neo4j_client.query(
        "MATCH (u:User)-[r:RATED]->(:Paper {id: $paper}) "
        "RETURN collect([u.id, r.relevance]) AS ratings",
        {"paper": paper_id},
    )
    assert rows[0]["ratings"] == [[custom_user_id, 3]]


@pytest.mark.parametrize("relevance", [0, 6, -1, True, "3", 3.5, None])
def test_invalid_relevance_is_rejected(
    repository: RatingsRepository,
    targets: tuple[str, str],
    relevance: Any,
) -> None:
    paper_id, _ = targets
    with pytest.raises(RatingValidationError):
        repository.set_rating("paper", paper_id, relevance, user_id=LOCAL_USER_ID)
    assert repository.get_rating("paper", paper_id, user_id=LOCAL_USER_ID) is None


def test_missing_targets_and_users_raise_without_creating_edges(
    neo4j_client: Neo4jClient,
    repository: RatingsRepository,
    targets: tuple[str, str],
) -> None:
    paper_id, note_id = targets

    for target_type, target_id in (("paper", "missing-paper"), ("note", "missing-note")):
        with pytest.raises(RatingTargetNotFoundError) as exc_info:
            repository.set_rating(target_type, target_id, 3, user_id=LOCAL_USER_ID)
        assert exc_info.value.details == {"target": target_type, "id": target_id}

    with pytest.raises(RatingTargetNotFoundError) as exc_info:
        repository.set_rating("paper", paper_id, 3, user_id="missing-user")
    assert exc_info.value.details == {"target": "user", "id": "missing-user"}

    count = neo4j_client.query("MATCH ()-[r:RATED]->() RETURN count(r) AS count")[0]["count"]
    assert count == 0

    bad_target: Any = "category"
    with pytest.raises(RatingValidationError):
        repository.set_rating(bad_target, paper_id, 3, user_id=LOCAL_USER_ID)
    with pytest.raises(RatingValidationError):
        repository.set_rating("paper", paper_id, 3, user_id="   ")
    assert repository.get_rating("paper", note_id, user_id=LOCAL_USER_ID) is None
