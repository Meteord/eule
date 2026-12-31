import math

import pytest

from app.search.fusion import fuse_ranked_lists
from app.search.models import RankedCandidateList
from app.search.retrieval import lucene_query_text
from tests.search_fakes import (
    chunk_candidate,
    figure_candidate,
    note_candidate,
    paper_candidate,
)


def test_fuse_rrf_scores_orders_by_summed_contributions() -> None:
    paper_a = paper_candidate("p-a", score=9.0)
    paper_b = paper_candidate("p-b", score=8.0)
    ranked_lists = [
        RankedCandidateList("keyword:paper", (paper_a, paper_b)),
        RankedCandidateList("semantic:paper:text", (paper_b, paper_a)),
    ]

    hits = fuse_ranked_lists(ranked_lists, rrf_k=60, debug=True)

    assert [hit.id for hit in hits] == ["p-a", "p-b"]
    expected = 1 / 61 + 1 / 62
    assert hits[0].score == pytest.approx(expected)
    assert hits[1].score == pytest.approx(expected)
    assert hits[0].debug[0].source == "keyword:paper"
    assert {(entry.source, entry.rank, entry.score) for entry in hits[0].debug} == {
        ("keyword:paper", 1, 9.0),
        ("semantic:paper:text", 2, 9.0),
    }
    assert all(entry.rrf_score == pytest.approx(1 / (60 + entry.rank)) for entry in hits[0].debug)
    assert [entry.source for entry in hits[0].debug] == [
        "keyword:paper",
        "semantic:paper:text",
    ]


def test_fuse_respects_configurable_rrf_k() -> None:
    ranked = [RankedCandidateList("keyword:note", (note_candidate("n1"),))]

    hit = fuse_ranked_lists(ranked, rrf_k=10)[0]

    assert hit.score == pytest.approx(1 / 11)


def test_fuse_groups_chunks_under_paper_with_best_snippet_and_section() -> None:
    paper_hit = paper_candidate("p1", abstract="paper abstract", score=5.0)
    first_chunk = chunk_candidate(
        "p1",
        "c1",
        text="best chunk text",
        section_id="s-methods",
        section_title="Methods",
        section_kind="methods",
        score=7.0,
    )
    second_chunk = chunk_candidate(
        "p1",
        "c2",
        text="worse chunk text",
        section_id="s-results",
        section_title="Results",
        section_kind="results",
        score=6.0,
    )
    other_paper_chunk = chunk_candidate(
        "p2",
        "c3",
        text="other chunk text",
        section_id="s-intro",
        section_title="Introduction",
        section_kind="introduction",
        score=4.0,
    )
    ranked_lists = [
        RankedCandidateList("keyword:paper", (paper_hit,)),
        RankedCandidateList(
            "keyword:chunk",
            (first_chunk, second_chunk, first_chunk, other_paper_chunk),
        ),
    ]

    hits = fuse_ranked_lists(ranked_lists, debug=True)

    paper_ids = [hit.id for hit in hits if hit.type == "paper"]
    assert paper_ids == ["p1", "p2"]
    assert len(paper_ids) == len(set(paper_ids))
    p1 = next(hit for hit in hits if hit.type == "paper" and hit.id == "p1")
    assert p1.snippet == "best chunk text"
    assert p1.section is not None
    assert p1.section.id == "s-methods"
    assert p1.section.title == "Methods"
    assert p1.section.kind == "methods"
    assert p1.chunk_id == "c1"
    assert p1.paper is not None
    assert p1.paper.id == "p1"
    assert p1.paper.title == "Paper title"
    # Duplicate chunk inside one source list keeps only its best (first) rank.
    chunk_source = [entry for entry in p1.debug if entry.source == "keyword:chunk"]
    assert len(chunk_source) == 1
    assert chunk_source[0].rank == 1
    source_names = {entry.source for entry in p1.debug}
    assert source_names == {"keyword:paper", "keyword:chunk"}
    p2 = next(hit for hit in hits if hit.type == "paper" and hit.id == "p2")
    assert p2.snippet == "other chunk text"
    assert p2.section is not None and p2.section.kind == "introduction"


