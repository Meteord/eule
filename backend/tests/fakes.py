"""Test doubles for graph access."""

import builtins
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, TypeVar

from app.graph.categories import (
    CategoryCreateInput,
    CategoryHasChildrenError,
    CategoryHierarchyCycleError,
    CategoryRecord,
    CategoryTargetNotFoundError,
    CategoryTreeNode,
    CategoryUpdateInput,
    CategoryValidationError,
    MemberTargetType,
)
from app.graph.notes import DEFAULT_PAGE_SIZE as DEFAULT_NOTE_PAGE_SIZE
from app.graph.notes import MAX_PAGE_SIZE as MAX_NOTE_PAGE_SIZE
from app.graph.notes import (
    NoteCreateInput,
    NoteHasChildrenError,
    NoteKind,
    NoteLink,
    NotePage,
    NoteParent,
    NoteRecord,
    NoteUpdateInput,
)
from app.graph.papers import (
    DEFAULT_PAGE_SIZE,
    EDITABLE_FIELDS,
    IDENTIFIER_FIELDS,
    MAX_PAGE_SIZE,
    AuthorRecord,
    EditableField,
    InvalidManualFieldError,
    PaperConflictError,
    PaperIdentityConflictError,
    PaperPage,
    PaperRecord,
    PaperStatus,
    PaperStubInput,
    PaperUpsertInput,
    PaperUpsertResult,
    PendingSource,
    normalize_arxiv_id,
    normalize_doi,
    normalize_openalex_id,
    normalize_pending_source,
    normalize_zotero_key,
)
from app.graph.ratings import (
    RatingRecord,
    RatingTarget,
    RatingTargetNotFoundError,
    RatingValidationError,
)
from app.graph.schema import SHOW_CONSTRAINTS_QUERY, SHOW_INDEXES_QUERY

T = TypeVar("T")


def noop_schema_bootstrap(_client: object) -> None:
    pass


class _FakeTransaction:
    def __init__(self, client: "FakeNeo4jClient", *, write: bool) -> None:
        self._client = client
        self._write = write

    def run(self, statement: str, parameters: Mapping[str, Any] | None = None) -> list[Any]:
        record = (statement, dict(parameters or {}))
        if self._write:
            self._client.writes.append(record)
        else:
            self._client.queries.append(record)
        return []


class FakeNeo4jClient:
    def __init__(
        self,
        *,
        verify_error: Exception | None = None,
        ping_error: Exception | None = None,
    ) -> None:
        self.verify_error = verify_error
        self.ping_error = ping_error
        self.verify_calls = 0
        self.ping_calls = 0
        self.closed = False
        self.queries: list[tuple[str, dict[str, Any]]] = []
        self.writes: list[tuple[str, dict[str, Any]]] = []
        self.schema_statements: list[str] = []

    def verify_connectivity(self) -> None:
        self.verify_calls += 1
        if self.verify_error is not None:
            raise self.verify_error

    def ping(self) -> None:
        self.ping_calls += 1
        if self.ping_error is not None:
            raise self.ping_error

    def query(self, statement: str, parameters: Mapping[str, Any] | None = None) -> list[Any]:
        self.queries.append((statement, dict(parameters or {})))
        return []

    def execute_write(self, statement: str, parameters: Mapping[str, Any] | None = None) -> None:
        self.writes.append((statement, dict(parameters or {})))

    def run_read(self, work: Callable[[_FakeTransaction], T]) -> T:
        return work(_FakeTransaction(self, write=False))

    def run_write(self, work: Callable[[_FakeTransaction], T]) -> T:
        return work(_FakeTransaction(self, write=True))

    def execute_schema(self, statement: str) -> None:
        self.schema_statements.append(statement)

    def close(self) -> None:
        self.closed = True


class FakeSchemaClient(FakeNeo4jClient):
    """Fake that answers schema introspection queries from in-memory rows."""

    def __init__(
        self,
        *,
        constraints: list[dict[str, Any]] | None = None,
        indexes: list[dict[str, Any]] | None = None,
        on_execute_schema: Callable[["FakeSchemaClient", str], None] | None = None,
    ) -> None:
        super().__init__()
        self.constraints = list(constraints or [])
        self.indexes = list(indexes or [])
        self.on_execute_schema = on_execute_schema

    def query(self, statement: str, parameters: Mapping[str, Any] | None = None) -> list[Any]:
        if statement == SHOW_CONSTRAINTS_QUERY:
            return list(self.constraints)
        if statement == SHOW_INDEXES_QUERY:
            return list(self.indexes)
        return super().query(statement, parameters)

    def execute_schema(self, statement: str) -> None:
        super().execute_schema(statement)
        if self.on_execute_schema is not None:
            self.on_execute_schema(self, statement)


def make_author_record(
    *,
    author_id: str = "author-1",
    name: str = "Author",
    orcid: str | None = None,
    openalex_id: str | None = None,
) -> AuthorRecord:
    return AuthorRecord(id=author_id, name=name, orcid=orcid, openalex_id=openalex_id)


