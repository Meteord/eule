"""Seed and embed the evaluation corpus into Neo4j through existing services.

The runner does not need GROBID, PDF parsing or paper downloads: the corpus
contains hand-curated metadata, section excerpts and figure crop files. Sections
are chunked with the current ``EULE_CHUNK_*`` settings through the real
chunking stage, figures are stored through the real ``BlobStore``, vectors are
written through ``EmbeddingService`` and notes/categories go through their
repositories, so the seeded graph exercises the same search path as production
ingestion.
"""

from __future__ import annotations

from typing import cast

from app.graph.categories import CategoriesRepository, CategoryCreateInput
from app.graph.driver import GraphClient
from app.graph.evals import EVAL_CORPUS_FIELD, EvalGraphRepository
from app.graph.notes import (
    NoteCreateInput,
    NoteKind,
    NoteParent,
    NotesRepository,
    ParentType,
)
from app.graph.papers import PaperConflictError, PapersRepository, PaperStubInput, PaperUpsertInput
from app.graph.schema import LOCAL_USER_ID
from app.graph.structure import (
    AuthorInput,
    FigureInput,
    PaperStructure,
    PaperStructureRepository,
    SectionInput,
    SectionKind,
)
from app.search.service import EmbeddingService
from app.storage.blobs import BlobStore
from evals.corpus import Corpus, CorpusIds, CorpusValidationError


class EvaluationIsolationError(RuntimeError):
    """Raised when a corpus identifier belongs to a non-evaluation paper."""


def _check_identifier_isolation(
    *,
    papers_repo: PapersRepository,
    corpus: Corpus,
) -> None:
    references = [PaperStubInput(doi=paper.doi, arxiv_id=paper.arxiv_id) for paper in corpus.papers]
    try:
        matches = papers_repo.find_references(references)
    except PaperConflictError as exc:
        raise EvaluationIsolationError(
            f"Evaluation corpus identifiers conflict with existing papers: {exc}. "
            "Run the evaluation against a dedicated Neo4j database/stack, not your research graph."
        ) from exc
    conflicts: list[str] = []
    for paper, match in zip(corpus.papers, matches, strict=True):
        if match is not None:
            conflicts.append(f"{paper.key} -> existing paper {match.id} ({match.title!r})")
    if conflicts:
        raise EvaluationIsolationError(
            "Evaluation corpus identifiers belong to existing non-evaluation papers: "
            + "; ".join(conflicts)
            + ". Run the evaluation against a dedicated Neo4j database/stack, "
            "not your research graph."
        )


def _seed_categories(
    *,
    categories_repo: CategoriesRepository,
    corpus: Corpus,
    category_ids: dict[str, str],
) -> None:
    pending = list(corpus.categories)
    while pending:
        progress = False
        existing = categories_repo.list_all()
        for category in list(pending):
            if category.parent is not None and category.parent not in category_ids:
                continue
            parent_id = category_ids.get(category.parent) if category.parent is not None else None
            record = next(
                (
                    item
                    for item in existing
                    if item.name == category.name and item.parent_id == parent_id
                ),
                None,
            )
            if record is None:
                record = categories_repo.create(
                    CategoryCreateInput(
                        name=category.name,
                        description=category.description,
                        parent_id=parent_id,
                    )
                )
            category_ids[category.key] = record.id
            pending.remove(category)
            progress = True
        if not progress:
            raise CorpusValidationError("category hierarchy contains a cycle")


