import pytest
from fastapi.testclient import TestClient

from app.graph.papers import PaperConflictError, PaperRecord
from app.main import create_app
from tests.fakes import (
    FakeNeo4jClient,
    FakePapersRepository,
    make_author_record,
    make_paper_record,
    noop_schema_bootstrap,
)


def _client(repository: FakePapersRepository) -> TestClient:
    app = create_app(
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
        papers_repository=repository,
    )
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def paper() -> PaperRecord:
    return make_paper_record(
        paper_id="11111111-1111-1111-1111-111111111111",
        title="Original title",
        venue="Original venue",
        year=2024,
        abstract="Original abstract",
        auto_title="Original title",
        auto_venue="Original venue",
        auto_year=2024,
        auto_abstract="Original abstract",
        doi="10.1000/example",
        status="ready",
    )


def test_list_papers_default_envelope_and_effective_fields() -> None:
    first = make_paper_record(paper_id="p1", title="First", status="ready")
    second = make_paper_record(paper_id="p2", title="Second", status="stub")
    repository = FakePapersRepository([first, second])

    with _client(repository) as client:
        response = client.get("/api/v1/papers")

    assert response.status_code == 200
    body = response.json()
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert body["total"] == 2
    assert {item["id"] for item in body["items"]} == {"p1", "p2"}
    assert repository.list_calls == [
        {"limit": 20, "offset": 0, "status": None, "year": None, "category": None}
    ]
    for item in body["items"]:
        assert not any(key.startswith("auto_") for key in item)
        assert "manual_fields" in item


