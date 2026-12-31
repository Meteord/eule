from __future__ import annotations

import pytest

from app.ingest.parsing import (
    OcrPageMarkdown,
    markdown_pages_to_sections,
)


def test_markdown_headings_become_ordered_sections_with_inferred_kinds() -> None:
    pages = [
        OcrPageMarkdown(
            page=1,
            markdown=(
                "# Abstract\n\n"
                "A short abstract paragraph.\n\n"
                "## 1 Introduction\n\n"
                "Introduction body text.\n\n"
                "```python\n"
                "# not a heading\n"
                "```\n"
            ),
        ),
        OcrPageMarkdown(
            page=2,
            markdown=(
                "## 2 Methods ###\n\n"
                "Methods paragraph one.\n\n"
                "Methods paragraph two.\n\n"
                "## 3 Results\n\n"
                "Result body.\n"
            ),
        ),
    ]

    sections = markdown_pages_to_sections(pages)

    assert [section.order for section in sections] == [0, 1, 2, 3]
    assert [section.kind for section in sections] == [
        "abstract",
        "introduction",
        "methods",
        "results",
    ]
    assert [section.title for section in sections] == [
        "Abstract",
        "1 Introduction",
        "2 Methods",
        "3 Results",
    ]
    assert sections[0].text == "A short abstract paragraph."
    assert sections[1].text == ("Introduction body text.\n\n```python\n# not a heading\n```")
    assert sections[2].text == "Methods paragraph one.\n\nMethods paragraph two."


def test_page_preamble_before_first_heading_is_preserved() -> None:
    sections = markdown_pages_to_sections(
        [OcrPageMarkdown(page=1, markdown="Preamble text.\n\n# Methods\n\nMethod body.")]
    )

    assert [section.title for section in sections] == ["Page 1", "Methods"]
    assert sections[0].text == "Preamble text."
    assert sections[0].kind == "other"


def test_heading_without_body_is_skipped_and_empty_pages_produce_no_sections() -> None:
    sections = markdown_pages_to_sections(
        [
            OcrPageMarkdown(page=1, markdown="# Title\n\n## Introduction\n\nBody text."),
            OcrPageMarkdown(page=2, markdown="   \n\n"),
            OcrPageMarkdown(page=3, markdown="# Only a heading"),
        ]
    )

    assert len(sections) == 1
    assert sections[0].title == "Introduction"
    assert sections[0].kind == "introduction"
    assert sections[0].order == 0


def test_page_without_headings_falls_back_to_paragraph_windows() -> None:
    markdown = "First alpha beta gamma.\n\nSecond delta epsilon zeta.\n\nThird eta theta iota."

    sections = markdown_pages_to_sections(
        [OcrPageMarkdown(page=3, markdown=markdown)],
        paragraph_window_tokens=8,
    )

    assert [section.title for section in sections] == ["Page 3 (1)", "Page 3 (2)"]
    assert [section.kind for section in sections] == ["other", "other"]
    assert sections[0].text == ("First alpha beta gamma.\n\nSecond delta epsilon zeta.")
    assert sections[1].text == "Third eta theta iota."


def test_single_paragraph_window_title_has_no_suffix() -> None:
    sections = markdown_pages_to_sections(
        [OcrPageMarkdown(page=2, markdown="Just one short paragraph.")]
    )

    assert len(sections) == 1
    assert sections[0].title == "Page 2"
    assert sections[0].kind == "other"


@pytest.mark.parametrize("window", [0, -1])
def test_paragraph_window_must_be_positive(window: int) -> None:
    with pytest.raises(ValueError, match="positive integer"):
        markdown_pages_to_sections([], paragraph_window_tokens=window)
