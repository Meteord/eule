"""Load and validate the versioned retrieval evaluation corpus and queries.

The corpus is plain JSON so it is reviewable and diffable in git. Expected
results in ``queries.json`` reference stable corpus keys (paper, section,
figure, note and category keys) rather than seeded graph UUIDs; the runner
resolves those keys after seeding the corpus (see ``evals.runner``).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.graph.notes import NOTE_KINDS
from app.graph.structure import SECTION_KINDS
from app.search.models import SEARCH_TYPES, SearchFilters, SearchType
from evals.metrics import RelevanceTarget, TargetIdentity

QUERY_FILTER_FIELDS = frozenset(
    {"category", "year_from", "year_to", "author", "paper", "section_kind"}
)


class CorpusValidationError(ValueError):
    """Raised when the corpus or query file is malformed or has dangling keys."""


@dataclass(frozen=True, slots=True)
class CategorySpec:
    key: str
    name: str
    description: str | None
    parent: str | None


@dataclass(frozen=True, slots=True)
class SectionSpec:
    key: str
    kind: str
    title: str
    text: str


@dataclass(frozen=True, slots=True)
class FigureSpec:
    key: str
    label: str | None
    caption: str | None
    ocr_text: str | None
    page: int | None
    image_path: Path


@dataclass(frozen=True, slots=True)
class PaperSpec:
    key: str
    title: str
    abstract: str | None
    year: int | None
    venue: str | None
    arxiv_id: str | None
    doi: str | None
    categories: tuple[str, ...]
    authors: tuple[str, ...]
    sections: tuple[SectionSpec, ...]
    figures: tuple[FigureSpec, ...]


@dataclass(frozen=True, slots=True)
class NoteParentSpec:
    type: str
    key: str | None


@dataclass(frozen=True, slots=True)
class NoteSpec:
    key: str
    kind: str
    title: str
    body: str
    paper: str
    parent: NoteParentSpec
    categories: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Corpus:
    version: str
    name: str
    description: str | None
    papers: tuple[PaperSpec, ...]
    categories: tuple[CategorySpec, ...]
    notes: tuple[NoteSpec, ...]
    source_path: Path

    def paper_map(self) -> dict[str, PaperSpec]:
        return {paper.key: paper for paper in self.papers}

    def category_map(self) -> dict[str, CategorySpec]:
        return {category.key: category for category in self.categories}

    def note_map(self) -> dict[str, NoteSpec]:
        return {note.key: note for note in self.notes}

    def figure_map(self) -> dict[str, tuple[PaperSpec, FigureSpec]]:
        return {figure.key: (paper, figure) for paper in self.papers for figure in paper.figures}


@dataclass(frozen=True, slots=True)
class QueryFiltersSpec:
    category: str | None = None
    year_from: int | None = None
    year_to: int | None = None
    author: str | None = None
    paper: str | None = None
    section_kind: str | None = None


@dataclass(frozen=True, slots=True)
class ExpectedSpec:
    paper: str | None = None
    section: str | None = None
    figure: str | None = None
    note: str | None = None
    relevance: int = 1


@dataclass(frozen=True, slots=True)
class QuerySpec:
    id: str
    query: str
    result_type: SearchType
    category: str
    requires_visual: bool
    filters: QueryFiltersSpec
    expected: tuple[ExpectedSpec, ...]


@dataclass(frozen=True, slots=True)
class QuerySet:
    version: str
    queries: tuple[QuerySpec, ...]
    source_path: Path


@dataclass(frozen=True, slots=True)
class CorpusIds:
    """Resolved graph UUIDs for the seeded corpus, keyed by corpus keys."""

    papers: Mapping[str, str]
    sections: Mapping[tuple[str, str], str]
    figures: Mapping[str, tuple[str, str]]
    notes: Mapping[str, str]
    categories: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class ResolvedQuery:
    spec: QuerySpec
    filters: SearchFilters
    targets: tuple[RelevanceTarget, ...]


def _text(value: Any, field: str, *, required: bool = True) -> str | None:
    if value is None:
        if required:
            raise CorpusValidationError(f"{field} is required")
        return None
    if not isinstance(value, str):
        raise CorpusValidationError(f"{field} must be a string")
    cleaned = value.strip()
    if not cleaned:
        if required:
            raise CorpusValidationError(f"{field} must not be blank")
        return None
    return cleaned


def _positive_int(value: Any, field: str, *, required: bool = True) -> int | None:
    if value is None:
        if required:
            raise CorpusValidationError(f"{field} is required")
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise CorpusValidationError(f"{field} must be a positive integer")
    return value


def _string_list(value: Any, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise CorpusValidationError(f"{field} must be a list")
    items: list[str] = []
    for index, item in enumerate(value):
        cleaned = _text(item, f"{field}[{index}]")
        assert cleaned is not None
        if cleaned not in items:
            items.append(cleaned)
    return tuple(items)


def _require_object(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CorpusValidationError(f"{field} must be a JSON object")
    return value


def _parse_category(raw: Any, index: int) -> CategorySpec:
    path = f"categories[{index}]"
    data = _require_object(raw, path)
    key = _text(data.get("key"), f"{path}.key")
    name = _text(data.get("name"), f"{path}.name")
    assert key is not None and name is not None
    return CategorySpec(
        key=key,
        name=name,
        description=_text(data.get("description"), f"{path}.description", required=False),
        parent=_text(data.get("parent"), f"{path}.parent", required=False),
    )


def _parse_figure(raw: Any, path: str, corpus_dir: Path) -> FigureSpec:
    data = _require_object(raw, path)
    key = _text(data.get("key"), f"{path}.key")
    assert key is not None
    image = _text(data.get("image"), f"{path}.image")
    assert image is not None
    image_path = (corpus_dir / image).resolve()
    if not image_path.is_file():
        raise CorpusValidationError(f"{path}.image does not exist: {image_path}")
    label = _text(data.get("label"), f"{path}.label", required=False)
    return FigureSpec(
        key=key,
        label=label,
        caption=_text(data.get("caption"), f"{path}.caption", required=False),
        ocr_text=_text(data.get("ocr_text"), f"{path}.ocr_text", required=False) or None,
        page=_positive_int(data.get("page"), f"{path}.page", required=False),
        image_path=image_path,
    )


def _parse_section(raw: Any, path: str) -> SectionSpec:
    data = _require_object(raw, path)
    key = _text(data.get("key"), f"{path}.key")
    kind = _text(data.get("kind"), f"{path}.kind")
    title = _text(data.get("title"), f"{path}.title")
    text = _text(data.get("text"), f"{path}.text")
    assert key is not None and kind is not None and title is not None and text is not None
    if kind not in SECTION_KINDS:
        raise CorpusValidationError(
            f"{path}.kind must be one of {', '.join(SECTION_KINDS)}: {kind!r}"
        )
    return SectionSpec(key=key, kind=kind, title=title, text=text)


def _parse_paper(
    raw: Any,
    index: int,
    *,
    category_keys: set[str],
    corpus_dir: Path,
) -> PaperSpec:
    path = f"papers[{index}]"
    data = _require_object(raw, path)
    key = _text(data.get("key"), f"{path}.key")
    title = _text(data.get("title"), f"{path}.title")
    assert key is not None and title is not None
    categories = _string_list(data.get("categories"), f"{path}.categories")
    for category in categories:
        if category not in category_keys:
            raise CorpusValidationError(f"{path}.categories references unknown {category!r}")
    raw_sections = data.get("sections")
    if not isinstance(raw_sections, list) or not raw_sections:
        raise CorpusValidationError(f"{path}.sections must be a non-empty list")
    sections = tuple(
        _parse_section(section, f"{path}.sections[{section_index}]")
        for section_index, section in enumerate(raw_sections)
    )
    section_keys = [section.key for section in sections]
    if len(set(section_keys)) != len(section_keys):
        raise CorpusValidationError(f"{path}.sections has duplicate keys")
    raw_figures = data.get("figures")
    if raw_figures is None:
        raw_figures = []
    if not isinstance(raw_figures, list):
        raise CorpusValidationError(f"{path}.figures must be a list")
    figures = tuple(
        _parse_figure(figure, f"{path}.figures[{figure_index}]", corpus_dir)
        for figure_index, figure in enumerate(raw_figures)
    )
    figure_keys = [figure.key for figure in figures]
    if len(set(figure_keys)) != len(figure_keys):
        raise CorpusValidationError(f"{path}.figures has duplicate keys")
    return PaperSpec(
        key=key,
        title=title,
        abstract=_text(data.get("abstract"), f"{path}.abstract", required=False),
        year=_positive_int(data.get("year"), f"{path}.year", required=False),
        venue=_text(data.get("venue"), f"{path}.venue", required=False),
        arxiv_id=_text(data.get("arxiv_id"), f"{path}.arxiv_id", required=False),
        doi=_text(data.get("doi"), f"{path}.doi", required=False),
        categories=categories,
        authors=_string_list(data.get("authors"), f"{path}.authors"),
        sections=sections,
        figures=figures,
    )


def _parse_note(
    raw: Any,
    index: int,
    *,
    papers: Mapping[str, PaperSpec],
    category_keys: set[str],
) -> NoteSpec:
    path = f"notes[{index}]"
    data = _require_object(raw, path)
    key = _text(data.get("key"), f"{path}.key")
    kind = _text(data.get("kind"), f"{path}.kind")
    title = _text(data.get("title"), f"{path}.title")
    body = _text(data.get("body"), f"{path}.body")
    paper_key = _text(data.get("paper"), f"{path}.paper")
    assert key is not None and kind is not None and title is not None and body is not None
    assert paper_key is not None
    if kind not in NOTE_KINDS:
        raise CorpusValidationError(f"{path}.kind must be one of {', '.join(NOTE_KINDS)}")
    paper = papers.get(paper_key)
    if paper is None:
        raise CorpusValidationError(f"{path}.paper references unknown paper {paper_key!r}")
    raw_parent = _require_object(data.get("parent"), f"{path}.parent")
    parent_type = _text(raw_parent.get("type"), f"{path}.parent.type")
    assert parent_type is not None
    if parent_type not in ("paper", "section", "figure"):
        raise CorpusValidationError(
            f"{path}.parent.type must be paper, section or figure: {parent_type!r}"
        )
    parent_key = _text(raw_parent.get("key"), f"{path}.parent.key", required=False)
    if parent_type == "paper":
        if parent_key is not None and parent_key != paper_key:
            raise CorpusValidationError(f"{path}.parent.key must match the note paper")
    elif parent_type == "section":
        if parent_key is None or parent_key not in {section.key for section in paper.sections}:
            raise CorpusValidationError(f"{path}.parent references unknown section {parent_key!r}")
    elif parent_key is None or parent_key not in {figure.key for figure in paper.figures}:
        raise CorpusValidationError(f"{path}.parent references unknown figure {parent_key!r}")
    categories = _string_list(data.get("categories"), f"{path}.categories")
    for category in categories:
        if category not in category_keys:
            raise CorpusValidationError(f"{path}.categories references unknown {category!r}")
    return NoteSpec(
        key=key,
        kind=kind,
        title=title,
        body=body,
        paper=paper_key,
        parent=NoteParentSpec(type=parent_type, key=parent_key),
        categories=categories,
    )


def _validate_category_tree(categories: Mapping[str, CategorySpec]) -> None:
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(key: str) -> None:
        if key in visited:
            return
        if key in visiting:
            raise CorpusValidationError(f"category hierarchy cycle at {key!r}")
        visiting.add(key)
        category = categories[key]
        if category.parent is not None:
            if category.parent not in categories:
                raise CorpusValidationError(
                    f"category {key!r} references unknown parent {category.parent!r}"
                )
            visit(category.parent)
        visiting.remove(key)
        visited.add(key)

    for key in categories:
        visit(key)


def load_corpus(path: str | Path) -> Corpus:
    source_path = Path(path)
    try:
        raw = json.loads(source_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CorpusValidationError(f"Corpus file not found: {source_path}") from exc
    except json.JSONDecodeError as exc:
        raise CorpusValidationError(f"Corpus file is not valid JSON: {exc}") from exc
    data = _require_object(raw, "corpus")
    version = _text(data.get("version"), "version")
    name = _text(data.get("name"), "name")
    assert version is not None and name is not None
    corpus_dir = source_path.parent

    raw_categories = data.get("categories", [])
    if not isinstance(raw_categories, list):
        raise CorpusValidationError("categories must be a list")
    categories = tuple(_parse_category(item, index) for index, item in enumerate(raw_categories))
    category_map: dict[str, CategorySpec] = {}
    for category in categories:
        if category.key in category_map:
            raise CorpusValidationError(f"duplicate category key {category.key!r}")
        category_map[category.key] = category
    _validate_category_tree(category_map)

    raw_papers = data.get("papers")
    if not isinstance(raw_papers, list) or not raw_papers:
        raise CorpusValidationError("papers must be a non-empty list")
    papers = tuple(
        _parse_paper(item, index, category_keys=set(category_map), corpus_dir=corpus_dir)
        for index, item in enumerate(raw_papers)
    )
    paper_map: dict[str, PaperSpec] = {}
    figure_keys: set[str] = set()
    for paper in papers:
        if paper.key in paper_map:
            raise CorpusValidationError(f"duplicate paper key {paper.key!r}")
        paper_map[paper.key] = paper
        for figure in paper.figures:
            if figure.key in figure_keys:
                raise CorpusValidationError(f"duplicate figure key {figure.key!r}")
            figure_keys.add(figure.key)

    raw_notes = data.get("notes", [])
    if not isinstance(raw_notes, list):
        raise CorpusValidationError("notes must be a list")
    notes = tuple(
        _parse_note(item, index, papers=paper_map, category_keys=set(category_map))
        for index, item in enumerate(raw_notes)
    )
    note_keys: set[str] = set()
    for note in notes:
        if note.key in note_keys:
            raise CorpusValidationError(f"duplicate note key {note.key!r}")
        note_keys.add(note.key)

    return Corpus(
        version=version,
        name=name,
        description=_text(data.get("description"), "description", required=False),
        papers=papers,
        categories=categories,
        notes=notes,
        source_path=source_path,
    )


def _parse_filter(
    raw: Any,
    path: str,
    *,
    corpus: Corpus | None,
) -> QueryFiltersSpec:
    if raw is None:
        return QueryFiltersSpec()
    data = _require_object(raw, path)
    unknown = sorted(str(key) for key in data if key not in QUERY_FILTER_FIELDS)
    if unknown:
        raise CorpusValidationError(f"{path} has unknown fields: {', '.join(unknown)}")
    category = _text(data.get("category"), f"{path}.category", required=False)
    paper = _text(data.get("paper"), f"{path}.paper", required=False)
    author = _text(data.get("author"), f"{path}.author", required=False)
    section_kind = _text(data.get("section_kind"), f"{path}.section_kind", required=False)
    year_from = _positive_int(data.get("year_from"), f"{path}.year_from", required=False)
    year_to = _positive_int(data.get("year_to"), f"{path}.year_to", required=False)
    if year_from is not None and year_to is not None and year_from > year_to:
        raise CorpusValidationError(f"{path}.year_from must be <= year_to")
    if section_kind is not None and section_kind not in SECTION_KINDS:
        raise CorpusValidationError(
            f"{path}.section_kind must be one of {', '.join(SECTION_KINDS)}"
        )
    if corpus is not None:
        if category is not None and category not in corpus.category_map():
            raise CorpusValidationError(f"{path}.category references unknown {category!r}")
        if paper is not None and paper not in corpus.paper_map():
            raise CorpusValidationError(f"{path}.paper references unknown {paper!r}")
    return QueryFiltersSpec(
        category=category,
        year_from=year_from,
        year_to=year_to,
        author=author,
        paper=paper,
        section_kind=section_kind,
    )


def _parse_expected(
    raw: Any,
    *,
    path: str,
    result_type: SearchType,
    corpus: Corpus | None,
) -> ExpectedSpec:
    data = _require_object(raw, path)
    relevance_raw = data.get("relevance", 1)
    if isinstance(relevance_raw, bool) or not isinstance(relevance_raw, int) or relevance_raw < 1:
        raise CorpusValidationError(f"{path}.relevance must be a positive integer")
    if result_type == "paper":
        allowed = {"paper", "section", "relevance"}
        unknown = sorted(str(key) for key in data if key not in allowed)
        if unknown:
            raise CorpusValidationError(f"{path} has unknown fields: {', '.join(unknown)}")
        paper_key = _text(data.get("paper"), f"{path}.paper")
        section_key = _text(data.get("section"), f"{path}.section", required=False)
        assert paper_key is not None
        if corpus is not None:
            paper = corpus.paper_map().get(paper_key)
            if paper is None:
                raise CorpusValidationError(f"{path}.paper references unknown {paper_key!r}")
            if section_key is not None and section_key not in {
                section.key for section in paper.sections
            }:
                raise CorpusValidationError(
                    f"{path}.section references unknown section {section_key!r}"
                )
        return ExpectedSpec(
            paper=paper_key,
            section=section_key,
            relevance=relevance_raw,
        )
    if result_type == "note":
        allowed = {"note", "relevance"}
        unknown = sorted(str(key) for key in data if key not in allowed)
        if unknown:
            raise CorpusValidationError(f"{path} has unknown fields: {', '.join(unknown)}")
        note_key = _text(data.get("note"), f"{path}.note")
        assert note_key is not None
        if corpus is not None and note_key not in corpus.note_map():
            raise CorpusValidationError(f"{path}.note references unknown {note_key!r}")
        return ExpectedSpec(note=note_key, relevance=relevance_raw)
    allowed = {"figure", "paper", "relevance"}
    unknown = sorted(str(key) for key in data if key not in allowed)
    if unknown:
        raise CorpusValidationError(f"{path} has unknown fields: {', '.join(unknown)}")
    figure_key = _text(data.get("figure"), f"{path}.figure")
    paper_key = _text(data.get("paper"), f"{path}.paper", required=False)
    assert figure_key is not None
    if corpus is not None:
        figure_entry = corpus.figure_map().get(figure_key)
        if figure_entry is None:
            raise CorpusValidationError(f"{path}.figure references unknown {figure_key!r}")
        if paper_key is not None and figure_entry[0].key != paper_key:
            raise CorpusValidationError(
                f"{path}.paper {paper_key!r} does not match figure owner {figure_entry[0].key!r}"
            )
    return ExpectedSpec(figure=figure_key, paper=paper_key, relevance=relevance_raw)


def _parse_query(raw: Any, index: int, *, corpus: Corpus | None) -> QuerySpec:
    path = f"queries[{index}]"
    data = _require_object(raw, path)
    query_id = _text(data.get("id"), f"{path}.id")
    query_text = _text(data.get("query"), f"{path}.query")
    result_type = _text(data.get("result_type"), f"{path}.result_type")
    assert query_id is not None and query_text is not None and result_type is not None
    if result_type not in SEARCH_TYPES:
        raise CorpusValidationError(
            f"{path}.result_type must be one of {', '.join(SEARCH_TYPES)}: {result_type!r}"
        )
    typed_result_type = result_type
    category = _text(data.get("category"), f"{path}.category") or "general"
    requires_visual = data.get("requires_visual", False)
    if not isinstance(requires_visual, bool):
        raise CorpusValidationError(f"{path}.requires_visual must be a boolean")
    if requires_visual and typed_result_type != "figure":
        raise CorpusValidationError(f"{path}.requires_visual only applies to figure queries")
    filters = _parse_filter(data.get("filters"), f"{path}.filters", corpus=corpus)
    raw_expected = data.get("expected")
    if not isinstance(raw_expected, list) or not raw_expected:
        raise CorpusValidationError(f"{path}.expected must be a non-empty list")
    expected = tuple(
        _parse_expected(
            item,
            path=f"{path}.expected[{expected_index}]",
            result_type=typed_result_type,
            corpus=corpus,
        )
        for expected_index, item in enumerate(raw_expected)
    )
    return QuerySpec(
        id=query_id,
        query=query_text,
        result_type=typed_result_type,
        category=category,
        requires_visual=requires_visual,
        filters=filters,
        expected=expected,
    )


def load_queries(path: str | Path, *, corpus: Corpus | None = None) -> QuerySet:
    source_path = Path(path)
    try:
        raw = json.loads(source_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CorpusValidationError(f"Query file not found: {source_path}") from exc
    except json.JSONDecodeError as exc:
        raise CorpusValidationError(f"Query file is not valid JSON: {exc}") from exc
    data = _require_object(raw, "queries")
    version = _text(data.get("version"), "version")
    assert version is not None
    raw_queries = data.get("queries")
    if not isinstance(raw_queries, list) or not raw_queries:
        raise CorpusValidationError("queries must be a non-empty list")
    queries = tuple(
        _parse_query(item, index, corpus=corpus) for index, item in enumerate(raw_queries)
    )
    seen: set[str] = set()
    for query in queries:
        if query.id in seen:
            raise CorpusValidationError(f"duplicate query id {query.id!r}")
        seen.add(query.id)
    return QuerySet(version=version, queries=queries, source_path=source_path)


def resolve_queries(
    query_set: QuerySet,
    corpus: Corpus,
    ids: CorpusIds,
) -> tuple[ResolvedQuery, ...]:
    """Translate corpus-key expectations and filters into graph UUIDs."""

    category_specs = corpus.category_map()
    figure_specs = corpus.figure_map()
    resolved: list[ResolvedQuery] = []
    for query in query_set.queries:
        filters = query.filters
        category_id: str | None = None
        if filters.category is not None:
            if filters.category not in category_specs:
                raise CorpusValidationError(
                    f"query {query.id!r} references unknown category {filters.category!r}"
                )
            category_id = ids.categories.get(filters.category)
            if category_id is None:
                raise CorpusValidationError(
                    f"query {query.id!r} category {filters.category!r} was not seeded"
                )
        paper_id: str | None = None
        if filters.paper is not None:
            paper_id = ids.papers.get(filters.paper)
            if paper_id is None:
                raise CorpusValidationError(
                    f"query {query.id!r} paper filter {filters.paper!r} was not seeded"
                )
        targets: list[RelevanceTarget] = []
        for expected in query.expected:
            if query.result_type == "paper":
                assert expected.paper is not None
                expected_paper_id = ids.papers.get(expected.paper)
                if expected_paper_id is None:
                    raise CorpusValidationError(
                        f"query {query.id!r} expected paper {expected.paper!r} was not seeded"
                    )
                section_id: str | None = None
                if expected.section is not None:
                    section_id = ids.sections.get((expected.paper, expected.section))
                    if section_id is None:
                        raise CorpusValidationError(
                            f"query {query.id!r} expected section "
                            f"{expected.paper!r}/{expected.section!r} was not seeded"
                        )
                targets.append(
                    RelevanceTarget(
                        identity=TargetIdentity(
                            result_type="paper",
                            id=expected_paper_id,
                            section_id=section_id,
                        ),
                        relevance=expected.relevance,
                    )
                )
            elif query.result_type == "note":
                assert expected.note is not None
                note_id = ids.notes.get(expected.note)
                if note_id is None:
                    raise CorpusValidationError(
                        f"query {query.id!r} expected note {expected.note!r} was not seeded"
                    )
                targets.append(
                    RelevanceTarget(
                        identity=TargetIdentity(result_type="note", id=note_id),
                        relevance=expected.relevance,
                    )
                )
            else:
                assert expected.figure is not None
                figure_entry = ids.figures.get(expected.figure)
                if figure_entry is None:
                    raise CorpusValidationError(
                        f"query {query.id!r} expected figure {expected.figure!r} was not seeded"
                    )
                _figure_paper_id, figure_id = figure_entry
                if expected.paper is not None:
                    figure_spec = figure_specs[expected.figure]
                    if figure_spec[0].key != expected.paper:
                        raise CorpusValidationError(
                            f"query {query.id!r} expected paper does not own figure"
                        )
                targets.append(
                    RelevanceTarget(
                        identity=TargetIdentity(result_type="figure", id=figure_id),
                        relevance=expected.relevance,
                    )
                )
        resolved.append(
            ResolvedQuery(
                spec=query,
                filters=SearchFilters(
                    category=category_id,
                    year_from=filters.year_from,
                    year_to=filters.year_to,
                    author=filters.author,
                    paper_id=paper_id,
                    section_kind=filters.section_kind,
                ),
                targets=tuple(targets),
            )
        )
    return tuple(resolved)
