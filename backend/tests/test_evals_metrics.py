import math

import pytest

from app.search.models import (
    PaperContext,
    SearchHit,
    SearchResult,
    SectionContext,
)
from evals.metrics import (
    QueryMetrics,
    RankedHit,
    RelevanceTarget,
    TargetIdentity,
    evaluate_ranking,
    ndcg_at_k,
    ranked_hits_from_result,
    recall_at_k,
    reciprocal_rank,
    summarize_metrics,
)


def _paper_target(
    paper_id: str,
    *,
    relevance: int = 1,
    section_id: str | None = None,
) -> RelevanceTarget:
    return RelevanceTarget(
        identity=TargetIdentity(
            result_type="paper",
            id=paper_id,
            section_id=section_id,
        ),
        relevance=relevance,
    )


def _figure_target(figure_id: str, *, relevance: int = 1) -> RelevanceTarget:
    return RelevanceTarget(
        identity=TargetIdentity(result_type="figure", id=figure_id),
        relevance=relevance,
    )


def _note_target(note_id: str, *, relevance: int = 1) -> RelevanceTarget:
    return RelevanceTarget(
        identity=TargetIdentity(result_type="note", id=note_id),
        relevance=relevance,
    )


def test_graded_ndcg_mrr_and_recall_have_known_expected_values() -> None:
    target_a = _paper_target("paper-a", relevance=3)
    target_b = _paper_target("paper-b", relevance=2)
    target_c = _figure_target("figure-c", relevance=1)
    hits = (
        RankedHit(type="paper", id="paper-b"),
        RankedHit(type="paper", id="paper-a"),
        RankedHit(type="figure", id="figure-c"),
    )

    assert recall_at_k(hits, (target_a, target_b, target_c), k=1) == pytest.approx(1 / 3)
    assert recall_at_k(hits, (target_a, target_b, target_c), k=2) == pytest.approx(2 / 3)
    assert recall_at_k(hits, (target_a, target_b, target_c), k=3) == pytest.approx(1.0)
    assert reciprocal_rank(hits, (target_a, target_b, target_c)) == pytest.approx(1.0)

    dcg = (2**2 - 1) / math.log2(2) + (2**3 - 1) / math.log2(3) + (2**1 - 1) / math.log2(4)
    ideal = (2**3 - 1) / math.log2(2) + (2**2 - 1) / math.log2(3) + (2**1 - 1) / math.log2(4)
    assert ndcg_at_k(hits, (target_a, target_b, target_c), k=10) == pytest.approx(dcg / ideal)

    metrics = evaluate_ranking(hits, (target_a, target_b, target_c), k=10)
    assert metrics.recall_at_k == pytest.approx(1.0)
    assert metrics.mrr == pytest.approx(1.0)
    assert metrics.ndcg_at_10 == pytest.approx(dcg / ideal)


def test_reversed_graded_order_matches_hand_computed_ndcg() -> None:
    targets = (_paper_target("a", relevance=3), _figure_target("b", relevance=2))
    hits = (RankedHit(type="figure", id="b"), RankedHit(type="paper", id="a"))

    expected = (3 + 7 / math.log2(3)) / (7 + 3 / math.log2(3))
    assert ndcg_at_k(hits, targets, k=10) == pytest.approx(expected)
    assert reciprocal_rank(hits, targets) == pytest.approx(1.0)


def test_no_relevant_hit_yields_zero_metrics() -> None:
    targets = (_paper_target("a"), _note_target("n1"))
    hits = (
        RankedHit(type="paper", id="unrelated"),
        RankedHit(type="note", id="other-note"),
    )

    assert recall_at_k(hits, targets, k=10) == 0.0
    assert reciprocal_rank(hits, targets) == 0.0
    assert ndcg_at_k(hits, targets, k=10) == 0.0
    assert evaluate_ranking(hits, targets) == QueryMetrics(0.0, 0.0, 0.0)


def test_duplicate_hits_for_one_target_do_not_inflate_metrics() -> None:
    target = _paper_target("p1", relevance=3)
    hits = (
        RankedHit(type="paper", id="p1"),
        RankedHit(type="paper", id="p1"),
        RankedHit(type="paper", id="p1"),
    )

    assert recall_at_k(hits, (target,), k=10) == 1.0
    assert reciprocal_rank(hits, (target,)) == 1.0
    assert ndcg_at_k(hits, (target,), k=10) == 1.0


