"""Note repository: hierarchy, authorship, citations, typed links and delete policy.

Graph records and repository inputs live here, separate from the Pydantic API
schemas (ADR 0015). All Cypher is parameterized; the only dynamic identifiers
come from the fixed label/link-type mappings below.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, cast

from app.graph.driver import GraphClient, GraphTransaction

NoteKind = Literal["note", "claim", "annotation", "summary"]
ParentType = Literal["paper", "section", "figure", "note"]
NoteLinkType = Literal["SUPPORTS", "CONTRADICTS", "REFINES", "RELATED_TO"]

NOTE_KINDS: tuple[NoteKind, ...] = ("note", "claim", "annotation", "summary")
PARENT_TYPES: tuple[ParentType, ...] = ("paper", "section", "figure", "note")
NOTE_LINK_TYPES: tuple[NoteLinkType, ...] = (
    "SUPPORTS",
    "CONTRADICTS",
    "REFINES",
    "RELATED_TO",
)

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100

_PARENT_LABELS: dict[ParentType, str] = {
    "paper": "Paper",
    "section": "Section",
    "figure": "Figure",
    "note": "Note",
}
_PARENT_TYPE_BY_LABEL: dict[str, ParentType] = {
    label: parent_type for parent_type, label in _PARENT_LABELS.items()
}

_GET_NOTE_QUERY = """
MATCH (n:Note {id: $id})
OPTIONAL MATCH (n)-[:PART_OF]->(p)
WITH n, collect(DISTINCT p)[0] AS parent
OPTIONAL MATCH (n)-[:CITES]->(c:Paper)
WITH n, parent, collect(DISTINCT c.id) AS citation_ids
OPTIONAL MATCH (n)-[l:SUPPORTS|CONTRADICTS|REFINES|RELATED_TO]->(t:Note)
WITH n, parent, citation_ids, collect(DISTINCT [type(l), t.id]) AS raw_links
OPTIONAL MATCH (u:User)-[:WROTE]->(n)
WITH n, parent, citation_ids, raw_links, collect(DISTINCT u.id) AS author_ids
RETURN n {.*} AS note,
       CASE WHEN parent IS NULL THEN NULL
            ELSE {id: parent.id, labels: labels(parent)} END AS parent,
       citation_ids,
       raw_links AS links,
       author_ids[0] AS author_id
