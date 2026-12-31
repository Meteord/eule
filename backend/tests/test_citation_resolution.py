from __future__ import annotations

from collections.abc import Sequence
from typing import Any, cast

import pytest

from app.graph.papers import (
    PaperRecord,
    PaperStubInput,
    normalize_paper_stub_input,
)
from app.graph.structure import (
    CitationInput,
    PaperStructure,
    StructureValidationError,
    normalize_paper_structure,
)
from app.ingest.parsing.models import ParsedDocument, ParsedReference
from app.ingest.structure import (
    ReferenceCitationResolver,
    build_reference_stub,
    extract_reference_identifiers,
)
from tests.fakes import make_paper_record


def test_extract_reference_identifiers_normalizes_fields_urls_and_raw() -> None:
    assert extract_reference_identifiers(
        ParsedReference(
            order=0,
            raw="",
            doi="https://doi.org/10.1000/ABC",
            arxiv_id="arXiv:2101.00001v2",
        )
    ) == ("10.1000/abc", "2101.00001", None)

    assert extract_reference_identifiers(
        ParsedReference(
            order=0,
            raw="See https://openalex.org/W2741809807 and arXiv:2101.00001v3.",
            url="https://arxiv.org/pdf/2101.00001v3.pdf",
        )
    ) == (None, "2101.00001", "W2741809807")

    assert (
        extract_reference_identifiers(
            ParsedReference(
                order=0,
                raw="Journal ref. (doi:10.1000/ABC).",
                url="https://doi.org/10.1000/Other",
            )
        )[0]
        == "10.1000/other"
    )


def test_build_reference_stub_preserves_available_metadata() -> None:
    reference = ParsedReference(
        order=0,
        raw="  Ada   Lovelace.  A paper.  ",
        title="  A   Paper  ",
        authors=(" Ada  Lovelace ", "", "Grace Hopper"),
        year=2021,
        venue="  Journal ",
        volume="12",
        issue="3",
        pages="1-9",
        doi="doi:10.1000/ABC",
        url="https://example.org/paper",
    )

    stub = build_reference_stub(reference)

    assert stub is not None
    assert stub.title == "A Paper"
    assert stub.venue == "Journal"
    assert stub.year == 2021
    assert stub.doi == "10.1000/abc"
    assert stub.authors == ("Ada Lovelace", "Grace Hopper")
    assert stub.reference_key == "doi:10.1000/abc"
    assert stub.external_ids == {
        "reference_raw": "Ada Lovelace. A paper.",
        "reference_url": "https://example.org/paper",
        "reference_volume": "12",
        "reference_issue": "3",
        "reference_pages": "1-9",
    }


def test_build_reference_stub_keys_title_only_references_deterministically() -> None:
    first = build_reference_stub(
        ParsedReference(
            order=0,
            raw="Different raw formatting",
            title="Same Title",
            authors=("Doe, J.",),
            year=2020,
        )
    )
    second = build_reference_stub(
        ParsedReference(
            order=1,
            raw="Another citation string",
            title="  same   title ",
            authors=("DOE, J.",),
            year=2020,
        )
    )
    other = build_reference_stub(
        ParsedReference(
            order=2, raw="Other raw", title="Same Title", authors=("Other, A.",), year=2020
        )
    )

    assert first is not None and second is not None and other is not None
    assert first.reference_key is not None
    assert first.reference_key.startswith("meta:")
    assert first.reference_key == second.reference_key
    assert first.reference_key != other.reference_key


def test_build_reference_stub_skips_empty_reference() -> None:
    assert build_reference_stub(ParsedReference(order=0, raw="   ")) is None


def test_normalize_paper_stub_input_cleans_values() -> None:
    normalized = normalize_paper_stub_input(
        PaperStubInput(
            title="  Title ",
            venue=" ",
            year=0,
            doi="https://doi.org/10.1000/ABC",
            arxiv_id="ARXIV:2101.00001v2",
            openalex_id="https://openalex.org/w123",
            authors=(" Ada  Lovelace ", "ada lovelace", "", "Grace"),
            external_ids=cast(Any, {1: "value"}),
            reference_key=" doi:10.1000/abc ",
        )
    )

    assert normalized == PaperStubInput(
        title="Title",
        venue=None,
        year=None,
        doi="10.1000/abc",
        arxiv_id="2101.00001",
        openalex_id="W123",
        authors=("Ada Lovelace", "Grace"),
        external_ids={"1": "value"},
        reference_key="doi:10.1000/abc",
    )


class FakeReferenceLookup:
    def __init__(
        self,
        papers: Sequence[PaperRecord] = (),
        *,
        by_key: dict[str, PaperRecord] | None = None,
    ) -> None:
        self.by_identifier: dict[str, dict[str, PaperRecord]] = {
            "doi": {},
            "arxiv_id": {},
            "openalex_id": {},
        }
        for paper in papers:
            if paper.doi is not None:
                self.by_identifier["doi"][paper.doi] = paper
            if paper.arxiv_id is not None:
                self.by_identifier["arxiv_id"][paper.arxiv_id] = paper
            if paper.openalex_id is not None:
                self.by_identifier["openalex_id"][paper.openalex_id] = paper
        self.by_key = dict(by_key or {})
        self.calls: list[tuple[PaperStubInput, ...]] = []

    def find_references(
        self, references: Sequence[PaperStubInput]
    ) -> tuple[PaperRecord | None, ...]:
        self.calls.append(tuple(references))
        results: list[PaperRecord | None] = []
        for reference in references:
            found: PaperRecord | None = None
            for identifier in ("doi", "arxiv_id", "openalex_id"):
                value = getattr(reference, identifier)
                if value is not None and value in self.by_identifier[identifier]:
                    found = self.by_identifier[identifier][value]
                    break
            if found is None and reference.reference_key is not None:
                found = self.by_key.get(reference.reference_key)
            results.append(found)
        return tuple(results)