def make_paper_record(
    *,
    paper_id: str | None = None,
    title: str | None = None,
    venue: str | None = None,
    year: int | None = None,
    abstract: str | None = None,
    authors: Iterable[AuthorRecord] = (),
    manual_fields: Iterable[EditableField] = (),
    auto_title: str | None = None,
    auto_venue: str | None = None,
    auto_year: int | None = None,
    auto_abstract: str | None = None,
    doi: str | None = None,
    arxiv_id: str | None = None,
    openalex_id: str | None = None,
    zotero_key: str | None = None,
    external_ids: Mapping[str, Any] | None = None,
    status: PaperStatus = "queued",
    source: str | None = None,
    pdf_blob: str | None = None,
    ingest_error: str | None = None,
    created_at: str | None = None,
    updated_at: str | None = None,
    pending_source: PendingSource | None = None,
) -> PaperRecord:
    now = datetime.now(UTC).isoformat()
    manual = tuple(name for name in EDITABLE_FIELDS if name in set(manual_fields))
    return PaperRecord(
        id=paper_id or str(uuid.uuid4()),
        title=title,
        venue=venue,
        year=year,
        abstract=abstract,
        authors=tuple(authors),
        manual_fields=manual,
        auto_title=auto_title,
        auto_venue=auto_venue,
        auto_year=auto_year,
        auto_abstract=auto_abstract,
        doi=doi,
        arxiv_id=arxiv_id,
        openalex_id=openalex_id,
        zotero_key=zotero_key,
        external_ids=dict(external_ids or {}),
        status=status,
        source=source,
        pdf_blob=pdf_blob,
        ingest_error=ingest_error,
        created_at=created_at or now,
        updated_at=updated_at or now,
        pending_source=pending_source,
    )


