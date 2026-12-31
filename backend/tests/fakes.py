"""Test doubles for graph access."""

import builtins
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, TypeVar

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
    MAX_PAGE_SIZE,
    EditableField,
    InvalidManualFieldError,
    PaperConflictError,
    PaperPage,
    PaperRecord,
    PaperStatus,
    PaperUpsertInput,
    PaperUpsertResult,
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


def make_paper_record(
    *,
    paper_id: str | None = None,
    title: str | None = None,
    venue: str | None = None,
    year: int | None = None,
    abstract: str | None = None,
    manual_fields: Iterable[EditableField] = (),
    auto_title: str | None = None,
    auto_venue: str | None = None,
    auto_year: int | None = None,
    auto_abstract: str | None = None,
    doi: str | None = None,
    arxiv_id: str | None = None,
    openalex_id: str | None = None,
    zotero_key: str | None = None,
    status: PaperStatus = "queued",
    source: str | None = None,
    created_at: str | None = None,
    updated_at: str | None = None,
) -> PaperRecord:
    now = datetime.now(UTC).isoformat()
    manual = tuple(name for name in EDITABLE_FIELDS if name in set(manual_fields))
    return PaperRecord(
        id=paper_id or str(uuid.uuid4()),
        title=title,
        venue=venue,
        year=year,
        abstract=abstract,
        manual_fields=manual,
        auto_title=auto_title,
        auto_venue=auto_venue,
        auto_year=auto_year,
        auto_abstract=auto_abstract,
        doi=doi,
        arxiv_id=arxiv_id,
        openalex_id=openalex_id,
        zotero_key=zotero_key,
        status=status,
        source=source,
        created_at=created_at or now,
        updated_at=updated_at or now,
    )


class FakePapersRepository:
    """In-memory paper repository for API routing and envelope tests."""

    def __init__(self, papers: Iterable[PaperRecord] = ()) -> None:
        self.papers: dict[str, PaperRecord] = {paper.id: paper for paper in papers}
        self.list_calls: list[dict[str, Any]] = []
        self.update_calls: list[tuple[str, dict[str, Any]]] = []
        self.raise_on_get: Exception | None = None

    def get(self, paper_id: str) -> PaperRecord | None:
        if self.raise_on_get is not None:
            raise self.raise_on_get
        return self.papers.get(paper_id)

    def list(
        self,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
        status: PaperStatus | None = None,
        year: int | None = None,
    ) -> PaperPage:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_PAGE_SIZE:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE_SIZE}")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be non-negative")
        self.list_calls.append({"limit": limit, "offset": offset, "status": status, "year": year})
        matching = [
            paper
            for paper in self.papers.values()
            if (status is None or paper.status == status) and (year is None or paper.year == year)
        ]
        matching.sort(key=lambda paper: (paper.created_at, paper.id), reverse=True)
        return PaperPage(
            items=tuple(matching[offset : offset + limit]),
            limit=limit,
            offset=offset,
            total=len(matching),
        )

    def upsert(self, data: PaperUpsertInput) -> PaperUpsertResult:
        paper_id = str(uuid.uuid4())
        now = datetime.now(UTC).isoformat()
        record = make_paper_record(
            paper_id=paper_id,
            title=data.title,
            venue=data.venue,
            year=data.year,
            abstract=data.abstract,
            auto_title=data.title,
            auto_venue=data.venue,
            auto_year=data.year,
            auto_abstract=data.abstract,
            doi=data.doi,
            arxiv_id=data.arxiv_id,
            openalex_id=data.openalex_id,
            zotero_key=data.zotero_key,
            status=data.status or "queued",
            source=data.source,
            created_at=now,
            updated_at=now,
        )
        self.papers[paper_id] = record
        return PaperUpsertResult(paper=record, created=True)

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
        updated = replace(
            note,
            kind=changes.kind if changes.kind is not None else note.kind,
            title=changes.title.strip() if changes.title is not None else note.title,
            body=changes.body if changes.body is not None else note.body,
            parent=changes.parent if changes.parent is not None else note.parent,
            citations=citations,
            links=links,
            updated_at=datetime.now(UTC).isoformat(),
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
    "FakeNeo4jClient",
    "FakeNotesRepository",
    "FakePapersRepository",
    "FakeSchemaClient",
    "PaperConflictError",
    "make_note_record",
    "make_paper_record",
    "noop_schema_bootstrap",
]