def test_resolver_links_identifiers_dedupes_self_and_plans_stubs() -> None:
    existing = make_paper_record(paper_id="existing-id", title="Existing", doi="10.1000/existing")
    citing = make_paper_record(paper_id="citing-id", title="Citing", doi="10.1000/citing")
    lookup = FakeReferenceLookup([existing, citing])
    resolver = ReferenceCitationResolver(lookup)
    document = ParsedDocument(
        references=(
            ParsedReference(
                order=0,
                raw="First existing citation",
                doi="https://doi.org/10.1000/EXISTING",
            ),
            ParsedReference(
                order=1,
                raw="Duplicate existing citation",
                doi="10.1000/existing",
            ),
            ParsedReference(
                order=2,
                raw="Self citation",
                doi="10.1000/citing",
            ),
            ParsedReference(
                order=3,
                raw="New stub one",
                title="New stub",
                authors=("Ada Lovelace",),
                year=2022,
                arxiv_id="arXiv:2201.00001v2",
            ),
            ParsedReference(
                order=4,
                raw="New stub duplicate",
                arxiv_id="2201.00001",
            ),
            ParsedReference(
                order=5,
                raw="Title only stub",
                title="Title Only",
                year=2020,
            ),
        )
    )

    citations = resolver.resolve_citations("citing-id", document)

    assert len(lookup.calls) == 1
    assert len(lookup.calls[0]) == 4
    by_target = {citation.paper_id: citation for citation in citations}
    assert len(citations) == 3
    assert by_target["existing-id"] == CitationInput(
        paper_id="existing-id",
        context="First existing citation",
    )
    assert "citing-id" not in by_target
    stub_citations = [citation for citation in citations if citation.stub is not None]
    assert len(stub_citations) == 2
    arxiv_stub = next(
        citation for citation in stub_citations if citation.stub and citation.stub.arxiv_id
    )
    assert arxiv_stub.context == "New stub one"
    assert arxiv_stub.stub is not None
    assert arxiv_stub.stub.arxiv_id == "2201.00001"
    assert arxiv_stub.stub.title == "New stub"
    title_stub = next(citation for citation in stub_citations if citation is not arxiv_stub)
    assert title_stub.stub is not None
    assert title_stub.stub.title == "Title Only"
    assert title_stub.stub.reference_key is not None


def test_resolver_does_not_fuzzy_link_title_only_reference() -> None:
    existing = make_paper_record(
        paper_id="existing-id",
        title="Same Title",
        year=2020,
        doi=None,
    )
    lookup = FakeReferenceLookup([existing])
    resolver = ReferenceCitationResolver(lookup)
    document = ParsedDocument(
        references=(ParsedReference(order=0, raw="Ref", title="Same Title", year=2020),)
    )

    citations = resolver.resolve_citations("citing-id", document)

    assert len(citations) == 1
    citation = citations[0]
    assert citation.paper_id != "existing-id"
    assert citation.stub is not None
    assert citation.stub.title == "Same Title"


def test_resolver_reuses_existing_stub_by_reference_key() -> None:
    existing_stub = make_paper_record(
        paper_id="stub-id",
        title="Stubbed",
        year=2021,
        status="stub",
    )
    reference = ParsedReference(
        order=0,
        raw="Doe, J. (2021).",
        title="Stubbed",
        authors=("Doe, J.",),
        year=2021,
    )
    stub = build_reference_stub(reference)
    assert stub is not None and stub.reference_key is not None
    lookup = FakeReferenceLookup(by_key={stub.reference_key: existing_stub})
    resolver = ReferenceCitationResolver(lookup)

    citations = resolver.resolve_citations(
        "citing-id",
        ParsedDocument(references=(reference,)),
    )

    assert citations == (CitationInput(paper_id="stub-id", context="Doe, J. (2021)."),)


def test_resolve_citations_validates_arguments() -> None:
    resolver = ReferenceCitationResolver(FakeReferenceLookup())
    with pytest.raises(ValueError, match="paper_id"):
        resolver.resolve_citations("  ", ParsedDocument())
    with pytest.raises(TypeError, match="ParsedDocument"):
        resolver.resolve_citations("paper-id", cast(Any, object()))


def test_normalize_structure_accepts_planned_stub_and_rejects_bad_stub() -> None:
    stub = PaperStubInput(
        title=" New ",
        doi="https://doi.org/10.1000/ABC",
        reference_key="doi:10.1000/abc",
    )
    normalized = normalize_paper_structure(
        PaperStructure(citations=(CitationInput(paper_id="stub-paper", stub=stub),))
    )
    assert normalized.citations == (
        CitationInput(
            paper_id="stub-paper",
            context=None,
            stub=PaperStubInput(
                title="New",
                doi="10.1000/abc",
                reference_key="doi:10.1000/abc",
            ),
        ),
    )

    with pytest.raises(StructureValidationError, match="PaperStubInput"):
        normalize_paper_structure(
            PaperStructure(
                citations=(
                    CitationInput(paper_id="stub-paper", stub=cast(PaperStubInput, object())),
                )
            )
        )