def test_fuse_picks_best_chunk_across_sources() -> None:
    keyword_chunk = chunk_candidate(
        "p1",
        "c-keyword",
        text="keyword snippet",
        section_title="Methods",
        section_kind="methods",
    )
    semantic_chunk = chunk_candidate(
        "p1",
        "c-semantic",
        text="semantic snippet",
        section_title="Results",
        section_kind="results",
    )
    ranked_lists = [
        RankedCandidateList("keyword:chunk", (keyword_chunk,)),
        RankedCandidateList(
            "semantic:chunk:text",
            (paper_candidate("p-other"), semantic_chunk),
        ),
    ]

    hits = fuse_ranked_lists(ranked_lists, debug=True)
    p1 = next(hit for hit in hits if hit.id == "p1")

    # keyword rank 1 (1/61) beats semantic rank 2 (1/62).
    assert p1.snippet == "keyword snippet"
    assert p1.section is not None and p1.section.kind == "methods"
    assert {entry.source for entry in p1.debug} == {
        "keyword:chunk",
        "semantic:chunk:text",
    }


def test_fuse_builds_typed_note_and_figure_hits() -> None:
    ranked_lists = [
        RankedCandidateList(
            "keyword:note",
            (note_candidate("n1", title="Claim", text="Claim body", note_kind="claim"),),
        ),
        RankedCandidateList(
            "keyword:figure",
            (
                figure_candidate(
                    "f1",
                    caption="Attention figure",
                    ocr_text="OCR text",
                    page=4,
                    image_blob="crop",
                ),
                figure_candidate(
                    "f2",
                    caption=None,
                    ocr_text="only ocr",
                    image_blob=None,
                    paper_id=None,
                ),
            ),
        ),
    ]

    hits = fuse_ranked_lists(ranked_lists, debug=False)
    note = next(hit for hit in hits if hit.type == "note")
    assert note.title == "Claim"
    assert note.note_kind == "claim"
    assert note.snippet == "Claim body"
    assert note.paper is not None and note.paper.id == "paper-1"
    assert note.debug == ()
    figure = next(hit for hit in hits if hit.id == "f1")
    assert figure.type == "figure"
    assert figure.snippet == "Attention figure"
    assert figure.caption == "Attention figure"
    assert figure.ocr_text == "OCR text"
    assert figure.page == 4
    assert figure.image_url == "/api/v1/figures/f1/image"
    assert figure.paper is not None and figure.paper.id == "paper-1"
    figure_without_image = next(hit for hit in hits if hit.id == "f2")
    assert figure_without_image.snippet == "only ocr"
    assert figure_without_image.image_url is None
    assert figure_without_image.paper is None


def test_fuse_dedupes_paper_found_through_paper_and_chunk_indexes() -> None:
    ranked_lists = [
        RankedCandidateList("keyword:paper", (paper_candidate("p1"),)),
        RankedCandidateList("keyword:chunk", (chunk_candidate("p1", "c1", text="snippet"),)),
        RankedCandidateList(
            "semantic:paper:text",
            (paper_candidate("p1"),),
        ),
        RankedCandidateList(
            "semantic:chunk:text",
            (chunk_candidate("p1", "c1", text="snippet"),),
        ),
    ]

    hits = fuse_ranked_lists(ranked_lists, debug=True)

    assert len(hits) == 1
    assert hits[0].type == "paper"
    assert hits[0].id == "p1"
    assert len(hits[0].debug) == 4
    assert hits[0].score == pytest.approx(4 / 61)


def test_fuse_is_empty_without_lists_and_rejects_invalid_k() -> None:
    assert fuse_ranked_lists([]) == ()
    with pytest.raises(ValueError, match="rrf_k"):
        fuse_ranked_lists([], rrf_k=0)


def test_fuse_truncates_long_snippet() -> None:
    long_text = "word " * 200
    hit = fuse_ranked_lists(
        [RankedCandidateList("keyword:note", (note_candidate("n1", text=long_text),))]
    )[0]

    assert hit.snippet is not None
    assert hit.snippet.endswith("...")
    assert len(hit.snippet) <= 500
    assert math.isfinite(hit.score)


def test_lucene_query_text_escapes_user_syntax() -> None:
    escaped = lucene_query_text('attention AND (title:foo*) "bar" -baz')

    assert "AND" not in escaped.split()
    assert "and" in escaped.split()
    assert "\\(" in escaped
    assert "\\)" in escaped
    assert "\\:" in escaped
    assert "\\*" in escaped
    assert '\\"' in escaped
    assert "\\-" in escaped
    assert lucene_query_text("  ") == ""