def test_paper_detail_list_and_patch_include_ordered_authors() -> None:
    authors = (
        make_author_record(
            author_id="author-2",
            name="Ada Lovelace",
            orcid="0000-0002-1825-0097",
            openalex_id="A123",
        ),
        make_author_record(author_id="author-1", name="Grace Hopper"),
    )
    with_authors = make_paper_record(
        paper_id="p-authors", title="Authored", authors=authors, status="ready"
    )
    without_authors = make_paper_record(paper_id="p-empty", title="Empty", status="ready")
    repository = FakePapersRepository([with_authors, without_authors])

    with _client(repository) as client:
        detail = client.get("/api/v1/papers/p-authors")
        listed = client.get("/api/v1/papers")
        patched = client.patch("/api/v1/papers/p-authors", json={"title": "Patched"})
        missing = client.get("/api/v1/papers/missing")

    expected_authors = [
        {
            "id": "author-2",
            "name": "Ada Lovelace",
            "orcid": "0000-0002-1825-0097",
            "openalex_id": "A123",
        },
        {
            "id": "author-1",
            "name": "Grace Hopper",
            "orcid": None,
            "openalex_id": None,
        },
    ]
    assert detail.status_code == 200
    assert detail.json()["authors"] == expected_authors
    assert patched.status_code == 200
    assert patched.json()["title"] == "Patched"
    assert patched.json()["authors"] == expected_authors

    assert listed.status_code == 200
    items = {item["id"]: item for item in listed.json()["items"]}
    assert items["p-authors"]["authors"] == expected_authors
    assert items["p-empty"]["authors"] == []

    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_list_papers_filters_and_pagination() -> None:
    papers = [
        make_paper_record(paper_id="p1", title="One", status="ready", year=2024),
        make_paper_record(paper_id="p2", title="Two", status="ready", year=2024),
        make_paper_record(paper_id="p3", title="Three", status="stub", year=2023),
    ]
    repository = FakePapersRepository(papers)

    with _client(repository) as client:
        response = client.get(
            "/api/v1/papers",
            params={"limit": 1, "offset": 1, "status": "ready", "year": 2024},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["limit"] == 1
    assert body["offset"] == 1
    assert body["total"] == 2
    assert len(body["items"]) == 1
    assert body["items"][0]["status"] == "ready"
    assert body["items"][0]["year"] == 2024
    assert repository.list_calls[-1] == {
        "limit": 1,
        "offset": 1,
        "status": "ready",
        "year": 2024,
        "category": None,
    }


@pytest.mark.parametrize(
    "params",
    [
        {"limit": "0"},
        {"limit": "101"},
        {"limit": "abc"},
        {"offset": "-1"},
        {"status": "unknown"},
        {"year": "0"},
        {"category": ""},
        {"category": "   "},
    ],
)
def test_list_papers_invalid_query_returns_422_envelope(params: dict[str, str]) -> None:
    repository = FakePapersRepository()

    with _client(repository) as client:
        response = client.get("/api/v1/papers", params=params)

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["message"] == "Request validation failed"
    assert body["error"]["details"]["errors"]
    assert repository.list_calls == []


def test_list_papers_strips_category_filter_before_repository_lookup() -> None:
    repository = FakePapersRepository()

    with _client(repository) as client:
        response = client.get("/api/v1/papers", params={"category": "  cat-id  "})

    assert response.status_code == 200
    assert repository.list_calls[-1]["category"] == "cat-id"


def test_get_paper_returns_metadata_and_manual_fields(paper: PaperRecord) -> None:
    repository = FakePapersRepository([paper])

    with _client(repository) as client:
        response = client.get("/api/v1/papers/11111111-1111-1111-1111-111111111111")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "11111111-1111-1111-1111-111111111111"
    assert body["title"] == "Original title"
    assert body["venue"] == "Original venue"
    assert body["year"] == 2024
    assert body["abstract"] == "Original abstract"
    assert body["manual_fields"] == []
    assert body["doi"] == "10.1000/example"
    assert body["status"] == "ready"
    assert not any(key.startswith("auto_") for key in body)


def test_paper_responses_expose_has_pdf_and_never_the_blob_key() -> None:
    pdf_key = "a" * 64
    with_pdf = make_paper_record(
        paper_id="p1",
        title="With PDF",
        status="ready",
        pdf_blob=pdf_key,
    )
    without_pdf = make_paper_record(
        paper_id="p2",
        title="Without PDF",
        status="ready",
        pdf_blob=None,
    )
    repository = FakePapersRepository([with_pdf, without_pdf])

    with _client(repository) as client:
        listed = client.get("/api/v1/papers")
        detail_with_pdf = client.get("/api/v1/papers/p1")
        detail_without_pdf = client.get("/api/v1/papers/p2")
        patched = client.patch("/api/v1/papers/p1", json={"title": "Updated title"})

    for response in (listed, detail_with_pdf, detail_without_pdf, patched):
        assert response.status_code == 200
        assert "pdf_blob" not in response.text
        assert pdf_key not in response.text

    items = {item["id"]: item for item in listed.json()["items"]}
    assert items["p1"]["has_pdf"] is True
    assert items["p2"]["has_pdf"] is False
    assert detail_with_pdf.json()["has_pdf"] is True
    assert detail_without_pdf.json()["has_pdf"] is False
    assert patched.json()["has_pdf"] is True


def test_patch_pdf_blob_or_secret_payload_does_not_echo_key(paper: PaperRecord) -> None:
    pdf_key = "b" * 64
    repository = FakePapersRepository([paper])
    paper_id = "11111111-1111-1111-1111-111111111111"

    with _client(repository) as client:
        extra_field = client.patch(f"/api/v1/papers/{paper_id}", json={"pdf_blob": pdf_key})
        invalid_value = client.patch(f"/api/v1/papers/{paper_id}", json={"year": pdf_key})

    for response in (extra_field, invalid_value):
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"
        assert "pdf_blob" not in response.text
        assert pdf_key not in response.text
        assert "input" not in response.text
    assert repository.update_calls == []


def test_openapi_paper_schema_has_has_pdf_not_pdf_blob() -> None:
    with _client(FakePapersRepository()) as client:
        schema = client.get("/openapi.json").json()

    paper_schema = schema["components"]["schemas"]["PaperResponse"]
    assert "has_pdf" in paper_schema["properties"]
    assert "pdf_blob" not in paper_schema["properties"]
    assert "pdf_blob" not in str(schema)


def test_get_missing_paper_returns_404_envelope() -> None:
    repository = FakePapersRepository()

    with _client(repository) as client:
        response = client.get("/api/v1/papers/does-not-exist")

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "Paper not found",
            "details": {"id": "does-not-exist"},
        }
    }


