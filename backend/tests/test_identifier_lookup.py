from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.graph.papers import PaperRecord, PendingSource
from app.ingest.http import HttpClient, HttpResponse
from app.ingest.lookup import (
    IdentifierLookupProvider,
    LookupCandidate,
    LookupProviderError,
    LookupQuery,
    OpenAlexLookupProvider,
)
from app.main import create_app
from app.workers.jobs import JobService, JobStore, TransientJobError
from tests.fakes import (
    FakeNeo4jClient,
    FakePapersRepository,
    make_author_record,
    make_paper_record,
    noop_schema_bootstrap,
)
from tests.ingest_fakes import FakeHttpClient, FakeHttpResponse


def _work(
    *,
    work_id: str | None = "https://openalex.org/W2741809807",
    doi: str | None = "https://doi.org/10.1000/ABC",
    title: str | None = "Attention Is All You Need",
    year: int | None = 2017,
    authors: list[str] | None = None,
    venue: str | None = "NeurIPS",
    arxiv: str | None = None,
) -> dict[str, Any]:
    author_names = authors if authors is not None else ["Ashish Vaswani", "Noam Shazeer"]
    payload: dict[str, Any] = {
        "id": work_id,
        "doi": doi,
        "display_name": title,
        "publication_year": year,
        "authorships": [
            {"author": {"display_name": name}, "raw_author_name": name} for name in author_names
        ],
        "primary_location": {"source": {"display_name": venue}} if venue else None,
        "ids": {"openalex": work_id, "doi": doi, "arxiv": arxiv}
        if arxiv
        else {"openalex": work_id, "doi": doi},
        "locations": [],
    }
    return payload


def _payload(*works: dict[str, Any]) -> bytes:
    return json.dumps({"meta": {"count": len(works)}, "results": list(works)}).encode()