def seed_corpus(
    *,
    corpus: Corpus,
    client: GraphClient,
    blob_store: BlobStore,
    embedding_service: EmbeddingService,
    chunk_target_tokens: int,
    chunk_overlap_tokens: int,
) -> CorpusIds:
    """Purge the marked corpus from the graph, seed it and compute vectors."""

    from app.ingest.structure.chunking import ChunkingConfig, chunk_section_text

    chunking = ChunkingConfig(
        target_tokens=chunk_target_tokens,
        overlap_tokens=chunk_overlap_tokens,
    )
    papers_repo = PapersRepository(client)
    structure_repo = PaperStructureRepository(client)
    categories_repo = CategoriesRepository(client)
    notes_repo = NotesRepository(client)
    eval_repo = EvalGraphRepository(client)

    eval_repo.purge_corpus(corpus.name)
    _check_identifier_isolation(papers_repo=papers_repo, corpus=corpus)

    category_ids: dict[str, str] = {}
    _seed_categories(categories_repo=categories_repo, corpus=corpus, category_ids=category_ids)

    paper_ids: dict[str, str] = {}
    section_ids: dict[tuple[str, str], str] = {}
    figure_ids: dict[str, tuple[str, str]] = {}

    for paper_spec in corpus.papers:
        figures: list[FigureInput] = []
        for order, figure in enumerate(paper_spec.figures):
            image_bytes = figure.image_path.read_bytes()
            image_blob = blob_store.put_bytes(image_bytes)
            figures.append(
                FigureInput(
                    order=order,
                    label=figure.label,
                    caption=figure.caption,
                    ocr_text=figure.ocr_text,
                    page=figure.page,
                    image_blob=image_blob,
                )
            )
        sections: list[SectionInput] = []
        for order, section in enumerate(paper_spec.sections):
            chunks = chunk_section_text(section.text, config=chunking)
            if not chunks:
                raise CorpusValidationError(
                    f"paper {paper_spec.key!r} section {section.key!r} produced no chunks"
                )
            sections.append(
                SectionInput(
                    kind=cast(SectionKind, section.kind),
                    title=section.title,
                    order=order,
                    chunks=chunks,
                )
            )
        upsert = papers_repo.upsert(
            PaperUpsertInput(
                title=paper_spec.title,
                abstract=paper_spec.abstract,
                year=paper_spec.year,
                venue=paper_spec.venue,
                doi=paper_spec.doi,
                arxiv_id=paper_spec.arxiv_id,
                external_ids={
                    EVAL_CORPUS_FIELD: corpus.name,
                    "eval_key": paper_spec.key,
                },
                status="ready",
                source="eval",
            )
        )
        paper_id = upsert.paper.id
        paper_ids[paper_spec.key] = paper_id
        structure_repo.replace_paper_structure(
            paper_id,
            PaperStructure(
                authors=tuple(AuthorInput(name=name) for name in paper_spec.authors),
                sections=tuple(sections),
                figures=tuple(figures),
            ),
        )
        artifacts = eval_repo.artifact_ids(paper_id)
        for order, section in enumerate(paper_spec.sections):
            section_id = artifacts.section_ids.get(order)
            if section_id is None:
                raise RuntimeError(
                    f"Seeded section order {order} missing for paper {paper_spec.key!r}"
                )
            section_ids[(paper_spec.key, section.key)] = section_id
        for order, figure in enumerate(paper_spec.figures):
            figure_id = artifacts.figure_ids.get(order)
            if figure_id is None:
                raise RuntimeError(
                    f"Seeded figure order {order} missing for paper {paper_spec.key!r}"
                )
            figure_ids[figure.key] = (paper_id, figure_id)
        for category_key in paper_spec.categories:
            categories_repo.add_membership("paper", paper_id, category_ids[category_key])

    note_ids: dict[str, str] = {}
    for note_spec in corpus.notes:
        paper_id = paper_ids[note_spec.paper]
        if note_spec.parent.type == "paper":
            parent_id = paper_id
        elif note_spec.parent.type == "section":
            assert note_spec.parent.key is not None
            parent_id = section_ids[(note_spec.paper, note_spec.parent.key)]
        else:
            assert note_spec.parent.key is not None
            parent_id = figure_ids[note_spec.parent.key][1]
        record = notes_repo.create(
            NoteCreateInput(
                kind=cast(NoteKind, note_spec.kind),
                title=note_spec.title,
                body=note_spec.body,
                parent=NoteParent(
                    type=cast(ParentType, note_spec.parent.type),
                    id=parent_id,
                ),
            ),
            user_id=LOCAL_USER_ID,
        )
        note_ids[note_spec.key] = record.id
        for category_key in note_spec.categories:
            categories_repo.add_membership("note", record.id, category_ids[category_key])

    for space in embedding_service.registry:
        embedding_service.embed_space(space.name)
    eval_repo.await_indexes()

    return CorpusIds(
        papers=paper_ids,
        sections=section_ids,
        figures=figure_ids,
        notes=note_ids,
        categories=category_ids,
    )