def test_patch_sets_replaces_and_clears_manual_fields(paper: PaperRecord) -> None:
    repository = FakePapersRepository([paper])
    paper_id = "11111111-1111-1111-1111-111111111111"

    with _client(repository) as client:
        first = client.patch(f"/api/v1/papers/{paper_id}", json={"title": "Corrected"})
        second = client.patch(
            f"/api/v1/papers/{paper_id}",
            json={"title": "Corrected again", "venue": "New venue"},
        )
        cleared = client.patch(
            f"/api/v1/papers/{paper_id}",
            json={"title": None},
        )

    assert first.status_code == 200
    assert first.json()["title"] == "Corrected"
    assert first.json()["manual_fields"] == ["title"]
    assert repository.update_calls[0] == (paper_id, {"title": "Corrected"})

    assert second.status_code == 200
    assert second.json()["title"] == "Corrected again"
    assert second.json()["venue"] == "New venue"
    assert second.json()["manual_fields"] == ["title", "venue"]

    assert cleared.status_code == 200
    assert cleared.json()["title"] == "Original title"
    assert cleared.json()["venue"] == "New venue"
    assert cleared.json()["manual_fields"] == ["venue"]
    assert repository.update_calls[-1] == (paper_id, {"title": None})


def test_patch_omitted_fields_are_not_sent_to_repository(paper: PaperRecord) -> None:
    repository = FakePapersRepository([paper])
    paper_id = "11111111-1111-1111-1111-111111111111"

    with _client(repository) as client:
        response = client.patch(f"/api/v1/papers/{paper_id}", json={"abstract": "New"})

    assert response.status_code == 200
    assert response.json()["title"] == "Original title"
    assert response.json()["abstract"] == "New"
    assert response.json()["manual_fields"] == ["abstract"]
    assert repository.update_calls == [(paper_id, {"abstract": "New"})]


@pytest.mark.parametrize(
    "payload",
    [
        {"doi": "10.1000/other"},
        {"status": "ready"},
        {"title": ""},
        {"title": "   "},
        {"year": 0},
        {"year": "not-a-year"},
        {"venue": 12},
    ],
)
def test_patch_invalid_payload_returns_422_envelope(
    paper: PaperRecord, payload: dict[str, object]
) -> None:
    repository = FakePapersRepository([paper])

    with _client(repository) as client:
        response = client.patch(
            "/api/v1/papers/11111111-1111-1111-1111-111111111111",
            json=payload,
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert repository.update_calls == []


def test_patch_missing_paper_returns_404_envelope() -> None:
    repository = FakePapersRepository()

    with _client(repository) as client:
        response = client.patch("/api/v1/papers/missing", json={"title": "New"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    assert response.json()["error"]["details"] == {"id": "missing"}


def test_post_and_delete_papers_are_not_exposed(paper: PaperRecord) -> None:
    repository = FakePapersRepository([paper])

    with _client(repository) as client:
        post = client.post("/api/v1/papers", json={})
        delete = client.delete("/api/v1/papers/11111111-1111-1111-1111-111111111111")

    assert post.status_code == 405
    assert post.json()["error"]["code"] == "method_not_allowed"
    assert delete.status_code == 405
    assert delete.json()["error"]["code"] == "method_not_allowed"


def test_paper_conflict_maps_to_409_envelope() -> None:
    repository = FakePapersRepository()
    repository.raise_on_get = PaperConflictError(
        {"doi=10.1000/a": "p1", "arxiv_id=2101.00001": "p2"}
    )

    with _client(repository) as client:
        response = client.get("/api/v1/papers/any")

    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "paper_conflict"
    assert body["error"]["details"] == {
        "identifiers": {"doi=10.1000/a": "p1", "arxiv_id=2101.00001": "p2"},
        "paper_ids": ["p1", "p2"],
    }


def test_openapi_exposes_only_get_and_patch_for_papers() -> None:
    with _client(FakePapersRepository()) as client:
        schema = client.get("/openapi.json").json()

    assert set(schema["paths"]["/api/v1/papers"]) == {"get"}
    assert set(schema["paths"]["/api/v1/papers/{paper_id}"]) == {"get", "patch"}
