from typing import Any

import pytest

from app.graph.merge import (
    CitationProperties,
    PaperMergeRepository,
    RatingEdge,
    StubMergeConflictError,
    StubMergeValidationError,
    decide_rating_winner,
    find_identifier_conflicts,
    plan_metadata_merge,
    resolve_citation_properties,
)
from tests.fakes import FakeNeo4jClient


def test_identifier_conflicts_compare_normalized_canonical_values() -> None:
    assert (
        find_identifier_conflicts(
            {"doi": "https://doi.org/10.1000/ABC", "arxiv_id": "arXiv:2101.00001v2"},
            {"doi": "10.1000/abc", "arxiv_id": "https://arxiv.org/abs/2101.00001"},
        )
        == {}
    )
    assert find_identifier_conflicts(
        {"doi": "10.1000/stub", "openalex_id": "https://openalex.org/W1"},
        {"doi": "10.1000/target", "openalex_id": "W2", "zotero_key": "Z1"},
    ) == {
        "doi": {"stub": "10.1000/stub", "target": "10.1000/target"},
        "openalex_id": {"stub": "W1", "target": "W2"},
    }


def test_plan_metadata_merge_keeps_non_empty_target_and_fills_empty_fields() -> None:
    stub = {
        "title": "Stub title",
        "venue": "Stub venue",
        "year": 2020,
        "abstract": "Stub abstract",
        "manual_fields": ["title", "venue"],
        "auto_title": "Auto stub title",
        "auto_venue": None,
        "doi": "10.1000/stub",
        "arxiv_id": "2101.00001",
        "pdf_blob": "stub-blob",
        "external_ids": {"inspire": "stub-inspire", "s2": "stub-s2"},
    }
    target = {
        "title": "Target title",
        "venue": "",
        "year": None,
        "abstract": "Target abstract",
        "manual_fields": ["venue"],
        "auto_title": "Auto target title",
        "auto_venue": "Auto target venue",
        "auto_abstract": "Auto target abstract",
        "doi": None,
        "arxiv_id": "2101.00001",
        "pdf_blob": "",
        "external_ids": {"inspire": "target-inspire"},
    }

    plan = plan_metadata_merge(stub, target)

    assert plan.updates["venue"] == "Stub venue"
    assert plan.updates["year"] == 2020
    assert plan.updates["auto_year"] == 2020
    assert "auto_venue" not in plan.updates
    assert plan.updates["doi"] == "10.1000/stub"
    assert plan.updates["pdf_blob"] == "stub-blob"
    assert plan.updates["external_ids"] == {
        "inspire": "target-inspire",
        "s2": "stub-s2",
    }
    assert plan.updates["manual_fields"] == ["venue"]
    assert "title" not in plan.updates
    assert "abstract" not in plan.updates
    assert "auto_title" not in plan.updates
    assert "arxiv_id" not in plan.updates
    assert plan.metadata_filled == ("venue", "year")
    assert plan.identifiers_filled == ("doi",)
    assert plan.external_ids_filled == ("s2",)
    assert plan.pdf_blob_filled is True
    assert plan.manual_fields == ("venue",)
    assert plan.manual_fields_added == ()


def test_plan_metadata_merge_does_not_propagate_manual_for_unfilled_fields() -> None:
    stub = {
        "title": None,
        "venue": "Stub venue",
        "manual_fields": ["title"],
    }
    target = {
        "title": "Target title",
        "venue": "Target venue",
        "manual_fields": [],
    }

    plan = plan_metadata_merge(stub, target)

    assert plan.metadata_filled == ()
    assert plan.manual_fields == ()
    assert plan.manual_fields_added == ()
    assert plan.updates["manual_fields"] == []


def test_plan_metadata_merge_rejects_different_non_empty_identifiers() -> None:
    with pytest.raises(StubMergeConflictError) as exc_info:
        plan_metadata_merge(
            {"doi": "10.1000/stub"},
            {"doi": "https://doi.org/10.1000/TARGET"},
        )
    assert exc_info.value.conflicts == {"doi": {"stub": "10.1000/stub", "target": "10.1000/target"}}
    assert exc_info.value.details == {"identifiers": exc_info.value.conflicts}


def test_plan_metadata_merge_fills_manual_stub_field_without_auto_shadow() -> None:
    plan = plan_metadata_merge(
        {"title": "Manual stub title", "manual_fields": ["title"]},
        {"title": None, "manual_fields": []},
    )
    assert plan.updates["title"] == "Manual stub title"
    assert "auto_title" not in plan.updates
    assert plan.manual_fields_added == ("title",)


@pytest.mark.parametrize(
    ("target_props", "stub_props", "expected"),
    [
        (
            CitationProperties(source="parsed", context="target"),
            CitationProperties(source="manual", context="stub"),
            CitationProperties(source="manual", context="target"),
        ),
        (
            CitationProperties(source="manual", context=None),
            CitationProperties(source="parsed", context="stub"),
            CitationProperties(source="manual", context="stub"),
        ),
        (
            CitationProperties(source="parsed", context=""),
            CitationProperties(source="parsed", context="stub"),
            CitationProperties(source="parsed", context="stub"),
        ),
        (
            CitationProperties(source="parsed", context=None),
            CitationProperties(source="parsed", context=None),
            CitationProperties(source="parsed", context=None),
        ),
    ],
)
def test_resolve_citation_properties_policy(
    target_props: CitationProperties,
    stub_props: CitationProperties,
    expected: CitationProperties,
) -> None:
    assert resolve_citation_properties(target_props, stub_props) == expected


def test_resolve_citation_properties_without_target_keeps_stub() -> None:
    stub = CitationProperties(source="manual", context="context")
    assert resolve_citation_properties(None, stub) == stub


@pytest.mark.parametrize(
    ("stub_created", "target_created", "winner", "reason"),
    [
        ("2026-01-02T00:00:00+00:00", "2026-01-01T00:00:00+00:00", "stub", "stub_newer"),
        ("2026-01-01T00:00:00+00:00", "2026-01-02T00:00:00+00:00", "target", "target_newer"),
        ("2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00", "target", "tie_keeps_target"),
        ("2026-01-01T01:00:00+01:00", "2026-01-01T00:00:00Z", "target", "tie_keeps_target"),
    ],
)
def test_decide_rating_winner(
    stub_created: str,
    target_created: str,
    winner: Any,
    reason: Any,
) -> None:
    decision = decide_rating_winner(
        RatingEdge(relevance=5, created_at=stub_created),
        RatingEdge(relevance=2, created_at=target_created),
    )
    assert decision.winner == winner
    assert decision.reason == reason


def test_merge_stub_rejects_self_and_blank_ids_without_touching_the_graph() -> None:
    client = FakeNeo4jClient()
    repository = PaperMergeRepository(client)
    with pytest.raises(StubMergeValidationError):
        repository.merge_stub("same-id", "same-id")
    with pytest.raises(StubMergeValidationError):
        repository.merge_stub("  ", "target-id")
    with pytest.raises(StubMergeValidationError):
        repository.merge_stub("stub-id", "")
    assert client.writes == []
