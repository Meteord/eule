import pytest

from app.graph.papers import (
    normalize_arxiv_id,
    normalize_doi,
    normalize_openalex_id,
    normalize_zotero_key,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("10.1000/ABC", "10.1000/abc"),
        ("  10.1000/AbC  ", "10.1000/abc"),
        ("https://doi.org/10.1000/ABC", "10.1000/abc"),
        ("http://doi.org/10.1000/ABC", "10.1000/abc"),
        ("https://dx.doi.org/10.1000/ABC", "10.1000/abc"),
        ("http://dx.doi.org/10.1000/ABC", "10.1000/abc"),
        ("doi:10.1000/ABC", "10.1000/abc"),
        ("DOI: 10.1000/AbC", "10.1000/abc"),
        ("", None),
        ("   ", None),
        (None, None),
    ],
)
def test_normalize_doi(raw: str | None, expected: str | None) -> None:
    assert normalize_doi(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2101.00001", "2101.00001"),
        ("arXiv:2101.00001", "2101.00001"),
        ("ARXIV:2101.00001v2", "2101.00001"),
        ("https://arxiv.org/abs/2101.00001", "2101.00001"),
        ("http://arxiv.org/abs/2101.00001v3", "2101.00001"),
        ("https://export.arxiv.org/abs/2101.00001", "2101.00001"),
        ("https://arxiv.org/abs/2101.00001.pdf", "2101.00001"),
        ("  2101.00001v1  ", "2101.00001"),
        ("", None),
        (None, None),
    ],
)
def test_normalize_arxiv_id(raw: str | None, expected: str | None) -> None:
    assert normalize_arxiv_id(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://openalex.org/W2741809807", "W2741809807"),
        ("http://openalex.org/w2741809807", "W2741809807"),
        ("openalex: W2741809807", "W2741809807"),
        ("w2741809807", "W2741809807"),
        ("  W2741809807  ", "W2741809807"),
        ("", None),
        (None, None),
    ],
)
def test_normalize_openalex_id(raw: str | None, expected: str | None) -> None:
    assert normalize_openalex_id(raw) == expected


def test_normalize_zotero_key_trims_and_rejects_empty() -> None:
    assert normalize_zotero_key("  ABC12345 ") == "ABC12345"
    assert normalize_zotero_key("") is None
    assert normalize_zotero_key(None) is None