class FakePapersRepository:
    """In-memory paper repository for API routing and envelope tests."""

    def __init__(
        self,
        papers: Iterable[PaperRecord] = (),
        *,
        category_descendants: Mapping[str, Iterable[str]] | None = None,
    ) -> None:
        self.papers: dict[str, PaperRecord] = {paper.id: paper for paper in papers}
        self.list_calls: list[dict[str, Any]] = []
        self.update_calls: list[tuple[str, dict[str, Any]]] = []
        self.raise_on_get: Exception | None = None
        self.category_ids_by_paper: dict[str, set[str]] = {}
        self.category_descendants: dict[str, set[str]] = {
            category_id: set(ids) for category_id, ids in (category_descendants or {}).items()
        }

    def get(self, paper_id: str) -> PaperRecord | None:
        if self.raise_on_get is not None:
            raise self.raise_on_get
        return self.papers.get(paper_id)

    def set_paper_categories(self, paper_id: str, category_ids: Iterable[str]) -> None:
        self.category_ids_by_paper[paper_id] = set(category_ids)

    def list(
        self,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
        status: PaperStatus | None = None,
        year: int | None = None,
        category: str | None = None,
    ) -> PaperPage:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_PAGE_SIZE:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE_SIZE}")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be non-negative")
        self.list_calls.append(
            {
                "limit": limit,
                "offset": offset,
                "status": status,
                "year": year,
                "category": category,
            }
        )
        allowed_categories: set[str] | None = None
        if category is not None:
            allowed_categories = self.category_descendants.get(category, {category})
        matching = [
            paper
            for paper in self.papers.values()
            if (status is None or paper.status == status)
            and (year is None or paper.year == year)
            and (
                allowed_categories is None
                or bool(self.category_ids_by_paper.get(paper.id, set()) & allowed_categories)
            )
        ]
        matching.sort(key=lambda paper: (paper.created_at, paper.id), reverse=True)
        return PaperPage(
            items=tuple(matching[offset : offset + limit]),
            limit=limit,
            offset=offset,
            total=len(matching),
        )

    @staticmethod
    def _clean_text(value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @staticmethod
    def _clean_year(value: object) -> int | None:
        if isinstance(value, bool) or not isinstance(value, int):
            return None
        return value if value > 0 else None

    def upsert(self, data: PaperUpsertInput) -> PaperUpsertResult:
        if data.status is not None and data.status not in {
            "stub",
            "queued",
            "fetching",
            "parsing",
            "embedding",
            "ready",
            "failed",
        }:
            raise ValueError(f"Unknown paper status: {data.status!r}")
        normalized_values: dict[str, object] = {
            "title": self._clean_text(data.title),
            "venue": self._clean_text(data.venue),
            "year": self._clean_year(data.year),
            "abstract": self._clean_text(data.abstract),
        }
        identifiers: dict[str, str | None] = {
            "doi": normalize_doi(data.doi),
            "arxiv_id": normalize_arxiv_id(data.arxiv_id),
            "openalex_id": normalize_openalex_id(data.openalex_id),
            "zotero_key": normalize_zotero_key(data.zotero_key),
        }
        matches: dict[str, PaperRecord] = {}
        conflicts: dict[str, str] = {}
        for identifier in IDENTIFIER_FIELDS:
            value = identifiers[identifier]
            if value is None:
                continue
            for paper in self.papers.values():
                if getattr(paper, identifier) == value:
                    matches[paper.id] = paper
                    conflicts[f"{identifier}={value}"] = paper.id
        if len(matches) > 1:
            raise PaperConflictError(conflicts)
        now = datetime.now(UTC).isoformat()
        external_ids = dict(data.external_ids or {})
        source = self._clean_text(data.source)
        if not matches:
            paper_id = str(uuid.uuid4())
            record = make_paper_record(
                paper_id=paper_id,
                title=normalized_values["title"],
                venue=normalized_values["venue"],
                year=normalized_values["year"],
                abstract=normalized_values["abstract"],
                auto_title=normalized_values["title"],
                auto_venue=normalized_values["venue"],
                auto_year=normalized_values["year"],
                auto_abstract=normalized_values["abstract"],
                doi=identifiers["doi"],
                arxiv_id=identifiers["arxiv_id"],
                openalex_id=identifiers["openalex_id"],
                zotero_key=identifiers["zotero_key"],
                external_ids=external_ids,
                status=data.status or "queued",
                source=source,
                created_at=now,
                updated_at=now,
            )
            self.papers[paper_id] = record
            return PaperUpsertResult(paper=record, created=True)

        existing = next(iter(matches.values()))
        updates: dict[str, Any] = {}
        for identifier in IDENTIFIER_FIELDS:
            value = identifiers[identifier]
            if value is not None and not getattr(existing, identifier):
                updates[identifier] = value
        manual = set(existing.manual_fields)
        for field_name in EDITABLE_FIELDS:
            value = normalized_values[field_name]
            if value is None:
                continue
            updates[f"auto_{field_name}"] = value
            if field_name not in manual:
                updates[field_name] = value
        if data.status is not None and existing.status == "stub" and data.status != "stub":
            updates["status"] = data.status
        if source is not None and not existing.source:
            updates["source"] = source
        if external_ids:
            merged = dict(existing.external_ids)
            changed = False
            for key, value in external_ids.items():
                if key not in merged and value not in (None, ""):
                    merged[key] = value
                    changed = True
            if changed:
                updates["external_ids"] = merged
        updates["updated_at"] = now
        updated = replace(existing, **updates)
        self.papers[updated.id] = updated
        return PaperUpsertResult(paper=updated, created=False)

    def find_references(
        self, references: Iterable[PaperStubInput]
    ) -> tuple[PaperRecord | None, ...]:
        normalized_references = tuple(references)
        results: list[PaperRecord | None] = []
        for reference in normalized_references:
            identifiers = {
                "doi": normalize_doi(reference.doi),
                "arxiv_id": normalize_arxiv_id(reference.arxiv_id),
                "openalex_id": normalize_openalex_id(reference.openalex_id),
            }
            matches: dict[str, PaperRecord] = {}
            conflicts: dict[str, str] = {}
            for identifier, value in identifiers.items():
                if value is None:
                    continue
                for paper in self.papers.values():
                    if getattr(paper, identifier) == value:
                        matches[paper.id] = paper
                        conflicts[f"{identifier}={value}"] = paper.id
            if len(matches) > 1:
                raise PaperConflictError(conflicts)
            if matches:
                results.append(next(iter(matches.values())))
                continue
            key = reference.reference_key
            found = None
            if key is not None:
                for paper in self.papers.values():
                    if paper.external_ids.get("citation_reference_key") == key:
                        found = paper
                        break
            results.append(found)
        return tuple(results)

    def apply_automatic_metadata(self, paper_id: str, data: PaperUpsertInput) -> PaperRecord | None:
        existing = self.papers.get(paper_id)
        if existing is None:
            return None
        identifiers: dict[str, str | None] = {
            "doi": normalize_doi(data.doi),
            "arxiv_id": normalize_arxiv_id(data.arxiv_id),
            "openalex_id": normalize_openalex_id(data.openalex_id),
            "zotero_key": normalize_zotero_key(data.zotero_key),
        }
        conflicts: dict[str, str] = {}
        for identifier, value in identifiers.items():
            if value is None:
                continue
            for paper in self.papers.values():
                if paper.id != paper_id and getattr(paper, identifier) == value:
                    conflicts[f"{identifier}={value}"] = paper.id
        if conflicts:
            raise PaperConflictError(conflicts)
        updates: dict[str, Any] = {}
        for identifier, value in identifiers.items():
            if value is not None and not getattr(existing, identifier):
                updates[identifier] = value
        manual = set(existing.manual_fields)
        normalized_values: dict[str, object] = {
            "title": self._clean_text(data.title),
            "venue": self._clean_text(data.venue),
            "year": self._clean_year(data.year),
            "abstract": self._clean_text(data.abstract),
        }
        for field_name in EDITABLE_FIELDS:
            value = normalized_values[field_name]
            if value is None:
                continue
            updates[f"auto_{field_name}"] = value
            if field_name not in manual:
                updates[field_name] = value
        updates["updated_at"] = datetime.now(UTC).isoformat()
        updated = replace(existing, **updates)
        self.papers[updated.id] = updated
        return updated

    def update_manual_metadata(
        self, paper_id: str, changes: Mapping[str, Any]
    ) -> PaperRecord | None:
        for field_name in changes:
            if field_name not in EDITABLE_FIELDS:
                raise InvalidManualFieldError(f"Unknown manual field: {field_name!r}")
        normalized = dict(changes)
        self.update_calls.append((paper_id, normalized))
        paper = self.papers.get(paper_id)
        if paper is None:
            return None
        if not normalized:
            return paper
        manual: set[str] = set(paper.manual_fields)
        updates: dict[str, Any] = {}
        removals: list[str] = []
        for field_name, value in normalized.items():
            if value is None:
                manual.discard(field_name)
                auto_name = f"auto_{field_name}"
                auto_value = getattr(paper, auto_name)
                if auto_value is not None and auto_value != "":
                    updates[field_name] = auto_value
                else:
                    removals.append(field_name)
            else:
                if field_name != "year" and (not isinstance(value, str) or not value.strip()):
                    raise ValueError(f"invalid value for {field_name}")
                updates[field_name] = value
                manual.add(field_name)
        updates["manual_fields"] = tuple(name for name in EDITABLE_FIELDS if name in manual)
        updates["updated_at"] = datetime.now(UTC).isoformat()
        if removals:
            for name in removals:
                updates[name] = None
        updated = replace(paper, **updates)
        self.papers[paper_id] = updated
        return updated

    def update_status(
        self,
        paper_id: str,
        status: PaperStatus,
        *,
        ingest_error: str | None = None,
    ) -> PaperRecord | None:
        paper = self.papers.get(paper_id)
        if paper is None:
            return None
        normalized_error = ingest_error.strip() if ingest_error is not None else ""
        updated = replace(
            paper,
            status=status,
            ingest_error=normalized_error or None,
            updated_at=datetime.now(UTC).isoformat(),
        )
        self.papers[paper_id] = updated
        return updated

    def update_pdf_blob(self, paper_id: str, pdf_blob: str) -> PaperRecord | None:
        if not isinstance(paper_id, str) or not paper_id.strip():
            raise ValueError("paper_id must not be blank")
        if not isinstance(pdf_blob, str) or not pdf_blob.strip():
            raise ValueError("pdf_blob must not be blank")
        paper = self.papers.get(paper_id.strip())
        if paper is None:
            return None
        updated = replace(
            paper,
            pdf_blob=pdf_blob.strip(),
            updated_at=datetime.now(UTC).isoformat(),
        )
        self.papers[updated.id] = updated
        return updated

    def find_by_identifier(self, identifier: str, value: str) -> PaperRecord | None:
        if identifier not in IDENTIFIER_FIELDS:
            raise ValueError(f"Unknown identifier field: {identifier!r}")
        normalizers = {
            "doi": normalize_doi,
            "arxiv_id": normalize_arxiv_id,
            "openalex_id": normalize_openalex_id,
            "zotero_key": normalize_zotero_key,
        }
        normalized = normalizers[identifier](value)
        if normalized is None:
            return None
        matches = sorted(
            (paper for paper in self.papers.values() if getattr(paper, identifier) == normalized),
            key=lambda paper: (paper.created_at, paper.id),
        )
        return matches[0] if matches else None

    def _identity_conflicts(
        self, paper_id: str, existing: PaperRecord, data: PaperUpsertInput
    ) -> tuple[dict[str, str], dict[str, Any]]:
        normalizers = {
            "doi": normalize_doi,
            "arxiv_id": normalize_arxiv_id,
            "openalex_id": normalize_openalex_id,
            "zotero_key": normalize_zotero_key,
        }
        conflicts: dict[str, str] = {}
        contradictions: dict[str, Any] = {}
        for identifier in IDENTIFIER_FIELDS:
            raw_candidate = getattr(data, identifier)
            candidate = normalizers[identifier](raw_candidate)
            if candidate is None:
                continue
            existing_value = getattr(existing, identifier)
            if existing_value is not None and existing_value != candidate:
                conflicts[f"{identifier}={candidate}"] = paper_id
                contradictions[identifier] = {
                    "existing": existing_value,
                    "candidate": candidate,
                }
            for paper in self.papers.values():
                if paper.id != paper_id and getattr(paper, identifier) == candidate:
                    conflicts[f"{identifier}={candidate}"] = paper.id
        return conflicts, contradictions

    def verify_identity(self, paper_id: str, data: PaperUpsertInput) -> None:
        if not isinstance(paper_id, str) or not paper_id.strip():
            raise ValueError("paper_id must not be blank")
        normalized_paper_id = paper_id.strip()
        existing = self.papers.get(normalized_paper_id)
        if existing is None:
            return
        conflicts, contradictions = self._identity_conflicts(normalized_paper_id, existing, data)
        if conflicts:
            raise PaperIdentityConflictError(
                normalized_paper_id,
                conflicts,
                contradictions=contradictions,
            )

    def set_pending_source(
        self,
        paper_id: str,
        pending_source: PendingSource,
        *,
        status: PaperStatus | None = None,
    ) -> PaperRecord | None:
        if not isinstance(paper_id, str) or not paper_id.strip():
            raise ValueError("paper_id must not be blank")
        if status is not None and status not in {
            "stub",
            "queued",
            "fetching",
            "parsing",
            "embedding",
            "ready",
            "failed",
        }:
            raise ValueError(f"Unknown paper status: {status!r}")
        normalized_paper_id = paper_id.strip()
        paper = self.papers.get(normalized_paper_id)
        if paper is None:
            return None
        normalized_pending = normalize_pending_source(pending_source)
        updates: dict[str, Any] = {
            "pending_source": normalized_pending,
            "updated_at": datetime.now(UTC).isoformat(),
        }
        if status is not None:
            updates["status"] = status
            updates["ingest_error"] = None
        updated = replace(paper, **updates)
        self.papers[updated.id] = updated
        return updated

    def clear_pending_source(self, paper_id: str) -> PaperRecord | None:
        if not isinstance(paper_id, str) or not paper_id.strip():
            raise ValueError("paper_id must not be blank")
        paper = self.papers.get(paper_id.strip())
        if paper is None:
            return None
        updated = replace(
            paper,
            pending_source=None,
            updated_at=datetime.now(UTC).isoformat(),
        )
        self.papers[updated.id] = updated
        return updated

    def complete_pending_ingest(
        self,
        paper_id: str,
        data: PaperUpsertInput,
        *,
        source: str,
        source_url: str | None = None,
        pdf_blob: str | None = None,
    ) -> PaperRecord | None:
        if not isinstance(paper_id, str) or not paper_id.strip():
            raise ValueError("paper_id must not be blank")
        normalized_paper_id = paper_id.strip()
        existing = self.papers.get(normalized_paper_id)
        if existing is None:
            return None
        conflicts, contradictions = self._identity_conflicts(normalized_paper_id, existing, data)
        if conflicts:
            raise PaperIdentityConflictError(
                normalized_paper_id,
                conflicts,
                contradictions=contradictions,
            )
        normalized_source = self._clean_text(source)
        if normalized_source is None:
            raise ValueError("source must not be blank")
        identifiers: dict[str, str | None] = {
            "doi": normalize_doi(data.doi),
            "arxiv_id": normalize_arxiv_id(data.arxiv_id),
            "openalex_id": normalize_openalex_id(data.openalex_id),
            "zotero_key": normalize_zotero_key(data.zotero_key),
        }
        updates: dict[str, Any] = {}
        for identifier in IDENTIFIER_FIELDS:
            value = identifiers[identifier]
            if value is not None and not getattr(existing, identifier):
                updates[identifier] = value
        normalized_values: dict[str, object] = {
            "title": self._clean_text(data.title),
            "venue": self._clean_text(data.venue),
            "year": self._clean_year(data.year),
            "abstract": self._clean_text(data.abstract),
        }
        manual = set(existing.manual_fields)
        for field_name in EDITABLE_FIELDS:
            value = normalized_values[field_name]
            if value is None:
                continue
            updates[f"auto_{field_name}"] = value
            if field_name not in manual:
                updates[field_name] = value
        updates["source"] = normalized_source
        external_ids = dict(existing.external_ids)
        normalized_url = self._clean_text(source_url)
        if normalized_source == "url" and normalized_url is not None:
            external_ids["source_url"] = normalized_url
        else:
            external_ids.pop("source_url", None)
        if data.external_ids:
            for key, value in data.external_ids.items():
                if key not in external_ids and value not in (None, ""):
                    external_ids[key] = value
        updates["external_ids"] = external_ids
        if pdf_blob is not None:
            normalized_blob = self._clean_text(pdf_blob)
            if normalized_blob is None:
                raise ValueError("pdf_blob must not be blank")
            updates["pdf_blob"] = normalized_blob
        updates["pending_source"] = None
        updates["updated_at"] = datetime.now(UTC).isoformat()
        updated = replace(existing, **updates)
        self.papers[updated.id] = updated
        return updated

    def suggest_candidates(
        self,
        *,
        title: str | None,
        year: int | None = None,
        first_author: str | None = None,
        limit: int = 10,
    ) -> builtins.list[PaperRecord]:
        return []

    def fail_with(self, error: Exception) -> None:
        self.raise_on_get = error


def make_category_record(
    *,
    category_id: str | None = None,
    name: str = "Category",
    description: str | None = None,
    parent_id: str | None = None,
) -> CategoryRecord:
    return CategoryRecord(
        id=category_id or str(uuid.uuid4()),
        name=name,
        description=description,
        parent_id=parent_id,
    )


class FakeCategoriesRepository:
    """In-memory category repository for API routing and envelope tests."""

    def __init__(
        self,
        categories: Iterable[CategoryRecord] = (),
        *,
        paper_ids: Iterable[str] | None = None,
        note_ids: Iterable[str] | None = None,
        memberships: Mapping[tuple[MemberTargetType, str], Iterable[str]] | None = None,
    ) -> None:
        self.categories: dict[str, CategoryRecord] = {
            category.id: category for category in categories
        }
        self.paper_ids = set(paper_ids) if paper_ids is not None else None
        self.note_ids = set(note_ids) if note_ids is not None else None
        self.memberships: dict[tuple[str, str], set[str]] = {}
        for (target_type, target_id), category_ids in (memberships or {}).items():
            self.memberships[(target_type, target_id)] = set(category_ids)
        self.create_calls: list[CategoryCreateInput] = []
        self.update_calls: list[tuple[str, CategoryUpdateInput]] = []
        self.delete_calls: list[str] = []
        self.membership_calls: list[tuple[str, str, str, str]] = []
        self.raise_on_create: Exception | None = None
        self.raise_on_update: Exception | None = None
        self.raise_on_delete: Exception | None = None
        self.raise_on_membership: Exception | None = None

    def _check_target_exists(self, target_type: MemberTargetType, target_id: str) -> None:
        known = self.paper_ids if target_type == "paper" else self.note_ids
        if known is not None and target_id not in known:
            raise CategoryTargetNotFoundError(target_type, target_id)

    def _check_category_exists(self, category_id: str) -> None:
        if category_id not in self.categories:
            raise CategoryTargetNotFoundError("category", category_id)

    def _would_cycle(self, category_id: str, parent_id: str) -> bool:
        current: str | None = parent_id
        seen: set[str] = set()
        while current is not None and current not in seen:
            if current == category_id:
                return True
            seen.add(current)
            parent = self.categories.get(current)
            current = parent.parent_id if parent is not None else None
        return False

    def get(self, category_id: str) -> CategoryRecord | None:
        return self.categories.get(category_id)

    def list_all(self) -> tuple[CategoryRecord, ...]:
        return tuple(
            sorted(self.categories.values(), key=lambda item: (item.name.lower(), item.id))
        )

    def list_tree(self) -> tuple[CategoryTreeNode, ...]:
        by_parent: dict[str | None, list[CategoryRecord]] = {}
        known_ids = set(self.categories)
        for record in self.categories.values():
            parent_id = record.parent_id if record.parent_id in known_ids else None
            by_parent.setdefault(parent_id, []).append(record)

        def build(record: CategoryRecord, seen: set[str]) -> CategoryTreeNode:
            next_seen = {*seen, record.id}
            children = []
            for child in sorted(
                by_parent.get(record.id, []),
                key=lambda item: (item.name.lower(), item.id),
            ):
                if child.id in next_seen:
                    continue
                children.append(build(child, next_seen))
            return CategoryTreeNode(category=record, children=tuple(children))

        roots = sorted(by_parent.get(None, []), key=lambda item: (item.name.lower(), item.id))
        return tuple(build(root, set()) for root in roots)

    def descendant_ids(self, category_id: str, *, include_self: bool = True) -> tuple[str, ...]:
        self._check_category_exists(category_id)
        descendants: set[str] = {category_id} if include_self else set()
        frontier = {category_id}
        while frontier:
            next_frontier: set[str] = set()
            for category in self.categories.values():
                if category.parent_id in frontier and category.id not in descendants:
                    next_frontier.add(category.id)
            descendants.update(next_frontier)
            frontier = next_frontier
        return tuple(sorted(descendants))

    def create(self, data: CategoryCreateInput) -> CategoryRecord:
        if self.raise_on_create is not None:
            raise self.raise_on_create
        self.create_calls.append(data)
        name = data.name.strip()
        if not name:
            raise CategoryValidationError("name must not be blank", {"field": "name"})
        if data.parent_id is not None:
            self._check_category_exists(data.parent_id)
        record = CategoryRecord(
            id=str(uuid.uuid4()),
            name=name,
            description=data.description.strip() if data.description else None,
            parent_id=data.parent_id,
        )
        self.categories[record.id] = record
        return record

    def update(self, category_id: str, changes: CategoryUpdateInput) -> CategoryRecord | None:
        if self.raise_on_update is not None:
            raise self.raise_on_update
        self.update_calls.append((category_id, changes))
        existing = self.categories.get(category_id)
        if existing is None:
            return None
        if changes.set_parent:
            if changes.parent_id == category_id:
                raise CategoryValidationError(
                    "A category cannot be its own parent",
                    {"id": category_id, "reason": "self_parent"},
                )
            if changes.parent_id is not None:
                self._check_category_exists(changes.parent_id)
                if self._would_cycle(category_id, changes.parent_id):
                    raise CategoryHierarchyCycleError(category_id, changes.parent_id)
        name = changes.name.strip() if changes.name is not None else existing.name
        if not name:
            raise CategoryValidationError("name must not be blank", {"field": "name"})
        description = existing.description
        if changes.set_description:
            description = changes.description.strip() if changes.description else None
        parent_id = changes.parent_id if changes.set_parent else existing.parent_id
        updated = CategoryRecord(
            id=existing.id,
            name=name,
            description=description,
            parent_id=parent_id,
        )
        self.categories[category_id] = updated
        return updated

    def delete(self, category_id: str) -> bool:
        if self.raise_on_delete is not None:
            raise self.raise_on_delete
        self.delete_calls.append(category_id)
        if category_id not in self.categories:
            return False
        children = sorted(
            category.id
            for category in self.categories.values()
            if category.parent_id == category_id
        )
        if children:
            raise CategoryHasChildrenError(category_id, children)
        del self.categories[category_id]
        for memberships in self.memberships.values():
            memberships.discard(category_id)
        return True

    def add_membership(
        self, target_type: MemberTargetType, target_id: str, category_id: str
    ) -> None:
        if self.raise_on_membership is not None:
            raise self.raise_on_membership
        self.membership_calls.append(("add", target_type, target_id, category_id))
        self._check_target_exists(target_type, target_id)
        self._check_category_exists(category_id)
        self.memberships.setdefault((target_type, target_id), set()).add(category_id)

    def remove_membership(
        self, target_type: MemberTargetType, target_id: str, category_id: str
    ) -> None:
        if self.raise_on_membership is not None:
            raise self.raise_on_membership
        self.membership_calls.append(("remove", target_type, target_id, category_id))
        self._check_target_exists(target_type, target_id)
        self._check_category_exists(category_id)
        self.memberships.setdefault((target_type, target_id), set()).discard(category_id)

    def category_ids_for_target(
        self, target_type: MemberTargetType, target_id: str
    ) -> tuple[str, ...]:
        return tuple(sorted(self.memberships.get((target_type, target_id), set())))

    def category_ids_for_targets(
        self, target_type: MemberTargetType, target_ids: Iterable[str]
    ) -> dict[str, tuple[str, ...]]:
        return {
            str(target_id): self.category_ids_for_target(target_type, str(target_id))
            for target_id in target_ids
        }


class FakeRatingsRepository:
    """In-memory ratings repository for API routing and envelope tests."""

    def __init__(
        self,
        *,
        paper_ids: Iterable[str] | None = None,
        note_ids: Iterable[str] | None = None,
        ratings: Mapping[tuple[RatingTarget, str, str], RatingRecord] | None = None,
    ) -> None:
        self.paper_ids = set(paper_ids) if paper_ids is not None else None
        self.note_ids = set(note_ids) if note_ids is not None else None
        self.ratings: dict[tuple[str, str, str], RatingRecord] = {
            (target_type, target_id, user_id): record
            for (target_type, target_id, user_id), record in (ratings or {}).items()
        }
        self.set_calls: list[tuple[str, str, int, str]] = []
        self.raise_on_set: Exception | None = None

    def _check_target_exists(self, target_type: RatingTarget, target_id: str) -> None:
        known = self.paper_ids if target_type == "paper" else self.note_ids
        if known is not None and target_id not in known:
            raise RatingTargetNotFoundError(target_type, target_id)

    def set_rating(
        self,
        target_type: RatingTarget,
        target_id: str,
        relevance: int,
        *,
        user_id: str,
    ) -> RatingRecord:
        if self.raise_on_set is not None:
            raise self.raise_on_set
        self.set_calls.append((target_type, target_id, relevance, user_id))
        if isinstance(relevance, bool) or not isinstance(relevance, int) or not 1 <= relevance <= 5:
            raise RatingValidationError(
                "relevance must be an integer between 1 and 5",
                {"field": "relevance", "value": relevance},
            )
        self._check_target_exists(target_type, target_id)
        record = RatingRecord(
            relevance=relevance,
            created_at=datetime.now(UTC).isoformat(),
        )
        self.ratings[(target_type, target_id, user_id)] = record
        return record

    def get_rating(
        self,
        target_type: RatingTarget,
        target_id: str,
        *,
        user_id: str,
    ) -> RatingRecord | None:
        return self.ratings.get((target_type, target_id, user_id))

    def get_ratings(
        self,
        target_type: RatingTarget,
        target_ids: Iterable[str],
        *,
        user_id: str,
    ) -> dict[str, RatingRecord]:
        result: dict[str, RatingRecord] = {}
        for target_id in target_ids:
            record = self.get_rating(target_type, str(target_id), user_id=user_id)
            if record is not None:
                result[str(target_id)] = record
        return result


def make_note_record(
    *,
    note_id: str | None = None,
    kind: NoteKind = "note",
    title: str = "Note",
    body: str = "Body",
    parent: NoteParent | None = None,
    author_id: str | None = None,
    citations: Iterable[str] = (),
    links: Iterable[NoteLink] = (),
    created_at: str | None = None,
    updated_at: str | None = None,
    detached_from_type: str | None = None,
    detached_from_id: str | None = None,
    detached_from_label: str | None = None,
    detached_from_snapshot: str | None = None,
) -> NoteRecord:
    now = datetime.now(UTC).isoformat()
    return NoteRecord(
        id=note_id or str(uuid.uuid4()),
        kind=kind,
        title=title,
        body=body,
        parent=parent or NoteParent(type="paper", id="parent-paper"),
        author_id=author_id,
        citations=tuple(sorted(set(citations))),
        links=tuple(sorted(set(links), key=lambda link: (link.type, link.note_id))),
        created_at=created_at or now,
        updated_at=updated_at or now,
        detached_from_type=detached_from_type,
        detached_from_id=detached_from_id,
        detached_from_label=detached_from_label,
        detached_from_snapshot=detached_from_snapshot,
    )


class FakeNotesRepository:
    """In-memory note repository for API routing and envelope tests."""

    def __init__(self, notes: Iterable[NoteRecord] = ()) -> None:
        self.notes: dict[str, NoteRecord] = {note.id: note for note in notes}
        self.create_calls: list[tuple[NoteCreateInput, str]] = []
        self.get_calls: list[str] = []
        self.list_calls: list[dict[str, Any]] = []
        self.update_calls: list[tuple[str, NoteUpdateInput]] = []
        self.delete_calls: list[str] = []
        self.raise_on_create: Exception | None = None
        self.raise_on_get: Exception | None = None
        self.raise_on_list: Exception | None = None
        self.raise_on_update: Exception | None = None
        self.raise_on_delete: Exception | None = None

    def create(self, data: NoteCreateInput, *, user_id: str) -> NoteRecord:
        if self.raise_on_create is not None:
            raise self.raise_on_create
        self.create_calls.append((data, user_id))
        note_id = str(uuid.uuid4())
        now = datetime.now(UTC).isoformat()
        citations = tuple(sorted(set(data.citations)))
        links = tuple(sorted(set(data.links), key=lambda link: (link.type, link.note_id)))
        record = NoteRecord(
            id=note_id,
            kind=data.kind,
            title=data.title.strip(),
            body=data.body,
            parent=data.parent,
            author_id=user_id,
            citations=citations,
            links=links,
            created_at=now,
            updated_at=now,
        )
        self.notes[note_id] = record
        return record

    def get(self, note_id: str) -> NoteRecord | None:
        if self.raise_on_get is not None:
            raise self.raise_on_get
        self.get_calls.append(note_id)
        return self.notes.get(note_id)

    def list_by_parent(
        self,
        parent: NoteParent,
        *,
        limit: int = DEFAULT_NOTE_PAGE_SIZE,
        offset: int = 0,
    ) -> NotePage:
        if self.raise_on_list is not None:
            raise self.raise_on_list
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_NOTE_PAGE_SIZE
        ):
            raise ValueError(f"limit must be between 1 and {MAX_NOTE_PAGE_SIZE}")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        self.list_calls.append({"parent": parent, "limit": limit, "offset": offset})
        matching = [note for note in self.notes.values() if note.parent == parent]
        matching.sort(key=lambda note: (note.created_at, note.id), reverse=True)
        return NotePage(
            items=tuple(matching[offset : offset + limit]),
            limit=limit,
            offset=offset,
            total=len(matching),
        )

    def update(self, note_id: str, changes: NoteUpdateInput) -> NoteRecord | None:
        if self.raise_on_update is not None:
            raise self.raise_on_update
        self.update_calls.append((note_id, changes))
        note = self.notes.get(note_id)
        if note is None:
            return None
        if not any(
            value is not None
            for value in (
                changes.kind,
                changes.title,
                changes.body,
                changes.parent,
                changes.citations,
                changes.links,
            )
        ):
            return note
        citations = (
            tuple(sorted(set(changes.citations)))
            if changes.citations is not None
            else note.citations
        )
        links = (
            tuple(sorted(set(changes.links), key=lambda link: (link.type, link.note_id)))
            if changes.links is not None
            else note.links
        )
        detached_updates: dict[str, Any] = {}
        if changes.parent is not None:
            detached_updates = {
                "detached_from_type": None,
                "detached_from_id": None,
                "detached_from_label": None,
                "detached_from_snapshot": None,
            }
        updated = replace(
            note,
            kind=changes.kind if changes.kind is not None else note.kind,
            title=changes.title.strip() if changes.title is not None else note.title,
            body=changes.body if changes.body is not None else note.body,
            parent=changes.parent if changes.parent is not None else note.parent,
            citations=citations,
            links=links,
            updated_at=datetime.now(UTC).isoformat(),
            **detached_updates,
        )
        self.notes[note_id] = updated
        return updated

    def delete(self, note_id: str) -> bool:
        if self.raise_on_delete is not None:
            raise self.raise_on_delete
        self.delete_calls.append(note_id)
        if note_id not in self.notes:
            return False
        children = sorted(
            note.id
            for note in self.notes.values()
            if note.parent.type == "note" and note.parent.id == note_id
        )
        if children:
            raise NoteHasChildrenError(note_id, children)
        del self.notes[note_id]
        return True


__all__ = [
    "FakeCategoriesRepository",
    "FakeNeo4jClient",
    "FakeNotesRepository",
    "FakePapersRepository",
    "FakeRatingsRepository",
    "FakeSchemaClient",
    "PaperConflictError",
    "make_author_record",
    "make_category_record",
    "make_note_record",
    "make_paper_record",
    "noop_schema_bootstrap",
]
