"""Paper repository: identifiers, upsert, manual metadata and graph records.

Graph records and repository inputs live here, separate from the Pydantic API
schemas (ADR 0015). All Cypher is parameterized; the only dynamic identifiers
come from the fixed property tuples below.
"""

from __future__ import annotations

import builtins
import json
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, cast

from neo4j.exceptions import ConstraintError

from app.graph.driver import GraphClient, GraphTransaction

PaperStatus = Literal["stub", "queued", "fetching", "parsing", "embedding", "ready", "failed"]
EditableField = Literal["title", "venue", "year", "abstract"]
PendingSourceKind = Literal["upload", "url", "identifier"]
PendingIdentifierKind = Literal["doi", "arxiv_id", "openalex_id"]

PAPER_STATUSES: tuple[PaperStatus, ...] = (
    "stub",
    "queued",
    "fetching",
    "parsing",
    "embedding",
    "ready",
    "failed",
)
EDITABLE_FIELDS: tuple[EditableField, ...] = ("title", "venue", "year", "abstract")
IDENTIFIER_FIELDS = ("doi", "arxiv_id", "openalex_id", "zotero_key")
REFERENCE_KEY_EXTERNAL_ID = "citation_reference_key"

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100

_ARXIV_VERSION_SUFFIX = re.compile(r"v\d+$")
_ARXIV_PREFIXES = (
    "https://arxiv.org/abs/",
    "http://arxiv.org/abs/",
    "https://export.arxiv.org/abs/",
    "http://export.arxiv.org/abs/",
    "arxiv:",
)
_DOI_PREFIXES = (
    "https://doi.org/",
    "http://doi.org/",
    "https://dx.doi.org/",
    "http://dx.doi.org/",
    "doi:",
)
_OPENALEX_PREFIXES = ("https://openalex.org/", "http://openalex.org/", "openalex:")

_AUTHORS_RETURN = """
WITH p
OPTIONAL MATCH (a:Author)-[authored:AUTHORED]->(p)
WITH p, a, authored
ORDER BY coalesce(authored.position, 0) ASC, a.id ASC
WITH p, [item IN collect(
    CASE WHEN a IS NULL THEN NULL
         ELSE {id: a.id, name: a.name, orcid: a.orcid, openalex_id: a.openalex_id}
    END
) WHERE item IS NOT NULL] AS authors
RETURN p {.*} AS paper, authors
""".strip()

_LOOKUP_QUERIES = {
    "doi": f"MATCH (p:Paper {{doi: $value}}) {_AUTHORS_RETURN}",
    "arxiv_id": f"MATCH (p:Paper {{arxiv_id: $value}}) {_AUTHORS_RETURN}",
    "openalex_id": f"MATCH (p:Paper {{openalex_id: $value}}) {_AUTHORS_RETURN}",
    "zotero_key": f"MATCH (p:Paper {{zotero_key: $value}}) {_AUTHORS_RETURN}",
}
_GET_PAPER_QUERY = f"MATCH (p:Paper {{id: $id}}) {_AUTHORS_RETURN}"


class InvalidManualFieldError(ValueError):
    """Raised when a field outside the four editable metadata fields is used."""


class PaperConflictError(RuntimeError):
    """Raised when provided identifiers point at different existing papers."""

    def __init__(self, conflicts: Mapping[str, str]) -> None:
        self.conflicts = dict(conflicts)
        self.paper_ids = tuple(dict.fromkeys(self.conflicts.values()))
        details = ", ".join(f"{name} -> {paper_id}" for name, paper_id in self.conflicts.items())
        super().__init__(f"Identifiers resolve to different papers: {details}")

    @property
    def details(self) -> dict[str, Any]:
        return {
            "identifiers": self.conflicts,
            "paper_ids": list(self.paper_ids),
        }


class PaperIdentityConflictError(PaperConflictError):
    """Raised when candidate identifiers contradict or belong to another paper."""

    def __init__(
        self,
        paper_id: str,
        conflicts: Mapping[str, str],
        *,
        contradictions: Mapping[str, Any] | None = None,
    ) -> None:
        self.paper_id = paper_id
        self.contradictions = dict(contradictions or {})
        super().__init__(conflicts)
        if self.contradictions:
            self.args = (
                f"Identifiers contradict target paper {paper_id}: "
                + ", ".join(
                    f"{name}={value}" for name, value in sorted(self.contradictions.items())
                ),
            )

    @property
    def details(self) -> dict[str, Any]:
        base = super().details
        owners = [paper_id for paper_id in base["paper_ids"] if paper_id != self.paper_id]
        base["paper_id"] = owners[0] if owners else self.paper_id
        base["target_paper_id"] = self.paper_id
        if self.contradictions:
            base["contradictions"] = self.contradictions
        return base


@dataclass(frozen=True, slots=True)
class AuthorRecord:
    """One paper author in authored order; API schemas are defined separately."""

    id: str
    name: str
    orcid: str | None = None
    openalex_id: str | None = None


@dataclass(frozen=True, slots=True)
class PendingMetadata:
    """Optional metadata supplied with a pending targeted upload request."""

    title: str | None = None
    venue: str | None = None
    year: int | None = None
    abstract: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    openalex_id: str | None = None

    def is_empty(self) -> bool:
        return all(
            value is None
            for value in (
                self.title,
                self.venue,
                self.year,
                self.abstract,
                self.doi,
                self.arxiv_id,
                self.openalex_id,
            )
        )


@dataclass(frozen=True, slots=True)
class PendingSource:
    """Durable targeted intake source stored separately from paper identity."""

    source: PendingSourceKind
    value: str | None = None
    identifier_kind: PendingIdentifierKind | None = None
    pdf_blob: str | None = None
    metadata: PendingMetadata | None = None
    previous_status: PaperStatus | None = None


@dataclass(frozen=True, slots=True)
class PaperRecord:
    """Graph record for a Paper node. API schemas are defined separately."""

    id: str
    title: str | None
    venue: str | None
    year: int | None
    abstract: str | None
    manual_fields: tuple[EditableField, ...]
    auto_title: str | None
    auto_venue: str | None
    auto_year: int | None
    auto_abstract: str | None
    doi: str | None
    arxiv_id: str | None
    openalex_id: str | None
    zotero_key: str | None
    external_ids: dict[str, Any] = field(default_factory=dict)
    status: PaperStatus = "stub"
    source: str | None = None
    pdf_blob: str | None = None
    ingest_error: str | None = None
    created_at: str = ""
    updated_at: str = ""
    authors: tuple[AuthorRecord, ...] = ()
    pending_source: PendingSource | None = None