class FakeLookupProvider(IdentifierLookupProvider):
    name = "openalex"

    def __init__(
        self,
        candidates: list[LookupCandidate] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.candidates = list(candidates or [])
        self.error = error
        self.calls: list[tuple[LookupQuery, int, float]] = []

    def search(
        self,
        query: LookupQuery,
        *,
        http: HttpClient,
        max_metadata_bytes: int,
        timeout: float,
    ) -> list[LookupCandidate]:
        self.calls.append((query, max_metadata_bytes, timeout))
        if self.error is not None:
            raise self.error
        return list(self.candidates)


class RaisingHttpClient:
    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls: list[str] = []

    def open(
        self,
        url: str,
        *,
        headers: Any = None,
        timeout: float = 30.0,
    ) -> HttpResponse:
        self.calls.append(url)
        raise self.error


class FakeScheduler:
    def schedule(self, job_id: str, *, eta: Any = None) -> None:
        del job_id, eta


@pytest.fixture
def repository() -> FakePapersRepository:
    return FakePapersRepository()


@pytest.fixture
def job_service(tmp_path: Path) -> JobService:
    return JobService(
        JobStore(tmp_path / "queue.db"),
        FakeScheduler(),
        max_attempts=3,
        retry_base_delay_seconds=1.0,
        retry_max_delay_seconds=5.0,
    )


def _client(
    repository: FakePapersRepository,
    job_service: JobService,
    provider: IdentifierLookupProvider,
) -> TestClient:
    app = create_app(
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
        papers_repository=repository,
        job_service=job_service,
        identifier_lookup_provider=provider,
    )
    return TestClient(app, raise_server_exceptions=False)


def _paper(
    *,
    paper_id: str = "stub-1",
    title: str | None = "Attention Is All You Need",
    doi: str | None = None,
    arxiv_id: str | None = None,
    openalex_id: str | None = None,
    status: Any = "stub",
    authors: tuple[str, ...] = ("Ashish Vaswani", "Noam Shazeer"),
    year: int | None = 2017,
    pending_source: PendingSource | None = None,
) -> PaperRecord:
    return make_paper_record(
        paper_id=paper_id,
        title=title,
        year=year,
        doi=doi,
        arxiv_id=arxiv_id,
        openalex_id=openalex_id,
        status=status,
        authors=tuple(
            make_author_record(author_id=f"a-{i}", name=name) for i, name in enumerate(authors)
        ),
        pending_source=pending_source,
    )


def _candidate(**overrides: Any) -> LookupCandidate:
    defaults: dict[str, Any] = {
        "title": "Attention Is All You Need",
        "authors": ("Ashish Vaswani", "Noam Shazeer"),
        "year": 2017,
        "venue": "NeurIPS",
        "doi": "10.1000/abc",
        "arxiv_id": "1706.03762",
        "openalex_id": "W2741809807",
    }
    defaults.update(overrides)
    return LookupCandidate(**defaults)


def test_openalex_lookup_builds_query_from_title_author_and_year() -> None:
    provider = OpenAlexLookupProvider()

    url = provider.build_url(
        LookupQuery(
            title="Attention Is All You Need",
            authors=("Vaswani, Ashish", "Noam Shazeer"),
            year=2017,
        )
    )

    parsed = urlparse(url)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == "https://api.openalex.org/works"
    params = parse_qs(parsed.query)
    assert params["search"] == ["Attention Is All You Need"]
    assert params["filter"] == ["publication_year:2017,raw_author_name.search:Vaswani Ashish"]
    assert params["per-page"] == ["5"]
    assert "display_name" in params["select"][0]
    assert "authorships" in params["select"][0]


def test_openalex_lookup_sends_bounded_request_and_parses_candidates() -> None:
    provider = OpenAlexLookupProvider()
    query = LookupQuery(
        title="Attention Is All You Need",
        authors=("Ashish Vaswani", "Noam Shazeer"),
        year=2017,
    )
    client = FakeHttpClient(
        {
            provider.build_url(query): FakeHttpResponse(
                headers={"content-type": "application/json"},
                body=_payload(
                    _work(arxiv="https://arxiv.org/abs/1706.03762v2"),
                    _work(work_id=None, doi=None, arxiv=None),
                    _work(
                        work_id="https://openalex.org/W2741809807",
                        doi="https://doi.org/10.1000/ABC",
                        arxiv="https://arxiv.org/abs/1706.03762",
                    ),
                ),
            )
        }
    )

    candidates = provider.search(
        query,
        http=client,
        max_metadata_bytes=4096,
        timeout=4.5,
    )

    assert len(client.calls) == 1
    url, headers, timeout = client.calls[0]
    assert url == provider.build_url(query)
    assert headers["Accept"] == "application/json"
    assert timeout == 4.5
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.title == "Attention Is All You Need"
    assert candidate.authors == ("Ashish Vaswani", "Noam Shazeer")
    assert candidate.year == 2017
    assert candidate.venue == "NeurIPS"
    assert candidate.doi == "10.1000/abc"
    assert candidate.arxiv_id == "1706.03762"
    assert candidate.openalex_id == "W2741809807"


def test_openalex_lookup_filters_unidentifiable_candidates_and_caps_results() -> None:
    payload = _payload(
        _work(work_id=None, doi=None, arxiv=None),
        _work(work_id="https://openalex.org/W2", doi="https://doi.org/10.1000/two"),
        _work(work_id="https://openalex.org/W3", doi="https://doi.org/10.1000/three"),
        _work(work_id="https://openalex.org/W4", doi="https://doi.org/10.1000/four"),
    )
    provider = OpenAlexLookupProvider(max_results=2)
    client = FakeHttpClient(
        {provider.build_url(LookupQuery(title="Title")): FakeHttpResponse(body=payload)}
    )

    candidates = provider.search(
        LookupQuery(title="Title"),
        http=client,
        max_metadata_bytes=4096,
        timeout=1.0,
    )

    assert [candidate.doi for candidate in candidates] == ["10.1000/two", "10.1000/three"]


def test_openalex_lookup_maps_rate_limit_timeout_and_errors() -> None:
    url = OpenAlexLookupProvider().build_url(LookupQuery(title="Title"))
    provider = OpenAlexLookupProvider()

    with pytest.raises(LookupProviderError) as rate_limited:
        provider.search(
            LookupQuery(title="Title"),
            http=FakeHttpClient({url: FakeHttpResponse(status_code=429)}),
            max_metadata_bytes=1024,
            timeout=1.0,
        )
    assert rate_limited.value.status_code == 429
    assert rate_limited.value.code == "lookup_rate_limited"
    assert rate_limited.value.retryable is True

    with pytest.raises(LookupProviderError) as timeout_error:
        provider.search(
            LookupQuery(title="Title"),
            http=RaisingHttpClient(TransientJobError("Timed out requesting OpenAlex")),
            max_metadata_bytes=1024,
            timeout=1.0,
        )
    assert timeout_error.value.code == "lookup_timeout"
    assert timeout_error.value.retryable is True

    with pytest.raises(LookupProviderError) as server_error:
        provider.search(
            LookupQuery(title="Title"),
            http=FakeHttpClient({url: FakeHttpResponse(status_code=503)}),
            max_metadata_bytes=1024,
            timeout=1.0,
        )
    assert server_error.value.status_code == 502
    assert server_error.value.code == "lookup_provider_error"

    with pytest.raises(LookupProviderError) as invalid:
        provider.search(
            LookupQuery(title="Title"),
            http=FakeHttpClient({url: FakeHttpResponse(body=b"not-json")}),
            max_metadata_bytes=1024,
            timeout=1.0,
        )
    assert invalid.value.code == "lookup_provider_error"


def test_identifier_lookup_returns_identifiable_candidates_without_mutating_paper(
    repository: FakePapersRepository, job_service: JobService
) -> None:
    paper = _paper()
    repository.papers[paper.id] = paper
    provider = FakeLookupProvider(
        [
            _candidate(),
            _candidate(title="No identifier", doi=None, arxiv_id=None, openalex_id=None),
        ]
    )

    with _client(repository, job_service, provider) as client:
        response = client.get("/api/v1/papers/stub-1/identifier-candidates")

    assert response.status_code == 200
    assert response.json() == {
        "provider": "openalex",
        "items": [
            {
                "title": "Attention Is All You Need",
                "authors": ["Ashish Vaswani", "Noam Shazeer"],
                "year": 2017,
                "venue": "NeurIPS",
                "doi": "10.1000/abc",
                "arxiv_id": "1706.03762",
                "openalex_id": "W2741809807",
            }
        ],
    }
    assert provider.calls == [
        (
            LookupQuery(
                title="Attention Is All You Need",
                authors=("Ashish Vaswani", "Noam Shazeer"),
                year=2017,
            ),
            5 * 1024 * 1024,
            30.0,
        )
    ]
    assert repository.papers[paper.id] == paper
    assert job_service.store.list_active() == []


def test_identifier_lookup_allows_failed_papers_and_empty_results(
    repository: FakePapersRepository, job_service: JobService
) -> None:
    failed = _paper(paper_id="failed-1", status="failed", title="Failed title")
    repository.papers[failed.id] = failed
    provider = FakeLookupProvider([])

    with _client(repository, job_service, provider) as client:
        response = client.get("/api/v1/papers/failed-1/identifier-candidates")

    assert response.status_code == 200
    assert response.json() == {"provider": "openalex", "items": []}
    assert provider.calls[0][0].title == "Failed title"
    assert repository.papers[failed.id] == failed


@pytest.mark.parametrize(
    ("paper", "status_code", "code"),
    [
        (_paper(paper_id="has-id", doi="10.1000/existing"), 409, "identifier_present"),
        (_paper(paper_id="ready-paper", status="ready"), 409, "paper_not_eligible"),
        (_paper(paper_id="no-title", title="   "), 422, "lookup_metadata_missing"),
    ],
)
def test_identifier_lookup_rejects_ineligible_targets(
    paper: PaperRecord,
    status_code: int,
    code: str,
    repository: FakePapersRepository,
    job_service: JobService,
) -> None:
    repository.papers[paper.id] = paper
    provider = FakeLookupProvider([_candidate()])

    with _client(repository, job_service, provider) as client:
        response = client.get(f"/api/v1/papers/{paper.id}/identifier-candidates")

    assert response.status_code == status_code
    assert response.json()["error"]["code"] == code
    assert provider.calls == []
    assert repository.papers[paper.id] == paper


def test_identifier_lookup_missing_paper_returns_404(
    repository: FakePapersRepository, job_service: JobService
) -> None:
    provider = FakeLookupProvider()

    with _client(repository, job_service, provider) as client:
        response = client.get("/api/v1/papers/missing/identifier-candidates")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    assert provider.calls == []


def test_identifier_lookup_reports_retryable_provider_failures_without_changes(
    repository: FakePapersRepository, job_service: JobService
) -> None:
    paper = _paper(paper_id="stub-1")
    repository.papers[paper.id] = paper

    cases = [
        (
            LookupProviderError(
                "OpenAlex rate limit reached. Try again in a moment.",
                code="lookup_rate_limited",
                status_code=429,
            ),
            429,
            "lookup_rate_limited",
        ),
        (
            LookupProviderError("OpenAlex lookup timed out. Try again.", code="lookup_timeout"),
            502,
            "lookup_timeout",
        ),
        (LookupProviderError("OpenAlex lookup failed."), 502, "lookup_provider_error"),
    ]
    for error, status_code, code in cases:
        provider = FakeLookupProvider(error=error)
        with _client(repository, job_service, provider) as client:
            response = client.get("/api/v1/papers/stub-1/identifier-candidates")
        assert response.status_code == status_code
        body = response.json()
        assert body["error"]["code"] == code
        assert body["error"]["details"]["provider"] == "openalex"
        assert body["error"]["details"]["retryable"] is True
        assert repository.papers[paper.id] == paper
        assert job_service.store.list_active() == []