def test_paper_section_targets_require_matching_section_context() -> None:
    target = _paper_target("p1", section_id="section-x")
    hits = (
        RankedHit(type="paper", id="p1", section_id="section-y"),
        RankedHit(type="paper", id="p1", section_id="section-x"),
    )

    assert recall_at_k(hits, (target,), k=1) == 0.0
    assert recall_at_k(hits, (target,), k=2) == 1.0
    assert reciprocal_rank(hits, (target,)) == pytest.approx(0.5)
    assert ndcg_at_k(hits, (target,), k=10) == pytest.approx(1 / math.log2(3))


def test_partial_multi_target_recall_and_ndcg() -> None:
    targets = (_paper_target("a", relevance=1), _paper_target("b", relevance=1))
    hits = (RankedHit(type="paper", id="a"),)

    assert recall_at_k(hits, targets, k=10) == pytest.approx(0.5)
    assert reciprocal_rank(hits, targets) == pytest.approx(1.0)
    ideal = 1 + 1 / math.log2(3)
    assert ndcg_at_k(hits, targets, k=10) == pytest.approx(1 / ideal)


def test_result_type_must_match_target_type() -> None:
    target = _figure_target("node-1")
    hits = (RankedHit(type="paper", id="node-1"),)

    assert recall_at_k(hits, (target,), k=10) == 0.0
    assert reciprocal_rank(hits, (target,)) == 0.0


def test_ndcg_at_10_truncates_beyond_ten_results() -> None:
    target = _paper_target("a", relevance=1)
    hits = tuple(RankedHit(type="note", id=f"n{index}") for index in range(10)) + (
        RankedHit(type="paper", id="a"),
    )

    assert recall_at_k(hits, (target,), k=11) == 1.0
    assert reciprocal_rank(hits, (target,)) == pytest.approx(1 / 11)
    assert ndcg_at_k(hits, (target,), k=10) == 0.0


def test_summarize_metrics_averages_groups_and_formats() -> None:
    metrics = (
        QueryMetrics(recall_at_k=1.0, mrr=1.0, ndcg_at_10=0.8),
        QueryMetrics(recall_at_k=0.5, mrr=0.5, ndcg_at_10=0.4),
    )
    summary = summarize_metrics(metrics)

    assert summary.queries == 2
    assert summary.recall_at_k == pytest.approx(0.75)
    assert summary.mrr == pytest.approx(0.75)
    assert summary.ndcg_at_10 == pytest.approx(0.6)
    assert summary.to_dict() == {
        "queries": 2,
        "recall_at_k": 0.75,
        "mrr": 0.75,
        "ndcg_at_10": 0.6,
    }
    empty = summarize_metrics(())
    assert empty.queries == 0
    assert empty.to_dict() == {
        "queries": 0,
        "recall_at_k": 0.0,
        "mrr": 0.0,
        "ndcg_at_10": 0.0,
    }


def test_ranked_hits_from_result_extracts_identity_and_section() -> None:
    result = SearchResult(
        query="attention",
        mode="hybrid",
        top_k=10,
        total=3,
        hits=(
            SearchHit(
                type="paper",
                id="p1",
                score=0.5,
                snippet="chunk",
                paper=PaperContext(id="p1", title="Paper"),
                section=SectionContext(id="s1", title="Methods", kind="methods"),
                chunk_id="c1",
            ),
            SearchHit(type="note", id="n1", score=0.4, snippet="note body"),
            SearchHit(type="figure", id="f1", score=0.3, snippet="caption"),
        ),
    )

    assert ranked_hits_from_result(result) == (
        RankedHit(type="paper", id="p1", section_id="s1"),
        RankedHit(type="note", id="n1"),
        RankedHit(type="figure", id="f1"),
    )


def test_metric_inputs_are_validated() -> None:
    target = _paper_target("a")
    with pytest.raises(ValueError, match="positive integer"):
        RelevanceTarget(TargetIdentity(result_type="paper", id="a"), relevance=0)
    with pytest.raises(ValueError, match="positive integer"):
        RelevanceTarget(TargetIdentity(result_type="paper", id="a"), relevance=True)
    with pytest.raises(ValueError, match="at least one"):
        recall_at_k((), (), k=10)
    with pytest.raises(ValueError, match="k must be"):
        recall_at_k((), (target,), k=0)
    with pytest.raises(ValueError, match="at least one"):
        ndcg_at_k((), (), k=10)
    with pytest.raises(ValueError, match="k must be"):
        ndcg_at_k((), (target,), k=0)
    with pytest.raises(ValueError, match="at least one"):
        reciprocal_rank((), ())