"""

_TARGET_LABELS = {
    "parent": "Parent target",
    "citation": "Citation paper",
    "linked_note": "Linked note",
    "user": "User",
}


class NoteValidationError(ValueError):
    """Raised when a note payload or reference violates a note invariant."""

    def __init__(self, message: str, details: Mapping[str, Any] | None = None) -> None:
        self.details = dict(details or {})
        super().__init__(message)


class NoteTargetNotFoundError(LookupError):
    """Raised when a referenced parent, citation paper, linked note or user is missing."""

    def __init__(
        self,
        target: str,
        target_id: str,
        *,
        target_type: str | None = None,
        missing_ids: Sequence[str] | None = None,
    ) -> None:
        self.target = target
        self.target_id = target_id
        self.target_type = target_type
        details: dict[str, Any] = {"target": target, "id": target_id}
        if target_type is not None:
            details["type"] = target_type
        if missing_ids:
            details["missing_ids"] = [str(item) for item in missing_ids]
        self.details = details
        label = _TARGET_LABELS.get(target, target)
        suffix = f" ({target_type})" if target_type else ""
        super().__init__(f"{label} not found: {target_id}{suffix}")


class NoteHierarchyCycleError(RuntimeError):
    """Raised when reparenting a note would create a PART_OF cycle."""

    def __init__(self, note_id: str, parent_id: str) -> None:
        self.note_id = note_id
        self.parent_id = parent_id
        self.details = {"id": note_id, "parent_id": parent_id}
        super().__init__(
            f"Reparenting note {note_id} under note {parent_id} would create a hierarchy cycle"
        )


class NoteHasChildrenError(RuntimeError):
    """Raised when deleting a note that still has child notes (ADR 0005 delete policy)."""

    def __init__(self, note_id: str, child_ids: Sequence[str]) -> None:
        self.note_id = note_id
        self.child_ids = tuple(child_ids)
        self.details = {"id": note_id, "child_ids": list(self.child_ids)}
        super().__init__(
            f"Note {note_id} still has child notes ({len(self.child_ids)}); "
            "delete or reparent them first"
        )


@dataclass(frozen=True, slots=True)
class NoteParent:
    """The single PART_OF target of a note."""

    type: ParentType
    id: str


@dataclass(frozen=True, slots=True)
class NoteLink:
    """A directed typed link from one note to another."""

    type: NoteLinkType
    note_id: str


@dataclass(frozen=True, slots=True)
class NoteRecord:
    """Graph record for a Note node with its relationships. API schemas are separate."""

    id: str
    kind: NoteKind
    title: str
    body: str
    parent: NoteParent
    author_id: str | None = None
    citations: tuple[str, ...] = ()
    links: tuple[NoteLink, ...] = ()
    created_at: str = ""
    updated_at: str = ""
    detached_from_type: str | None = None
    detached_from_id: str | None = None
    detached_from_label: str | None = None
    detached_from_snapshot: str | None = None


@dataclass(frozen=True, slots=True)
class NoteCreateInput:
    kind: NoteKind
    title: str
    body: str
    parent: NoteParent
    citations: tuple[str, ...] = ()
    links: tuple[NoteLink, ...] = ()


@dataclass(frozen=True, slots=True)
class NoteUpdateInput:
    """Partial update; ``None`` fields are left unchanged."""

    kind: NoteKind | None = None
    title: str | None = None
    body: str | None = None
    parent: NoteParent | None = None
    citations: tuple[str, ...] | None = None
    links: tuple[NoteLink, ...] | None = None


@dataclass(frozen=True, slots=True)
class NotePage:
    items: tuple[NoteRecord, ...]
    limit: int
    offset: int
    total: int


class NoteRepositoryProtocol(Protocol):
    """Repository interface consumed by the API."""

    def create(self, data: NoteCreateInput, *, user_id: str) -> NoteRecord: ...

    def get(self, note_id: str) -> NoteRecord | None: ...

    def list_by_parent(
        self,
        parent: NoteParent,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> NotePage: ...

    def update(self, note_id: str, changes: NoteUpdateInput) -> NoteRecord | None: ...

    def delete(self, note_id: str) -> bool: ...


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if text != "" else None


def _normalize_kind(kind: Any) -> NoteKind:
    if kind not in NOTE_KINDS:
        raise NoteValidationError(f"Unknown note kind: {kind!r}", {"kind": kind})
    return cast(NoteKind, kind)


def _normalize_title(title: Any) -> str:
    if not isinstance(title, str):
        raise NoteValidationError("title must be a string", {"field": "title"})
    cleaned = title.strip()
    if not cleaned:
        raise NoteValidationError("title must not be blank", {"field": "title"})
    return cleaned


def _normalize_body(body: Any) -> str:
    if not isinstance(body, str):
        raise NoteValidationError("body must be a string", {"field": "body"})
    return body


def _normalize_parent(parent: NoteParent) -> NoteParent:
    if parent.type not in PARENT_TYPES:
        raise NoteValidationError(f"Unknown parent type: {parent.type!r}", {"type": parent.type})
    if not isinstance(parent.id, str) or not parent.id.strip():
        raise NoteValidationError("parent id must not be blank", {"field": "parent.id"})
    return NoteParent(type=parent.type, id=parent.id.strip())


def _normalize_citations(citations: Sequence[str]) -> tuple[str, ...]:
    normalized: list[str] = []
    seen: set[str] = set()
    for citation in citations:
        if not isinstance(citation, str):
            raise NoteValidationError("citation paper ids must be strings", {"field": "citations"})
        cleaned = citation.strip()
        if not cleaned:
            raise NoteValidationError(
                "citation paper ids must not be blank", {"field": "citations"}
            )
        if cleaned not in seen:
            seen.add(cleaned)
            normalized.append(cleaned)
    return tuple(normalized)


def _normalize_links(links: Sequence[NoteLink]) -> tuple[NoteLink, ...]:
    normalized: list[NoteLink] = []
    seen: set[tuple[str, str]] = set()
    for link in links:
        if link.type not in NOTE_LINK_TYPES:
            raise NoteValidationError(
                f"Unknown note link type: {link.type!r}",
                {"type": link.type},
            )
        if not isinstance(link.note_id, str) or not link.note_id.strip():
            raise NoteValidationError("link note_id must not be blank", {"field": "links.note_id"})
        note_id = link.note_id.strip()
        key = (str(link.type), note_id)
        if key in seen:
            continue
        seen.add(key)
        normalized.append(NoteLink(type=link.type, note_id=note_id))
    return tuple(normalized)


def _normalize_create(data: NoteCreateInput) -> NoteCreateInput:
    body = _normalize_body(data.body)
    return NoteCreateInput(
        kind=_normalize_kind(data.kind),
        title=_normalize_title(data.title),
        body=body,
        parent=_normalize_parent(data.parent),
        citations=_normalize_citations(data.citations),
        links=_normalize_links(data.links),
    )


def _normalize_update(changes: NoteUpdateInput) -> NoteUpdateInput:
    return NoteUpdateInput(
        kind=_normalize_kind(changes.kind) if changes.kind is not None else None,
        title=_normalize_title(changes.title) if changes.title is not None else None,
        body=_normalize_body(changes.body) if changes.body is not None else None,
        parent=_normalize_parent(changes.parent) if changes.parent is not None else None,
        citations=(
            _normalize_citations(changes.citations) if changes.citations is not None else None
        ),
        links=_normalize_links(changes.links) if changes.links is not None else None,
    )


def _normalize_user_id(user_id: str) -> str:
    if not isinstance(user_id, str) or not user_id.strip():
        raise NoteValidationError("user_id must not be blank", {"field": "user_id"})
    return user_id.strip()


def _parse_kind(value: Any) -> NoteKind:
    if value not in NOTE_KINDS:
        raise NoteValidationError(f"Stored note has unknown kind: {value!r}", {"kind": value})
    return cast(NoteKind, value)


def _parent_from_row(raw: Any) -> NoteParent:
    if not isinstance(raw, Mapping):
        raise NoteValidationError("Note is missing a PART_OF parent", {"reason": "missing_parent"})
    labels = raw.get("labels") or []
    for label in labels:
        parent_type = _PARENT_TYPE_BY_LABEL.get(str(label))
        if parent_type is not None:
            return NoteParent(type=parent_type, id=str(raw["id"]))
    raise NoteValidationError(
        "Note parent has an unsupported label", {"labels": [str(label) for label in labels]}
    )


def _record_from_row(row: Mapping[str, Any]) -> NoteRecord:
    node = dict(row["note"])
    citation_ids = sorted(
        {
            str(citation_id)
            for citation_id in (row.get("citation_ids") or [])
            if citation_id is not None
        }
    )
    link_pairs: set[tuple[str, str]] = set()
    for raw_link in row.get("links") or []:
        if not raw_link or len(raw_link) < 2:
            continue
        link_type, note_id = raw_link[0], raw_link[1]
        if link_type is None or note_id is None:
            continue
        link_pairs.add((str(link_type), str(note_id)))
    links = tuple(
        NoteLink(type=cast(NoteLinkType, link_type), note_id=note_id)
        for link_type, note_id in sorted(link_pairs)
    )
    return NoteRecord(
        id=str(node["id"]),
        kind=_parse_kind(node.get("kind")),
        title=str(node.get("title") or ""),
        body=str(node.get("body") or ""),
        parent=_parent_from_row(row.get("parent")),
        author_id=_optional_text(row.get("author_id")),
        citations=tuple(citation_ids),
        links=links,
        created_at=_optional_text(node.get("created_at")) or "",
        updated_at=_optional_text(node.get("updated_at")) or "",
        detached_from_type=_optional_text(node.get("detached_from_type")),
        detached_from_id=_optional_text(node.get("detached_from_id")),
        detached_from_label=_optional_text(node.get("detached_from_label")),
        detached_from_snapshot=_optional_text(node.get("detached_from_snapshot")),
    )


def _ensure_user(tx: GraphTransaction, user_id: str) -> None:
    rows = tx.run(
        "MATCH (u:User {id: $id}) RETURN u.id AS id LIMIT 1",
        {"id": user_id},
    )
    if not rows:
        raise NoteTargetNotFoundError("user", user_id)


def _ensure_parent_exists(tx: GraphTransaction, parent: NoteParent) -> None:
    label = _PARENT_LABELS[parent.type]
    rows = tx.run(
        f"MATCH (p:{label} {{id: $id}}) RETURN p.id AS id LIMIT 1",
        {"id": parent.id},
    )
    if not rows:
        raise NoteTargetNotFoundError("parent", parent.id, target_type=parent.type)


def _ensure_papers_exist(tx: GraphTransaction, paper_ids: Sequence[str]) -> None:
    if not paper_ids:
        return
    rows = tx.run(
        "MATCH (p:Paper) WHERE p.id IN $ids RETURN collect(DISTINCT p.id) AS found",
        {"ids": list(paper_ids)},
    )
    found = {str(item) for item in (rows[0]["found"] or [])} if rows else set()
    missing = [paper_id for paper_id in paper_ids if paper_id not in found]
    if missing:
        raise NoteTargetNotFoundError("citation", missing[0], missing_ids=missing)


def _ensure_notes_exist(tx: GraphTransaction, note_ids: Sequence[str]) -> None:
    if not note_ids:
        return
    rows = tx.run(
        "MATCH (n:Note) WHERE n.id IN $ids RETURN collect(DISTINCT n.id) AS found",
        {"ids": list(note_ids)},
    )
    found = {str(item) for item in (rows[0]["found"] or [])} if rows else set()
    missing = [note_id for note_id in note_ids if note_id not in found]
    if missing:
        raise NoteTargetNotFoundError("linked_note", missing[0], missing_ids=missing)


def _would_cycle(tx: GraphTransaction, note_id: str, parent: NoteParent) -> bool:
    if parent.type != "note":
        return False
    rows = tx.run(
        "MATCH (target:Note {id: $parent_id}) "
        "MATCH (target)-[:PART_OF*1..]->(ancestor:Note) "
        "WHERE ancestor.id = $note_id "
        "RETURN count(ancestor) > 0 AS cycle",
        {"parent_id": parent.id, "note_id": note_id},
    )
    return bool(rows and rows[0]["cycle"])


def _create_citations(tx: GraphTransaction, note_id: str, paper_ids: Sequence[str]) -> None:
    if not paper_ids:
        return
    tx.run(
        "UNWIND $paper_ids AS paper_id "
        "MATCH (n:Note {id: $note_id}), (p:Paper {id: paper_id}) "
        "MERGE (n)-[r:CITES]->(p) SET r.source = 'manual'",
        {"note_id": note_id, "paper_ids": list(paper_ids)},
    )


def _create_links(tx: GraphTransaction, note_id: str, links: Sequence[NoteLink]) -> None:
    for link_type in NOTE_LINK_TYPES:
        targets = [link.note_id for link in links if link.type == link_type]
        if not targets:
            continue
        tx.run(
            f"UNWIND $targets AS target_id "
            f"MATCH (n:Note {{id: $note_id}}), (t:Note {{id: target_id}}) "
            f"MERGE (n)-[:{link_type}]->(t)",
            {"note_id": note_id, "targets": targets},
        )


def _fetch_note(tx: GraphTransaction, note_id: str) -> NoteRecord | None:
    rows = tx.run(_GET_NOTE_QUERY, {"id": note_id})
    if not rows:
        return None
    return _record_from_row(rows[0])


class NotesRepository:
    """Neo4j-backed repository for Note nodes and their relationships."""

    def __init__(self, client: GraphClient) -> None:
        self._client = client

    def create(self, data: NoteCreateInput, *, user_id: str) -> NoteRecord:
        normalized = _normalize_create(data)
        normalized_user_id = _normalize_user_id(user_id)
        note_id = str(uuid.uuid4())
        if any(link.note_id == note_id for link in normalized.links):
            raise NoteValidationError(
                "A note cannot link to itself",
                {"id": note_id, "reason": "self_link"},
            )

        def work(tx: GraphTransaction) -> NoteRecord:
            _ensure_user(tx, normalized_user_id)
            _ensure_parent_exists(tx, normalized.parent)
            _ensure_papers_exist(tx, normalized.citations)
            _ensure_notes_exist(tx, [link.note_id for link in normalized.links])

            now = _now()
            properties = {
                "id": note_id,
                "kind": normalized.kind,
                "title": normalized.title,
                "body": normalized.body,
                "created_at": now,
                "updated_at": now,
            }
            tx.run(
                "CREATE (n:Note) SET n = $properties",
                {"properties": properties},
            )
            tx.run(
                "MATCH (n:Note {id: $note_id}), (u:User {id: $user_id}) CREATE (u)-[:WROTE]->(n)",
                {"note_id": note_id, "user_id": normalized_user_id},
            )
            label = _PARENT_LABELS[normalized.parent.type]
            tx.run(
                f"MATCH (n:Note {{id: $note_id}}), (p:{label} {{id: $parent_id}}) "
                "CREATE (n)-[:PART_OF]->(p)",
                {"note_id": note_id, "parent_id": normalized.parent.id},
            )
            _create_citations(tx, note_id, normalized.citations)
            _create_links(tx, note_id, normalized.links)
            record = _fetch_note(tx, note_id)
            if record is None:
                raise RuntimeError("Created note could not be read back")
            return record

        return self._client.run_write(work)

    def get(self, note_id: str) -> NoteRecord | None:
        def work(tx: GraphTransaction) -> NoteRecord | None:
            return _fetch_note(tx, note_id)

        return self._client.run_read(work)

    def list_by_parent(
        self,
        parent: NoteParent,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> NotePage:
        normalized_parent = _normalize_parent(parent)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_PAGE_SIZE:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE_SIZE}")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a non-negative integer")

        label = _PARENT_LABELS[normalized_parent.type]
        parameters = {
            "parent_id": normalized_parent.id,
            "limit": limit,
            "offset": offset,
        }
        count_query = (
            f"MATCH (n:Note)-[:PART_OF]->(p:{label} {{id: $parent_id}}) RETURN count(n) AS total"
        )
        page_query = f"""
        MATCH (n:Note)-[:PART_OF]->(p:{label} {{id: $parent_id}})
        WITH n ORDER BY n.created_at DESC, n.id ASC SKIP $offset LIMIT $limit
        OPTIONAL MATCH (n)-[:PART_OF]->(parent)
        WITH n, collect(DISTINCT parent)[0] AS parent
        OPTIONAL MATCH (n)-[:CITES]->(c:Paper)
        WITH n, parent, collect(DISTINCT c.id) AS citation_ids
        OPTIONAL MATCH (n)-[l:SUPPORTS|CONTRADICTS|REFINES|RELATED_TO]->(t:Note)
        WITH n, parent, citation_ids, collect(DISTINCT [type(l), t.id]) AS raw_links
        OPTIONAL MATCH (u:User)-[:WROTE]->(n)
        WITH n, parent, citation_ids, raw_links, collect(DISTINCT u.id) AS author_ids
        RETURN n {{.*}} AS note,
               CASE WHEN parent IS NULL THEN NULL
                    ELSE {{id: parent.id, labels: labels(parent)}} END AS parent,
               citation_ids,
               raw_links AS links,
               author_ids[0] AS author_id
        ORDER BY n.created_at DESC, n.id ASC
        """

        def work(tx: GraphTransaction) -> NotePage:
            _ensure_parent_exists(tx, normalized_parent)
            total_rows = tx.run(count_query, {"parent_id": normalized_parent.id})
            total = int(total_rows[0]["total"]) if total_rows else 0
            rows = tx.run(page_query, parameters)
            return NotePage(
                items=tuple(_record_from_row(row) for row in rows),
                limit=limit,
                offset=offset,
                total=total,
            )

        return self._client.run_read(work)

    def update(self, note_id: str, changes: NoteUpdateInput) -> NoteRecord | None:
        normalized = _normalize_update(changes)

        def work(tx: GraphTransaction) -> NoteRecord | None:
            existing = _fetch_note(tx, note_id)
            if existing is None:
                return None
            has_changes = any(
                value is not None
                for value in (
                    normalized.kind,
                    normalized.title,
                    normalized.body,
                    normalized.parent,
                    normalized.citations,
                    normalized.links,
                )
            )
            if not has_changes:
                return existing

            if normalized.parent is not None:
                if normalized.parent.type == "note" and normalized.parent.id == note_id:
                    raise NoteValidationError(
                        "A note cannot be its own parent",
                        {"id": note_id, "reason": "self_parent"},
                    )
                _ensure_parent_exists(tx, normalized.parent)
                if _would_cycle(tx, note_id, normalized.parent):
                    raise NoteHierarchyCycleError(note_id, normalized.parent.id)
            if normalized.citations is not None:
                _ensure_papers_exist(tx, normalized.citations)
            if normalized.links is not None:
                for link in normalized.links:
                    if link.note_id == note_id:
                        raise NoteValidationError(
                            "A note cannot link to itself",
                            {"id": note_id, "reason": "self_link"},
                        )
                _ensure_notes_exist(tx, [link.note_id for link in normalized.links])

            now = _now()
            tx.run(
                "MATCH (n:Note {id: $id}) "
                "SET n.kind = $kind, n.title = $title, n.body = $body, n.updated_at = $updated_at",
                {
                    "id": note_id,
                    "kind": normalized.kind if normalized.kind is not None else existing.kind,
                    "title": normalized.title if normalized.title is not None else existing.title,
                    "body": normalized.body if normalized.body is not None else existing.body,
                    "updated_at": now,
                },
            )
            if normalized.parent is not None:
                tx.run(
                    "MATCH (n:Note {id: $id})-[r:PART_OF]->() DELETE r",
                    {"id": note_id},
                )
                label = _PARENT_LABELS[normalized.parent.type]
                tx.run(
                    f"MATCH (n:Note {{id: $id}}), (p:{label} {{id: $parent_id}}) "
                    "CREATE (n)-[:PART_OF]->(p)",
                    {"id": note_id, "parent_id": normalized.parent.id},
                )
                # Explicit reparenting confirms or replaces a previous detach:
                # clear the informational snapshot attached by re-ingest (ADR 0016).
                tx.run(
                    "MATCH (n:Note {id: $id}) "
                    "REMOVE n.detached_from_type, n.detached_from_id, "
                    "n.detached_from_label, n.detached_from_snapshot",
                    {"id": note_id},
                )
            if normalized.citations is not None:
                tx.run(
                    "MATCH (n:Note {id: $id})-[r:CITES]->() DELETE r",
                    {"id": note_id},
                )
                _create_citations(tx, note_id, normalized.citations)
            if normalized.links is not None:
                tx.run(
                    "MATCH (n:Note {id: $id})"
                    "-[r:SUPPORTS|CONTRADICTS|REFINES|RELATED_TO]->() DELETE r",
                    {"id": note_id},
                )
                _create_links(tx, note_id, normalized.links)
            return _fetch_note(tx, note_id)

        return self._client.run_write(work)

    def delete(self, note_id: str) -> bool:
        def work(tx: GraphTransaction) -> bool:
            rows = tx.run(
                "MATCH (n:Note {id: $id}) "
                "OPTIONAL MATCH (c:Note)-[:PART_OF]->(n) "
                "RETURN n.id AS id, collect(DISTINCT c.id) AS children",
                {"id": note_id},
            )
            if not rows or rows[0]["id"] is None:
                return False
            children = sorted(
                {str(child) for child in (rows[0]["children"] or []) if child is not None}
            )
            if children:
                raise NoteHasChildrenError(note_id, children)
            tx.run(
                "MATCH (n:Note {id: $id}) DETACH DELETE n",
                {"id": note_id},
            )
            return True

        return self._client.run_write(work)


# Singular class name for callers that prefer it; both instantiate the same class.
NoteRepository = NotesRepository