@dataclass(frozen=True, slots=True)
class PaperUpsertInput:
    """Automatic metadata for finding, creating or updating a paper."""

    title: str | None = None
    venue: str | None = None
    year: int | None = None
    abstract: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    openalex_id: str | None = None
    zotero_key: str | None = None
    external_ids: Mapping[str, Any] | None = None
    status: PaperStatus | None = None
    source: str | None = None


@dataclass(frozen=True, slots=True)
class PaperStubInput:
    """Metadata for a stub paper created from an unresolved parsed reference."""

    title: str | None = None
    venue: str | None = None
    year: int | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    openalex_id: str | None = None
    authors: tuple[str, ...] = ()
    external_ids: Mapping[str, Any] | None = None
    reference_key: str | None = None


@dataclass(frozen=True, slots=True)
class PaperUpsertResult:
    paper: PaperRecord
    created: bool


@dataclass(frozen=True, slots=True)
class PaperPage:
    items: tuple[PaperRecord, ...]
    limit: int
    offset: int
    total: int


class PaperRepositoryProtocol(Protocol):
    """Repository interface consumed by the API."""

    def get(self, paper_id: str) -> PaperRecord | None: ...

    def list(
        self,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
        status: PaperStatus | None = None,
        year: int | None = None,
        category: str | None = None,
    ) -> PaperPage: ...

    def upsert(self, data: PaperUpsertInput) -> PaperUpsertResult: ...

    def find_references(
        self, references: Sequence[PaperStubInput]
    ) -> tuple[PaperRecord | None, ...]: ...

    def apply_automatic_metadata(
        self, paper_id: str, data: PaperUpsertInput
    ) -> PaperRecord | None: ...

    def update_manual_metadata(
        self, paper_id: str, changes: Mapping[str, Any]
    ) -> PaperRecord | None: ...

    def update_status(
        self,
        paper_id: str,
        status: PaperStatus,
        *,
        ingest_error: str | None = None,
    ) -> PaperRecord | None: ...

    def update_pdf_blob(self, paper_id: str, pdf_blob: str) -> PaperRecord | None: ...

    def find_by_identifier(self, identifier: str, value: str) -> PaperRecord | None: ...

    def verify_identity(self, paper_id: str, data: PaperUpsertInput) -> None: ...

    def set_pending_source(
        self,
        paper_id: str,
        pending_source: PendingSource,
        *,
        status: PaperStatus | None = None,
    ) -> PaperRecord | None: ...

    def clear_pending_source(self, paper_id: str) -> PaperRecord | None: ...

    def complete_pending_ingest(
        self,
        paper_id: str,
        data: PaperUpsertInput,
        *,
        source: str,
        source_url: str | None = None,
        pdf_blob: str | None = None,
    ) -> PaperRecord | None: ...

    def suggest_candidates(
        self,
        *,
        title: str | None,
        year: int | None = None,
        first_author: str | None = None,
        limit: int = 10,
    ) -> builtins.list[PaperRecord]: ...


def normalize_doi(value: str | None) -> str | None:
    """Normalize DOI variants to lowercase without resolver or ``doi:`` prefixes."""

    if value is None:
        return None
    normalized = value.strip().lower()
    for prefix in _DOI_PREFIXES:
        if normalized.startswith(prefix):
            normalized = normalized[len(prefix) :].strip()
            break
    return normalized or None


def normalize_arxiv_id(value: str | None) -> str | None:
    """Normalize arXiv IDs and URLs to lowercase without prefix or version suffix."""

    if value is None:
        return None
    normalized = value.strip().lower()
    for prefix in _ARXIV_PREFIXES:
        if normalized.startswith(prefix):
            normalized = normalized[len(prefix) :].strip()
            break
    normalized = normalized.rstrip("/")
    if normalized.endswith(".pdf"):
        normalized = normalized[:-4]
    normalized = _ARXIV_VERSION_SUFFIX.sub("", normalized)
    return normalized or None


def normalize_openalex_id(value: str | None) -> str | None:
    """Normalize OpenAlex IDs and URLs to their canonical uppercase form."""

    if value is None:
        return None
    normalized = value.strip()
    lowered = normalized.lower()
    for prefix in _OPENALEX_PREFIXES:
        if lowered.startswith(prefix):
            normalized = normalized[len(prefix) :]
            break
    normalized = normalized.strip().strip("/")
    return normalized.upper() or None


def normalize_zotero_key(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    return normalized or None


_IDENTIFIER_NORMALIZERS = {
    "doi": normalize_doi,
    "arxiv_id": normalize_arxiv_id,
    "openalex_id": normalize_openalex_id,
    "zotero_key": normalize_zotero_key,
}


def _normalize_identifier(identifier: str, value: str | None) -> str | None:
    return _IDENTIFIER_NORMALIZERS[identifier](value)


def normalize_pending_metadata(metadata: PendingMetadata | None) -> PendingMetadata | None:
    if metadata is None:
        return None
    if not isinstance(metadata, PendingMetadata):
        raise ValueError("metadata must be a PendingMetadata")
    normalized = PendingMetadata(
        title=_clean_text(metadata.title),
        venue=_clean_text(metadata.venue),
        year=_clean_year(metadata.year),
        abstract=_clean_text(metadata.abstract),
        doi=normalize_doi(metadata.doi),
        arxiv_id=normalize_arxiv_id(metadata.arxiv_id),
        openalex_id=normalize_openalex_id(metadata.openalex_id),
    )
    return None if normalized.is_empty() else normalized


def normalize_pending_source(pending_source: PendingSource) -> PendingSource:
    """Validate and normalize a pending targeted ingestion source."""

    if not isinstance(pending_source, PendingSource):
        raise ValueError("pending_source must be a PendingSource")
    if pending_source.source not in ("upload", "url", "identifier"):
        raise ValueError(f"Unsupported pending source: {pending_source.source!r}")
    previous_status = pending_source.previous_status
    if previous_status is not None and previous_status not in PAPER_STATUSES:
        raise ValueError(f"Unknown previous paper status: {previous_status!r}")
    metadata = normalize_pending_metadata(pending_source.metadata)
    if pending_source.source == "upload":
        pdf_blob = _clean_text(pending_source.pdf_blob)
        if pdf_blob is None:
            raise ValueError("pending upload source requires pdf_blob")
        if pending_source.value is not None or pending_source.identifier_kind is not None:
            raise ValueError("pending upload source cannot carry a URL or identifier")
        return PendingSource(
            source="upload",
            pdf_blob=pdf_blob,
            metadata=metadata,
            previous_status=previous_status,
        )
    if pending_source.source == "url":
        value = _clean_text(pending_source.value)
        if value is None:
            raise ValueError("pending URL source requires a value")
        if pending_source.pdf_blob is not None or pending_source.identifier_kind is not None:
            raise ValueError("pending URL source cannot carry a blob or identifier kind")
        return PendingSource(
            source="url",
            value=value,
            metadata=metadata,
            previous_status=previous_status,
        )
    kind = pending_source.identifier_kind
    if kind not in ("doi", "arxiv_id", "openalex_id"):
        raise ValueError("pending identifier source requires identifier_kind")
    value = _normalize_identifier(kind, pending_source.value)
    if value is None:
        raise ValueError("pending identifier source requires a value")
    if pending_source.pdf_blob is not None:
        raise ValueError("pending identifier source cannot carry a blob")
    return PendingSource(
        source="identifier",
        value=value,
        identifier_kind=kind,
        metadata=metadata,
        previous_status=previous_status,
    )


def encode_pending_source(pending_source: PendingSource) -> str:
    normalized = normalize_pending_source(pending_source)
    payload: dict[str, Any] = {"source": normalized.source}
    for name in ("value", "identifier_kind", "pdf_blob", "previous_status"):
        value = getattr(normalized, name)
        if value is not None:
            payload[name] = value
    if normalized.metadata is not None:
        metadata_payload: dict[str, Any] = {}
        for name in ("title", "venue", "year", "abstract", "doi", "arxiv_id", "openalex_id"):
            value = getattr(normalized.metadata, name)
            if value is not None:
                metadata_payload[name] = value
        payload["metadata"] = metadata_payload
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _parse_pending_metadata(raw: Any) -> PendingMetadata | None:
    if not isinstance(raw, Mapping):
        return None
    year = raw.get("year")
    metadata = PendingMetadata(
        title=_optional_text(raw.get("title")),
        venue=_optional_text(raw.get("venue")),
        year=year if isinstance(year, int) and not isinstance(year, bool) else None,
        abstract=_optional_text(raw.get("abstract")),
        doi=_optional_text(raw.get("doi")),
        arxiv_id=_optional_text(raw.get("arxiv_id")),
        openalex_id=_optional_text(raw.get("openalex_id")),
    )
    return normalize_pending_metadata(metadata)


def parse_pending_source(raw: Any) -> PendingSource | None:
    if raw is None:
        return None
    if isinstance(raw, PendingSource):
        try:
            return normalize_pending_source(raw)
        except ValueError:
            return None
    if isinstance(raw, Mapping):
        payload: Any = raw
    elif isinstance(raw, str):
        if not raw.strip():
            return None
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return None
    else:
        return None
    if not isinstance(payload, Mapping):
        return None
    source = payload.get("source")
    if source not in ("upload", "url", "identifier"):
        return None
    value = payload.get("value")
    identifier_kind = payload.get("identifier_kind")
    pdf_blob = payload.get("pdf_blob")
    previous_status = payload.get("previous_status")
    try:
        return normalize_pending_source(
            PendingSource(
                source=cast(PendingSourceKind, source),
                value=value if isinstance(value, str) else None,
                identifier_kind=(
                    cast(PendingIdentifierKind, identifier_kind)
                    if isinstance(identifier_kind, str)
                    else None
                ),
                pdf_blob=pdf_blob if isinstance(pdf_blob, str) else None,
                metadata=_parse_pending_metadata(payload.get("metadata")),
                previous_status=(
                    cast(PaperStatus, previous_status) if isinstance(previous_status, str) else None
                ),
            )
        )
    except ValueError:
        return None


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def encode_external_ids(value: Mapping[str, Any]) -> str:
    """Serialize the ``external_ids`` map for Neo4j scalar properties.

    Neo4j 5 does not support map-valued node properties, so the documented
    ``external_ids`` map is stored as a compact JSON string and decoded by the
    repository boundary.
    """

    return json.dumps(
        {str(key): item for key, item in value.items()},
        sort_keys=True,
        separators=(",", ":"),
    )


def parse_external_ids(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, str):
        if not raw.strip():
            return {}
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        if isinstance(parsed, dict):
            return {str(key): value for key, value in parsed.items()}
    return {}


def _clean_year(value: int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("year must be an integer")
    return value if value > 0 else None


def _is_present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return True


def _parse_manual_fields(raw: Any) -> tuple[EditableField, ...]:
    if raw is None:
        return ()
    if isinstance(raw, (str, bytes)):
        raise InvalidManualFieldError(f"Unknown manual field: {raw!r}")
    fields: set[str] = set()
    for item in raw:
        name = str(item)
        if name not in EDITABLE_FIELDS:
            raise InvalidManualFieldError(f"Unknown manual field: {name!r}")
        fields.add(name)
    return tuple(name for name in EDITABLE_FIELDS if name in fields)


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if text != "" else None


def _optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    return value if isinstance(value, int) else None


def _optional_status(value: Any) -> PaperStatus:
    if value in PAPER_STATUSES:
        return cast(PaperStatus, value)
    return "stub"


def _author_records(raw: Any) -> tuple[AuthorRecord, ...]:
    if raw is None or isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        return ()
    authors: list[AuthorRecord] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        author_id = _optional_text(item.get("id"))
        name = _optional_text(item.get("name"))
        if author_id is None or name is None:
            continue
        authors.append(
            AuthorRecord(
                id=author_id,
                name=name,
                orcid=_optional_text(item.get("orcid")),
                openalex_id=_optional_text(item.get("openalex_id")),
            )
        )
    return tuple(authors)


def _record_from_node(node: Mapping[str, Any], *, authors: Any = None) -> PaperRecord:
    return PaperRecord(
        id=str(node["id"]),
        title=_optional_text(node.get("title")),
        venue=_optional_text(node.get("venue")),
        year=_optional_int(node.get("year")),
        abstract=_optional_text(node.get("abstract")),
        manual_fields=_parse_manual_fields(node.get("manual_fields")),
        auto_title=_optional_text(node.get("auto_title")),
        auto_venue=_optional_text(node.get("auto_venue")),
        auto_year=_optional_int(node.get("auto_year")),
        auto_abstract=_optional_text(node.get("auto_abstract")),
        doi=_optional_text(node.get("doi")),
        arxiv_id=_optional_text(node.get("arxiv_id")),
        openalex_id=_optional_text(node.get("openalex_id")),
        zotero_key=_optional_text(node.get("zotero_key")),
        external_ids=parse_external_ids(node.get("external_ids")),
        status=_optional_status(node.get("status")),
        source=_optional_text(node.get("source")),
        pdf_blob=_optional_text(node.get("pdf_blob")),
        ingest_error=_optional_text(node.get("ingest_error")),
        created_at=_optional_text(node.get("created_at")) or "",
        updated_at=_optional_text(node.get("updated_at")) or "",
        authors=_author_records(authors),
        pending_source=parse_pending_source(node.get("pending_source")),
    )


def _normalize_upsert_input(data: PaperUpsertInput) -> PaperUpsertInput:
    if data.status is not None and data.status not in PAPER_STATUSES:
        raise ValueError(f"Unknown paper status: {data.status!r}")
    external_ids: dict[str, Any] | None = None
    if data.external_ids is not None:
        if not isinstance(data.external_ids, Mapping):
            raise ValueError("external_ids must be a mapping")
        external_ids = {str(key): value for key, value in data.external_ids.items()}
    return PaperUpsertInput(
        title=_clean_text(data.title),
        venue=_clean_text(data.venue),
        year=_clean_year(data.year),
        abstract=_clean_text(data.abstract),
        doi=normalize_doi(data.doi),
        arxiv_id=normalize_arxiv_id(data.arxiv_id),
        openalex_id=normalize_openalex_id(data.openalex_id),
        zotero_key=normalize_zotero_key(data.zotero_key),
        external_ids=external_ids,
        status=data.status,
        source=_clean_text(data.source),
    )


def _normalize_stub_authors(authors: Any) -> tuple[str, ...]:
    if isinstance(authors, (str, bytes)) or not isinstance(authors, Sequence):
        raise ValueError("authors must be a sequence of strings")
    normalized: list[str] = []
    seen: set[str] = set()
    for author in authors:
        if not isinstance(author, str):
            raise ValueError("authors must be a sequence of strings")
        name = " ".join(author.split())
        if not name:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        normalized.append(name)
    return tuple(normalized)


def normalize_paper_stub_input(data: PaperStubInput) -> PaperStubInput:
    """Validate and normalize metadata for a citation stub paper."""

    if not isinstance(data, PaperStubInput):
        raise ValueError("stub must be a PaperStubInput")
    external_ids: dict[str, Any] | None = None
    if data.external_ids is not None:
        if not isinstance(data.external_ids, Mapping):
            raise ValueError("external_ids must be a mapping")
        external_ids = {str(key): value for key, value in data.external_ids.items()}
    return PaperStubInput(
        title=_clean_text(data.title),
        venue=_clean_text(data.venue),
        year=_clean_year(data.year),
        doi=normalize_doi(data.doi),
        arxiv_id=normalize_arxiv_id(data.arxiv_id),
        openalex_id=normalize_openalex_id(data.openalex_id),
        authors=_normalize_stub_authors(data.authors),
        external_ids=external_ids,
        reference_key=_clean_text(data.reference_key),
    )


def create_paper_stub(tx: GraphTransaction, paper_id: str, data: PaperStubInput) -> PaperRecord:
    """Create one stub ``Paper`` node (and its reference authors) in ``tx``."""

    normalized_id = _clean_text(paper_id)
    if normalized_id is None:
        raise ValueError("paper_id must not be blank")
    normalized = normalize_paper_stub_input(data)
    now = _now()
    properties: dict[str, Any] = {
        "id": normalized_id,
        "manual_fields": [],
        "status": "stub",
        "created_at": now,
        "updated_at": now,
    }
    for field_name in ("title", "venue", "year"):
        value = getattr(normalized, field_name)
        if value is not None:
            properties[field_name] = value
            properties[f"auto_{field_name}"] = value
    for identifier in ("doi", "arxiv_id", "openalex_id"):
        value = getattr(normalized, identifier)
        if value is not None:
            properties[identifier] = value
    external_ids = dict(normalized.external_ids or {})
    if normalized.reference_key is not None:
        external_ids[REFERENCE_KEY_EXTERNAL_ID] = normalized.reference_key
    if external_ids:
        properties["external_ids"] = encode_external_ids(external_ids)

    rows = tx.run(
        "CREATE (p:Paper) SET p = $properties RETURN p {.*} AS paper",
        {"properties": properties},
    )
    author_payload = [
        {"id": str(uuid.uuid4()), "name": name, "position": position}
        for position, name in enumerate(normalized.authors)
    ]
    if author_payload:
        tx.run(
            "MATCH (p:Paper {id: $paper_id}) "
            "UNWIND $authors AS author "
            "CREATE (a:Author {id: author.id, name: author.name}) "
            "CREATE (a)-[:AUTHORED {position: author.position}]->(p)",
            {"paper_id": normalized_id, "authors": author_payload},
        )
    return _record_from_node(rows[0]["paper"], authors=author_payload)


def _validate_manual_value(field_name: EditableField, value: Any) -> Any:
    if field_name == "year":
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError("year must be a positive integer")
        return value
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    if not value.strip():
        raise ValueError(f"{field_name} must not be empty")
    return value


class PapersRepository:
    """Neo4j-backed repository for Paper nodes."""

    def __init__(self, client: GraphClient) -> None:
        self._client = client

    def get(self, paper_id: str) -> PaperRecord | None:
        def work(tx: GraphTransaction) -> PaperRecord | None:
            rows = tx.run(_GET_PAPER_QUERY, {"id": paper_id})
            if not rows:
                return None
            return _record_from_node(rows[0]["paper"], authors=rows[0].get("authors"))

        return self._client.run_read(work)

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
            raise ValueError("offset must be a non-negative integer")
        if status is not None and status not in PAPER_STATUSES:
            raise ValueError(f"Unknown paper status: {status!r}")
        if year is not None and (isinstance(year, bool) or not isinstance(year, int)):
            raise ValueError("year must be an integer")
        if category is not None:
            if not isinstance(category, str) or not category.strip():
                raise ValueError("category must not be blank")
            category = category.strip()

        filters: list[str] = []
        parameters: dict[str, Any] = {"limit": limit, "offset": offset}
        if status is not None:
            filters.append("p.status = $status")
            parameters["status"] = status
        if year is not None:
            filters.append("p.year = $year")
            parameters["year"] = year
        if category is not None:
            # The paper's category is the requested category or one of its
            # descendants (upward SUBCATEGORY_OF path to the requested node).
            filters.append(
                "EXISTS { MATCH (p)-[:IN_CATEGORY]->(c:Category)"
                "-[:SUBCATEGORY_OF*0..]->(:Category {id: $category}) }"
            )
            parameters["category"] = category
        where = f"WHERE {' AND '.join(filters)}" if filters else ""
        count_query = f"MATCH (p:Paper) {where} RETURN count(p) AS total"
        page_query = (
            f"MATCH (p:Paper) {where} {_AUTHORS_RETURN} "
            "ORDER BY p.created_at DESC, p.id ASC SKIP $offset LIMIT $limit"
        )

        def work(tx: GraphTransaction) -> PaperPage:
            total_rows = tx.run(count_query, parameters)
            total = int(total_rows[0]["total"]) if total_rows else 0
            rows = tx.run(page_query, parameters)
            return PaperPage(
                items=tuple(
                    _record_from_node(row["paper"], authors=row.get("authors")) for row in rows
                ),
                limit=limit,
                offset=offset,
                total=total,
            )

        return self._client.run_read(work)

    def upsert(self, data: PaperUpsertInput) -> PaperUpsertResult:
        normalized = _normalize_upsert_input(data)
        for attempt in range(2):
            try:
                return self._client.run_write(
                    lambda tx: self._upsert_in_transaction(tx, normalized)
                )
            except ConstraintError:
                if attempt == 1:
                    raise
        raise AssertionError("unreachable")

    def find_references(
        self, references: Sequence[PaperStubInput]
    ) -> tuple[PaperRecord | None, ...]:
        """Look up papers for parsed references by identifier or reference key.

        Identifier lookup follows the identity priority and raises
        :class:`PaperConflictError` when a reference points at two different
        existing papers. Exact matches only; there is no title/author fuzzy
        matching. A missing reference returns ``None`` so the caller can plan
        a stub in the structure transaction.
        """

        normalized = tuple(normalize_paper_stub_input(reference) for reference in references)
        if not normalized:
            return ()

        def work(tx: GraphTransaction) -> tuple[PaperRecord | None, ...]:
            identifier_matches = [
                self._find_identifier_match_in_tx(tx, reference) for reference in normalized
            ]
            pending_keys = {
                reference.reference_key
                for reference, found in zip(normalized, identifier_matches, strict=True)
                if found is None and reference.reference_key is not None
            }
            key_matches = self._find_reference_keys_in_tx(
                tx, {key for key in pending_keys if key is not None}
            )
            results: list[PaperRecord | None] = []
            for reference, found in zip(normalized, identifier_matches, strict=True):
                if found is not None:
                    results.append(found)
                elif reference.reference_key is not None:
                    results.append(key_matches.get(reference.reference_key))
                else:
                    results.append(None)
            return tuple(results)

        return self._client.run_read(work)

    @staticmethod
    def _find_identifier_match_in_tx(
        tx: GraphTransaction, data: PaperStubInput
    ) -> PaperRecord | None:
        matches: dict[str, tuple[dict[str, Any], Any]] = {}
        conflicts: dict[str, str] = {}
        for identifier in IDENTIFIER_FIELDS:
            value = getattr(data, identifier, None)
            if value is None:
                continue
            rows = tx.run(_LOOKUP_QUERIES[identifier], {"value": value})
            for row in rows:
                paper = dict(row["paper"])
                owner_id = str(paper["id"])
                matches[owner_id] = (paper, row.get("authors"))
                conflicts[f"{identifier}={value}"] = owner_id
        if len(matches) > 1:
            raise PaperConflictError(conflicts)
        if matches:
            paper_node, authors = next(iter(matches.values()))
            return _record_from_node(paper_node, authors=authors)
        return None

    @staticmethod
    def _find_reference_keys_in_tx(tx: GraphTransaction, keys: set[str]) -> dict[str, PaperRecord]:
        if not keys:
            return {}
        key_field = json.dumps(REFERENCE_KEY_EXTERNAL_ID)
        needles = [key_field + ":" + json.dumps(key) for key in sorted(keys)]
        rows = tx.run(
            "MATCH (p:Paper) WHERE p.external_ids IS NOT NULL "
            "AND any(needle IN $needles WHERE p.external_ids CONTAINS needle) "
            f"{_AUTHORS_RETURN} ORDER BY p.created_at ASC, p.id ASC",
            {"needles": needles},
        )
        found: dict[str, PaperRecord] = {}
        for row in rows:
            record = _record_from_node(row["paper"], authors=row.get("authors"))
            key = record.external_ids.get(REFERENCE_KEY_EXTERNAL_ID)
            if isinstance(key, str) and key in keys:
                found.setdefault(key, record)
        return found

    def _upsert_in_transaction(
        self, tx: GraphTransaction, data: PaperUpsertInput
    ) -> PaperUpsertResult:
        matches: dict[str, dict[str, Any]] = {}
        conflicts: dict[str, str] = {}
        for identifier in IDENTIFIER_FIELDS:
            value = getattr(data, identifier)
            if value is None:
                continue
            rows = tx.run(_LOOKUP_QUERIES[identifier], {"value": value})
            for row in rows:
                paper = dict(row["paper"])
                owner_id = str(paper["id"])
                matches[owner_id] = paper
                conflicts[f"{identifier}={value}"] = owner_id

        if len(matches) > 1:
            raise PaperConflictError(conflicts)

        if not matches:
            return self._create_in_transaction(tx, data)
        existing = next(iter(matches.values()))
        return self._update_in_transaction(tx, existing, data)

    def _create_in_transaction(
        self, tx: GraphTransaction, data: PaperUpsertInput
    ) -> PaperUpsertResult:
        now = _now()
        properties: dict[str, Any] = {
            "id": str(uuid.uuid4()),
            "manual_fields": [],
            "status": data.status or "queued",
            "created_at": now,
            "updated_at": now,
        }
        for field_name in EDITABLE_FIELDS:
            value = getattr(data, field_name)
            if value is not None:
                properties[field_name] = value
                properties[f"auto_{field_name}"] = value
        for identifier in IDENTIFIER_FIELDS:
            value = getattr(data, identifier)
            if value is not None:
                properties[identifier] = value
        if data.external_ids:
            properties["external_ids"] = encode_external_ids(data.external_ids)
        if data.source is not None:
            properties["source"] = data.source

        rows = tx.run(
            "CREATE (p:Paper) SET p = $properties RETURN p {.*} AS paper",
            {"properties": properties},
        )
        return PaperUpsertResult(paper=_record_from_node(rows[0]["paper"]), created=True)

    def _update_in_transaction(
        self, tx: GraphTransaction, existing: Mapping[str, Any], data: PaperUpsertInput
    ) -> PaperUpsertResult:
        manual_fields = set(_parse_manual_fields(existing.get("manual_fields")))
        updates: dict[str, Any] = {}

        # Canonical identifiers are only filled when missing; an existing non-empty
        # identifier is never silently replaced.
        for identifier in IDENTIFIER_FIELDS:
            value = getattr(data, identifier)
            if value is not None and not _is_present(existing.get(identifier)):
                updates[identifier] = value

        for field_name in EDITABLE_FIELDS:
            value = getattr(data, field_name)
            if value is None:
                continue
            updates[f"auto_{field_name}"] = value
            if field_name not in manual_fields:
                updates[field_name] = value

        if data.status is not None:
            existing_status = existing.get("status")
            if not _is_present(existing_status) or (
                existing_status == "stub" and data.status != "stub"
            ):
                updates["status"] = data.status

        if data.source is not None and not _is_present(existing.get("source")):
            updates["source"] = data.source

        if data.external_ids:
            existing_external_ids = parse_external_ids(existing.get("external_ids"))
            changed = False
            for key, value in data.external_ids.items():
                if key not in existing_external_ids and _is_present(value):
                    existing_external_ids[key] = value
                    changed = True
            if changed:
                updates["external_ids"] = encode_external_ids(existing_external_ids)

        updates["updated_at"] = _now()
        rows = tx.run(
            f"MATCH (p:Paper {{id: $id}}) SET p += $updates {_AUTHORS_RETURN}",
            {"id": existing["id"], "updates": updates},
        )
        return PaperUpsertResult(
            paper=_record_from_node(rows[0]["paper"], authors=rows[0].get("authors")),
            created=False,
        )

    def apply_automatic_metadata(self, paper_id: str, data: PaperUpsertInput) -> PaperRecord | None:
        """Apply automatic metadata to one specific paper, preserving user data.

        Unlike :meth:`upsert` this never creates a paper or switches to a
        different identifier match: parsed metadata for an uploaded/URL paper
        must update that paper in place. Canonical identifiers are filled only
        when missing, and conflicting identifiers owned by another paper raise
        :class:`PaperConflictError`.
        """

        if not isinstance(paper_id, str) or not paper_id.strip():
            raise ValueError("paper_id must not be blank")
        normalized_paper_id = paper_id.strip()
        normalized = _normalize_upsert_input(data)

        def work(tx: GraphTransaction) -> PaperRecord | None:
            rows = tx.run(_GET_PAPER_QUERY, {"id": normalized_paper_id})
            if not rows:
                return None
            existing = dict(rows[0]["paper"])
            conflicts: dict[str, str] = {}
            for identifier in IDENTIFIER_FIELDS:
                value = getattr(normalized, identifier)
                if value is None:
                    continue
                matches = tx.run(_LOOKUP_QUERIES[identifier], {"value": value})
                for row in matches:
                    owner_id = str(row["paper"]["id"])
                    if owner_id != normalized_paper_id:
                        conflicts[f"{identifier}={value}"] = owner_id
            if conflicts:
                raise PaperConflictError(conflicts)
            return self._update_in_transaction(tx, existing, normalized).paper

        return self._client.run_write(work)

    def find_by_identifier(self, identifier: str, value: str) -> PaperRecord | None:
        if identifier not in IDENTIFIER_FIELDS:
            raise ValueError(f"Unknown identifier field: {identifier!r}")
        normalized = _normalize_identifier(identifier, value)
        if normalized is None:
            return None

        def work(tx: GraphTransaction) -> PaperRecord | None:
            rows = tx.run(_LOOKUP_QUERIES[identifier], {"value": normalized})
            if not rows:
                return None
            return _record_from_node(rows[0]["paper"], authors=rows[0].get("authors"))

        return self._client.run_read(work)

    @staticmethod
    def _identity_conflicts_in_tx(
        tx: GraphTransaction,
        paper_id: str,
        existing: Mapping[str, Any],
        data: PaperUpsertInput,
    ) -> tuple[dict[str, str], dict[str, Any]]:
        conflicts: dict[str, str] = {}
        contradictions: dict[str, Any] = {}
        for identifier in IDENTIFIER_FIELDS:
            candidate = getattr(data, identifier, None)
            if candidate is None:
                continue
            existing_value = _normalize_identifier(
                identifier, _optional_text(existing.get(identifier))
            )
            if existing_value is not None and existing_value != candidate:
                conflicts[f"{identifier}={candidate}"] = paper_id
                contradictions[identifier] = {
                    "existing": existing_value,
                    "candidate": candidate,
                }
            for row in tx.run(_LOOKUP_QUERIES[identifier], {"value": candidate}):
                owner_id = str(row["paper"]["id"])
                if owner_id != paper_id:
                    conflicts[f"{identifier}={candidate}"] = owner_id
        return conflicts, contradictions

    def verify_identity(self, paper_id: str, data: PaperUpsertInput) -> None:
        """Verify candidate identifiers against the target and other owners."""

        if not isinstance(paper_id, str) or not paper_id.strip():
            raise ValueError("paper_id must not be blank")
        normalized_paper_id = paper_id.strip()
        normalized = _normalize_upsert_input(data)

        def work(tx: GraphTransaction) -> None:
            rows = tx.run(_GET_PAPER_QUERY, {"id": normalized_paper_id})
            if not rows:
                return
            existing = dict(rows[0]["paper"])
            conflicts, contradictions = self._identity_conflicts_in_tx(
                tx, normalized_paper_id, existing, normalized
            )
            if conflicts:
                raise PaperIdentityConflictError(
                    normalized_paper_id,
                    conflicts,
                    contradictions=contradictions,
                )

        self._client.run_read(work)

    def set_pending_source(
        self,
        paper_id: str,
        pending_source: PendingSource,
        *,
        status: PaperStatus | None = None,
    ) -> PaperRecord | None:
        if not isinstance(paper_id, str) or not paper_id.strip():
            raise ValueError("paper_id must not be blank")
        if status is not None and status not in PAPER_STATUSES:
            raise ValueError(f"Unknown paper status: {status!r}")
        normalized_paper_id = paper_id.strip()
        encoded = encode_pending_source(pending_source)

        def work(tx: GraphTransaction) -> PaperRecord | None:
            if status is None:
                rows = tx.run(
                    "MATCH (p:Paper {id: $id}) "
                    "SET p.pending_source = $pending_source, p.updated_at = $updated_at "
                    f"{_AUTHORS_RETURN}",
                    {
                        "id": normalized_paper_id,
                        "pending_source": encoded,
                        "updated_at": _now(),
                    },
                )
            else:
                rows = tx.run(
                    "MATCH (p:Paper {id: $id}) "
                    "SET p.pending_source = $pending_source, p.status = $status, "
                    "p.updated_at = $updated_at "
                    f"REMOVE p.ingest_error {_AUTHORS_RETURN}",
                    {
                        "id": normalized_paper_id,
                        "pending_source": encoded,
                        "status": status,
                        "updated_at": _now(),
                    },
                )
            if not rows:
                return None
            return _record_from_node(rows[0]["paper"], authors=rows[0].get("authors"))

        return self._client.run_write(work)

    def clear_pending_source(self, paper_id: str) -> PaperRecord | None:
        if not isinstance(paper_id, str) or not paper_id.strip():
            raise ValueError("paper_id must not be blank")
        normalized_paper_id = paper_id.strip()

        def work(tx: GraphTransaction) -> PaperRecord | None:
            rows = tx.run(
                "MATCH (p:Paper {id: $id}) "
                "SET p.updated_at = $updated_at "
                "REMOVE p.pending_source "
                f"{_AUTHORS_RETURN}",
                {"id": normalized_paper_id, "updated_at": _now()},
            )
            if not rows:
                return None
            return _record_from_node(rows[0]["paper"], authors=rows[0].get("authors"))

        return self._client.run_write(work)

    def complete_pending_ingest(
        self,
        paper_id: str,
        data: PaperUpsertInput,
        *,
        source: str,
        source_url: str | None = None,
        pdf_blob: str | None = None,
    ) -> PaperRecord | None:
        """Atomically commit a verified targeted ingest and clear the pending source."""

        if not isinstance(paper_id, str) or not paper_id.strip():
            raise ValueError("paper_id must not be blank")
        normalized_paper_id = paper_id.strip()
        normalized = _normalize_upsert_input(data)
        normalized_source = _clean_text(source)
        if normalized_source is None:
            raise ValueError("source must not be blank")
        normalized_url = _clean_text(source_url)
        normalized_blob = _clean_text(pdf_blob)

        def work(tx: GraphTransaction) -> PaperRecord | None:
            rows = tx.run(_GET_PAPER_QUERY, {"id": normalized_paper_id})
            if not rows:
                return None
            existing = dict(rows[0]["paper"])
            conflicts, contradictions = self._identity_conflicts_in_tx(
                tx, normalized_paper_id, existing, normalized
            )
            if conflicts:
                raise PaperIdentityConflictError(
                    normalized_paper_id,
                    conflicts,
                    contradictions=contradictions,
                )
            manual_fields = set(_parse_manual_fields(existing.get("manual_fields")))
            updates: dict[str, Any] = {}
            for identifier in IDENTIFIER_FIELDS:
                value = getattr(normalized, identifier)
                if value is not None and not _is_present(existing.get(identifier)):
                    updates[identifier] = value
            for field_name in EDITABLE_FIELDS:
                value = getattr(normalized, field_name)
                if value is None:
                    continue
                updates[f"auto_{field_name}"] = value
                if field_name not in manual_fields:
                    updates[field_name] = value
            updates["source"] = normalized_source
            existing_external_ids = parse_external_ids(existing.get("external_ids"))
            changed_external_ids = False
            if normalized_source == "url" and normalized_url is not None:
                if existing_external_ids.get("source_url") != normalized_url:
                    existing_external_ids["source_url"] = normalized_url
                    changed_external_ids = True
            elif "source_url" in existing_external_ids:
                existing_external_ids.pop("source_url", None)
                changed_external_ids = True
            if normalized.external_ids:
                for key, value in normalized.external_ids.items():
                    if key not in existing_external_ids and _is_present(value):
                        existing_external_ids[key] = value
                        changed_external_ids = True
            if changed_external_ids:
                updates["external_ids"] = encode_external_ids(existing_external_ids)
            if normalized_blob is not None:
                updates["pdf_blob"] = normalized_blob
            updates["updated_at"] = _now()
            updated = tx.run(
                f"MATCH (p:Paper {{id: $id}}) SET p += $updates "
                f"REMOVE p.pending_source {_AUTHORS_RETURN}",
                {"id": normalized_paper_id, "updates": updates},
            )
            return _record_from_node(updated[0]["paper"], authors=updated[0].get("authors"))

        return self._client.run_write(work)

    def update_manual_metadata(
        self, paper_id: str, changes: Mapping[str, Any]
    ) -> PaperRecord | None:
        for field_name in changes:
            if field_name not in EDITABLE_FIELDS:
                raise InvalidManualFieldError(f"Unknown manual field: {field_name!r}")
        validated: dict[EditableField, Any] = {}
        for raw_field, value in changes.items():
            field_name = cast(EditableField, raw_field)
            validated[field_name] = (
                None if value is None else _validate_manual_value(field_name, value)
            )

        def work(tx: GraphTransaction) -> PaperRecord | None:
            rows = tx.run(_GET_PAPER_QUERY, {"id": paper_id})
            if not rows:
                return None
            existing = dict(rows[0]["paper"])
            if not validated:
                return _record_from_node(existing, authors=rows[0].get("authors"))

            manual_fields = set(_parse_manual_fields(existing.get("manual_fields")))
            updates: dict[str, Any] = {}
            removals: list[str] = []
            for field_name, value in validated.items():
                if value is not None:
                    updates[field_name] = value
                    manual_fields.add(field_name)
                    continue
                manual_fields.discard(field_name)
                auto_value = existing.get(f"auto_{field_name}")
                if _is_present(auto_value):
                    updates[field_name] = auto_value
                else:
                    removals.append(field_name)

            updates["manual_fields"] = [name for name in EDITABLE_FIELDS if name in manual_fields]
            updates["updated_at"] = _now()

            remove_clause = " ".join(f"REMOVE p.{name}" for name in removals)
            statement = (
                f"MATCH (p:Paper {{id: $id}}) SET p += $updates {remove_clause} {_AUTHORS_RETURN}"
            )
            updated = tx.run(statement, {"id": paper_id, "updates": updates})
            return _record_from_node(updated[0]["paper"], authors=updated[0].get("authors"))

        return self._client.run_write(work)

    def update_status(
        self,
        paper_id: str,
        status: PaperStatus,
        *,
        ingest_error: str | None = None,
    ) -> PaperRecord | None:
        """Set a paper's processing status and failure reason.

        ``ingest_error`` is stored when provided and cleared when omitted, so
        advancing or retrying a paper never leaves a stale failure message.
        """

        if not isinstance(paper_id, str) or not paper_id.strip():
            raise ValueError("paper_id must not be blank")
        normalized_paper_id = paper_id.strip()
        if status not in PAPER_STATUSES:
            raise ValueError(f"Unknown paper status: {status!r}")
        if ingest_error is not None and not isinstance(ingest_error, str):
            raise ValueError("ingest_error must be a string or None")
        normalized_error = _clean_text(ingest_error)

        def work(tx: GraphTransaction) -> PaperRecord | None:
            rows = tx.run(_GET_PAPER_QUERY, {"id": normalized_paper_id})
            if not rows:
                return None
            now = _now()
            if normalized_error is None:
                updated = tx.run(
                    "MATCH (p:Paper {id: $id}) "
                    "SET p.status = $status, p.updated_at = $updated_at "
                    f"REMOVE p.ingest_error {_AUTHORS_RETURN}",
                    {
                        "id": normalized_paper_id,
                        "status": status,
                        "updated_at": now,
                    },
                )
            else:
                updated = tx.run(
                    "MATCH (p:Paper {id: $id}) "
                    "SET p.status = $status, p.ingest_error = $ingest_error, "
                    f"p.updated_at = $updated_at {_AUTHORS_RETURN}",
                    {
                        "id": normalized_paper_id,
                        "status": status,
                        "ingest_error": normalized_error,
                        "updated_at": now,
                    },
                )
            return _record_from_node(updated[0]["paper"], authors=updated[0].get("authors"))

        return self._client.run_write(work)

    def update_pdf_blob(self, paper_id: str, pdf_blob: str) -> PaperRecord | None:
        """Record the content-addressed PDF blob key for a paper."""

        if not isinstance(paper_id, str) or not paper_id.strip():
            raise ValueError("paper_id must not be blank")
        if not isinstance(pdf_blob, str) or not pdf_blob.strip():
            raise ValueError("pdf_blob must not be blank")
        normalized_paper_id = paper_id.strip()
        normalized_blob = pdf_blob.strip()

        def work(tx: GraphTransaction) -> PaperRecord | None:
            rows = tx.run(
                "MATCH (p:Paper {id: $id}) "
                "SET p.pdf_blob = $pdf_blob, p.updated_at = $updated_at "
                f"{_AUTHORS_RETURN}",
                {
                    "id": normalized_paper_id,
                    "pdf_blob": normalized_blob,
                    "updated_at": _now(),
                },
            )
            if not rows:
                return None
            return _record_from_node(rows[0]["paper"], authors=rows[0].get("authors"))

        return self._client.run_write(work)

    def suggest_candidates(
        self,
        *,
        title: str | None,
        year: int | None = None,
        first_author: str | None = None,
        limit: int = 10,
    ) -> builtins.list[PaperRecord]:
        """Suggest potentially duplicate papers; never used by upsert/merge.

        Fuzzy candidates are suggestions only. They never create, update or
        merge papers; merging a stub is an explicit manual maintenance call to
        ``app.graph.merge.PaperMergeRepository.merge_stub`` (ADR 0016).
        """

        normalized_title = _clean_text(title)
        if normalized_title is None:
            return []
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_PAGE_SIZE:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE_SIZE}")
        normalized_title = " ".join(normalized_title.lower().split())
        normalized_author = _clean_text(first_author)
        query = f"""
        MATCH (p:Paper)
        WHERE p.title IS NOT NULL
          AND ($year IS NULL OR p.year = $year)
          AND (
            toLower(p.title) = $title
            OR toLower(p.title) CONTAINS $title
            OR $title CONTAINS toLower(p.title)
          )
          AND (
            $author IS NULL
            OR EXISTS {{
              MATCH (a:Author)-[r:AUTHORED]->(p)
              WHERE r.position = 0 AND toLower(a.name) CONTAINS $author
            }}
          )
        {_AUTHORS_RETURN}
        ORDER BY CASE WHEN toLower(p.title) = $title THEN 0 ELSE 1 END, p.id
        LIMIT $limit
        """
        parameters = {
            "title": normalized_title,
            "year": year,
            "author": normalized_author.lower() if normalized_author else None,
            "limit": limit,
        }

        def work(tx: GraphTransaction) -> builtins.list[PaperRecord]:
            rows = tx.run(query, parameters)
            return [_record_from_node(row["paper"], authors=row.get("authors")) for row in rows]

        return self._client.run_read(work)


# Singular class name for callers that prefer it; both instantiate the same class.
PaperRepository = PapersRepository
