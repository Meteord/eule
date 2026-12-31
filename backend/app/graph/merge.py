"""Explicit stub merge routine (ADR 0016).

Merging a stub paper into an existing paper is an internal maintenance
operation: there is no API endpoint and fuzzy candidate suggestions from
:meth:`PapersRepository.suggest_candidates` never invoke it. The merge runs in
a single transaction and returns a deterministic :class:`StubMergeSummary`.

Conflict policy
---------------
- Both nodes must be distinct ``Paper`` nodes. The source must have
  ``status = "stub"`` and the target a non-stub status.
- Non-empty target metadata always wins. Empty target metadata fields,
  canonical identifiers, ``external_ids`` entries and ``pdf_blob`` are filled
  from the stub. If a filled metadata field was manual on the stub, the target
  field becomes manual with the copied value; existing target
  ``manual_fields`` are never overwritten. Differing non-empty canonical
  identifiers abort with :class:`StubMergeConflictError`.
- The target keeps its derived structure, status, embeddings and source. The
  stub's derived structure is discarded after detaching notes on stub sections
  and figures to the target with ``detached_from_*`` context (same shape as a
  re-ingest detachment). Shared authors and authors carrying any other
  relationship are never deleted.
- Categories move and deduplicate. Ratings move, or for a user rating both
  papers keep the most recent ``created_at`` (ties keep the target); discarded
  ratings are reported in the summary. Notes ``PART_OF`` the stub are
  reparented with no conflict; notes on the target stay untouched; subnotes
  follow their parent.
- Citations retarget stub endpoints to the target and collapse colliding edges
  into one: ``manual`` beats ``parsed``, existing target context wins when both
  carry context, and missing context is filled from the other edge. Resulting
  self-loops between stub and target are dropped. Paper-to-paper citations
  (incoming and outgoing) and note-to-paper citations are handled.
- Any relationship type or node/relationship property on the stub/target or
  on the stub's derived sections, chunks and figures outside the explicit
  allowlists below aborts the merge instead of being silently dropped.
- Any failure rolls back the whole transaction, leaving both papers unchanged.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from app.graph.driver import GraphClient, GraphTransaction
from app.graph.papers import (
    EDITABLE_FIELDS,
    IDENTIFIER_FIELDS,
    PAPER_STATUSES,
    EditableField,
    _parse_manual_fields,
    encode_external_ids,
    normalize_arxiv_id,
    normalize_doi,
    normalize_openalex_id,
    normalize_zotero_key,
    parse_external_ids,
)
from app.graph.structure import DETACHED_SNAPSHOT_MAX_LENGTH

CitationSource = Literal["parsed", "manual"]
CitationKind = Literal["paper", "note"]
DetachedFromType = Literal["section", "figure"]
RatingWinner = Literal["stub", "target"]
RatingMergeReason = Literal["stub_newer", "target_newer", "tie_keeps_target"]

CITATION_SOURCES: tuple[CitationSource, ...] = ("parsed", "manual")

_IDENTIFIER_NORMALIZERS = {
    "doi": normalize_doi,
    "arxiv_id": normalize_arxiv_id,
    "openalex_id": normalize_openalex_id,
    "zotero_key": normalize_zotero_key,
}

# Every relationship type/direction/label signature allowed to touch a Paper
# node participating in a merge. Anything else aborts the merge.
_PAPER_ALLOWED_SIGNATURES: frozenset[tuple[str, str, str]] = frozenset(
    {
        ("AUTHORED", "Author", "Paper"),
        ("RATED", "User", "Paper"),
        ("PART_OF", "Note", "Paper"),
        ("CITES", "Paper", "Paper"),
        ("CITES", "Note", "Paper"),
        ("IN_CATEGORY", "Paper", "Category"),
        ("HAS_SECTION", "Paper", "Section"),
        ("HAS_FIGURE", "Paper", "Figure"),
    }
)
_PAPER_ALLOWED_PROPERTIES: dict[str, frozenset[str]] = {
    "AUTHORED": frozenset({"position"}),
    "RATED": frozenset({"relevance", "created_at"}),
    "PART_OF": frozenset(),
    "CITES": frozenset({"source", "context"}),
    "IN_CATEGORY": frozenset(),
    "HAS_SECTION": frozenset({"order"}),
    "HAS_FIGURE": frozenset({"order"}),
}

# Relationships allowed on derived Section/Chunk/Figure nodes of the stub. All
# of them are either checked by the paper allowlist above or consumed by note
# detachment before the derived nodes are deleted.
_DERIVED_ALLOWED_SIGNATURES: frozenset[tuple[str, str, str]] = frozenset(
    {
        ("HAS_SECTION", "Paper", "Section"),
        ("HAS_CHUNK", "Section", "Chunk"),
        ("HAS_FIGURE", "Paper", "Figure"),
        ("PART_OF", "Note", "Section"),
        ("PART_OF", "Note", "Figure"),
    }
)
_DERIVED_ALLOWED_PROPERTIES: dict[str, frozenset[str]] = {
    "HAS_SECTION": frozenset({"order"}),
    "HAS_CHUNK": frozenset({"order"}),
    "HAS_FIGURE": frozenset({"order"}),
    "PART_OF": frozenset(),
}

# Node properties allowed on the merged papers and the stub's derived nodes.
# Embedding properties are modeled on Paper/Chunk/Figure (and allowed on all
# known labels for forward compatibility); unknown node properties abort so a
# merge cannot silently discard data it does not understand.
_EMBEDDING_PROPERTY_PATTERN = re.compile(r"^emb_[A-Za-z0-9_]+$")
_PAPER_NODE_LABELS: frozenset[str] = frozenset({"Paper"})
_DERIVED_NODE_LABELS: frozenset[str] = frozenset({"Section", "Chunk", "Figure"})
_NODE_ALLOWED_PROPERTIES: dict[str, frozenset[str]] = {
    "Paper": frozenset(
        {
            "id",
            "title",
            "venue",
            "year",
            "abstract",
            "type",
            "manual_fields",
            "auto_title",
            "auto_venue",
            "auto_year",
            "auto_abstract",
            "doi",
            "arxiv_id",
            "openalex_id",
            "zotero_key",
            "external_ids",
            "status",
            "source",
            "pdf_blob",
            "ingest_error",
            "created_at",
            "updated_at",
            "embedding_meta",
        }
    ),
    "Section": frozenset({"id", "title", "kind", "order", "embedding_meta"}),
    "Chunk": frozenset(
        {
            "id",
            "text",
            "order",
            "token_count",
            "char_start",
            "char_end",
            "embedding_meta",
        }
    ),
    "Figure": frozenset(
        {
            "id",
            "label",
            "caption",
            "ocr_text",
            "page",
            "bbox",
            "image_blob",
            "order",
            "embedding_meta",
        }
    ),
}

_MERGE_PAPER_RELATIONSHIPS_QUERY = """
MATCH (p:Paper) WHERE p.id IN $paper_ids
MATCH (p)-[r]-()
WITH DISTINCT elementId(r) AS rel_id, r
RETURN rel_id,
       type(r) AS rel_type,
       labels(startNode(r)) AS start_labels,
       startNode(r).id AS start_id,
       labels(endNode(r)) AS end_labels,
       endNode(r).id AS end_id,
       properties(r) AS props
ORDER BY rel_id
"""

_MERGE_DERIVED_RELATIONSHIPS_QUERY = """
MATCH (n) WHERE n.id IN $node_ids
MATCH (n)-[r]-()
WITH DISTINCT elementId(r) AS rel_id, r
RETURN rel_id,
       type(r) AS rel_type,
       labels(startNode(r)) AS start_labels,
       startNode(r).id AS start_id,
       labels(endNode(r)) AS end_labels,
       endNode(r).id AS end_id,
       properties(r) AS props
ORDER BY rel_id
"""

_CITATIONS_QUERY = """
MATCH (a)-[r:CITES]->(b)
WHERE (a:Paper AND a.id IN $paper_ids)
   OR (b:Paper AND b.id IN $paper_ids)
RETURN elementId(r) AS rel_id,
       labels(a) AS start_labels,
       a.id AS start_id,
       labels(b) AS end_labels,
       b.id AS end_id,
       properties(r) AS props
ORDER BY rel_id
"""


class StubMergeValidationError(ValueError):
    """Raised for invalid merge arguments or invalid stub/target node states."""

    def __init__(self, message: str, details: Mapping[str, Any] | None = None) -> None:
        self.details = dict(details or {})
        super().__init__(message)


class StubMergeTargetNotFoundError(LookupError):
    """Raised when ``stub_id`` or ``target_id`` does not resolve to any node."""

    def __init__(self, role: str, node_id: str) -> None:
        self.role = role
        self.node_id = node_id
        self.details = {"role": role, "id": node_id}
        super().__init__(f"{role.capitalize()} paper not found: {node_id}")


class StubMergeConflictError(RuntimeError):
    """Raised when both papers carry different non-empty canonical identifiers."""

    def __init__(self, conflicts: Mapping[str, Mapping[str, Any]]) -> None:
        self.conflicts = {
            identifier: dict(values) for identifier, values in sorted(conflicts.items())
        }
        self.details = {"identifiers": self.conflicts}
        summary = ", ".join(
            f"{identifier}: stub={values.get('stub')!r} target={values.get('target')!r}"
            for identifier, values in self.conflicts.items()
        )
        super().__init__(f"Stub merge identifier conflict ({summary})")


class StubMergeUnsupportedRelationshipError(RuntimeError):
    """Raised when an unknown relationship type or property would be lost."""

    def __init__(self, message: str, details: Mapping[str, Any] | None = None) -> None:
        self.details = dict(details or {})
        super().__init__(message)


class StubMergeUnsupportedNodePropertyError(StubMergeUnsupportedRelationshipError):
    """Raised when a node property outside the merge allowlist would be lost."""


@dataclass(frozen=True, slots=True)
class RatingEdge:
    """Properties of one ``(:User)-[:RATED]->(:Paper)`` relationship."""

    relevance: int
    created_at: str


@dataclass(frozen=True, slots=True)
class DiscardedRating:
    """A rating edge discarded while resolving a same-user rating conflict."""

    user_id: str
    relevance: int
    created_at: str
    reason: RatingMergeReason
    kept_relevance: int
    kept_created_at: str


@dataclass(frozen=True, slots=True)
class RatingMergeDecision:
    """Outcome of comparing a stub rating with an existing target rating."""

    winner: RatingWinner
    reason: RatingMergeReason


@dataclass(frozen=True, slots=True)
class DetachedNote:
    """A note detached from a stub section/figure and reparented to the target."""

    note_id: str
    detached_from_type: DetachedFromType
    detached_from_id: str
    detached_from_label: str
    detached_from_snapshot: str


@dataclass(frozen=True, slots=True)
class CitationProperties:
    """Resolved properties of one citation edge."""

    source: CitationSource = "parsed"
    context: str | None = None


@dataclass(frozen=True, slots=True)
class CitationChange:
    """A citation edge reported in a merge summary.

    ``citing_id``/``cited_id`` are the endpoint ids *after* retargeting the
    stub to the target, so a dropped self-loop has both ids equal to the
    target paper id. For note citations ``citing_id`` is the note id.
    """

    kind: CitationKind
    citing_id: str
    cited_id: str
    source: CitationSource = "parsed"
    context: str | None = None


@dataclass(frozen=True, slots=True)
class DiscardedStructure:
    """Derived stub structure removed by the merge."""

    section_ids: tuple[str, ...] = ()
    chunk_ids: tuple[str, ...] = ()
    figure_ids: tuple[str, ...] = ()
    author_edge_ids: tuple[str, ...] = ()
    deleted_author_ids: tuple[str, ...] = ()
    preserved_author_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class StubMergeSummary:
    """Deterministic report of everything a stub merge moved or discarded.

    All item tuples are sorted. ``metadata_filled`` lists effective metadata
    fields taken from the stub; ``identifiers_filled`` and
    ``external_ids_filled`` list identifier properties/map keys taken from the
    stub; ``manual_fields`` is the resulting target ``manual_fields`` and
    ``manual_fields_added`` are the fields newly protected because the copied
    stub field was manual. ``categories_moved`` and ``categories_deduplicated``
    list category ids. ``ratings_moved``/``ratings_merged`` list user ids;
    ``ratings_discarded`` details the losing rating when a user rated both
    papers. ``notes_reparented``/``notes_deduplicated`` list note ids;
    ``notes_detached`` records notes detached from stub anchors. Citation
    tuples report moved, deduplicated (colliding) and dropped (self-loop)
    edges. ``structure_discarded`` lists the removed derived stub structure.
    """

    stub_id: str
    target_id: str
    metadata_filled: tuple[EditableField, ...] = ()
    identifiers_filled: tuple[str, ...] = ()
    external_ids_filled: tuple[str, ...] = ()
    pdf_blob_filled: bool = False
    manual_fields: tuple[EditableField, ...] = ()
    manual_fields_added: tuple[EditableField, ...] = ()
    categories_moved: tuple[str, ...] = ()
    categories_deduplicated: tuple[str, ...] = ()
    ratings_moved: tuple[str, ...] = ()
    ratings_merged: tuple[str, ...] = ()
    ratings_discarded: tuple[DiscardedRating, ...] = ()
    notes_reparented: tuple[str, ...] = ()
    notes_deduplicated: tuple[str, ...] = ()
    notes_detached: tuple[DetachedNote, ...] = ()
    citations_moved: tuple[CitationChange, ...] = ()
    citations_deduplicated: tuple[CitationChange, ...] = ()
    citations_dropped: tuple[CitationChange, ...] = ()
    structure_discarded: DiscardedStructure = field(default_factory=DiscardedStructure)


@dataclass(frozen=True, slots=True)
class MetadataMergePlan:
    """Property updates and summary data for merging stub metadata."""

    updates: dict[str, Any] = field(default_factory=dict)
    metadata_filled: tuple[EditableField, ...] = ()
    identifiers_filled: tuple[str, ...] = ()
    external_ids_filled: tuple[str, ...] = ()
    pdf_blob_filled: bool = False
    manual_fields: tuple[EditableField, ...] = ()
    manual_fields_added: tuple[EditableField, ...] = ()


@dataclass(frozen=True, slots=True)
class _PaperNode:
    labels: frozenset[str]
    props: dict[str, Any]


@dataclass(frozen=True, slots=True)
class _SectionNode:
    id: str
    title: str | None
    kind: str | None


@dataclass(frozen=True, slots=True)
class _FigureNode:
    id: str
    label: str | None
    caption: str | None
    ocr_text: str | None


@dataclass(frozen=True, slots=True)
class _CitationRow:
    rel_id: str
    start_labels: frozenset[str]
    start_id: str
    end_labels: frozenset[str]
    end_id: str
    properties: CitationProperties


class StubMergeRepositoryProtocol(Protocol):
    """Repository interface for the internal stub merge operation."""

    def merge_stub(self, stub_id: str, target_id: str) -> StubMergeSummary: ...


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _normalize_id(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise StubMergeValidationError(f"{field_name} must be a string", {"field": field_name})
    cleaned = value.strip()
    if not cleaned:
        raise StubMergeValidationError(f"{field_name} must not be blank", {"field": field_name})
    return cleaned


def _is_non_empty(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return True


def _is_present_metadata(field_name: str, value: Any) -> bool:
    if field_name == "year":
        return isinstance(value, int) and not isinstance(value, bool) and value > 0
    return _is_non_empty(value)


def _normalize_identifier(identifier: str, value: Any) -> str | None:
    if value is None:
        return None
    normalizer = _IDENTIFIER_NORMALIZERS[identifier]
    return normalizer(str(value))


def find_identifier_conflicts(
    stub: Mapping[str, Any], target: Mapping[str, Any]
) -> dict[str, dict[str, str]]:
    """Return differing non-empty canonical identifiers keyed by field name."""

    conflicts: dict[str, dict[str, str]] = {}
    for identifier in IDENTIFIER_FIELDS:
        stub_value = _normalize_identifier(identifier, stub.get(identifier))
        target_value = _normalize_identifier(identifier, target.get(identifier))
        if stub_value is not None and target_value is not None and stub_value != target_value:
            conflicts[identifier] = {"stub": stub_value, "target": target_value}
    return conflicts


def plan_metadata_merge(stub: Mapping[str, Any], target: Mapping[str, Any]) -> MetadataMergePlan:
    """Compute target metadata updates according to the ADR 0016 fill rules.

    Raises :class:`StubMergeConflictError` when canonical identifiers differ.
    """

    conflicts = find_identifier_conflicts(stub, target)
    if conflicts:
        raise StubMergeConflictError(conflicts)

    stub_manual_set = set(_parse_manual_fields(stub.get("manual_fields")))
    target_manual_set = set(_parse_manual_fields(target.get("manual_fields")))
    updates: dict[str, Any] = {}
    metadata_filled: list[EditableField] = []
    manual_fields_added: list[EditableField] = []

    for field_name in EDITABLE_FIELDS:
        target_value = target.get(field_name)
        stub_value = stub.get(field_name)
        if _is_present_metadata(field_name, target_value):
            continue
        if not _is_present_metadata(field_name, stub_value):
            continue

        updates[field_name] = stub_value
        metadata_filled.append(field_name)
        auto_name = f"auto_{field_name}"
        if not _is_present_metadata(field_name, target.get(auto_name)):
            stub_auto = stub.get(auto_name)
            if _is_present_metadata(field_name, stub_auto):
                updates[auto_name] = stub_auto
            elif field_name not in stub_manual_set:
                # Keep the effective/automatic invariant when a stub carries
                # only the effective value.
                updates[auto_name] = stub_value

        if field_name in stub_manual_set:
            if field_name not in target_manual_set:
                manual_fields_added.append(field_name)
            target_manual_set.add(field_name)

    identifiers_filled: list[str] = []
    for identifier in IDENTIFIER_FIELDS:
        target_value = _normalize_identifier(identifier, target.get(identifier))
        stub_value = _normalize_identifier(identifier, stub.get(identifier))
        if target_value is None and stub_value is not None:
            updates[identifier] = stub_value
            identifiers_filled.append(identifier)

    stub_external = parse_external_ids(stub.get("external_ids"))
    target_external = parse_external_ids(target.get("external_ids"))
    merged_external = dict(target_external)
    external_ids_filled: list[str] = []
    for raw_key in sorted(stub_external, key=str):
        key = str(raw_key)
        stub_value = stub_external[raw_key]
        if key in merged_external and _is_non_empty(merged_external[key]):
            continue
        if _is_non_empty(stub_value):
            merged_external[key] = stub_value
            external_ids_filled.append(key)
    if merged_external != target_external:
        updates["external_ids"] = merged_external

    pdf_blob_filled = False
    if not _is_non_empty(target.get("pdf_blob")) and _is_non_empty(stub.get("pdf_blob")):
        updates["pdf_blob"] = stub["pdf_blob"]
        pdf_blob_filled = True

    manual_fields = tuple(name for name in EDITABLE_FIELDS if name in target_manual_set)
    updates["manual_fields"] = list(manual_fields)

    return MetadataMergePlan(
        updates=updates,
        metadata_filled=tuple(metadata_filled),
        identifiers_filled=tuple(identifiers_filled),
        external_ids_filled=tuple(external_ids_filled),
        pdf_blob_filled=pdf_blob_filled,
        manual_fields=manual_fields,
        manual_fields_added=tuple(manual_fields_added),
    )


def _clean_context(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _citation_source_from_props(props: Mapping[str, Any]) -> CitationSource:
    source = props.get("source")
    if source == "manual":
        return "manual"
    return "parsed"


def citation_properties_from_props(props: Mapping[str, Any]) -> CitationProperties:
    """Convert stored citation relationship properties to a typed value."""

    return CitationProperties(
        source=_citation_source_from_props(props),
        context=_clean_context(props.get("context")),
    )


def resolve_citation_properties(
    target: CitationProperties | None, stub: CitationProperties
) -> CitationProperties:
    """Merge citation edge properties: manual wins, target context wins/fills."""

    if target is None:
        return CitationProperties(source=stub.source, context=stub.context)
    source: CitationSource = (
        "manual" if target.source == "manual" or stub.source == "manual" else "parsed"
    )
    context = target.context if _clean_context(target.context) is not None else stub.context
    return CitationProperties(source=source, context=_clean_context(context))


def _fold_citation_properties(properties: list[CitationProperties]) -> CitationProperties:
    ordered = sorted(
        properties,
        key=lambda item: (item.source, item.context or ""),
    )
    folded = ordered[0]
    for item in ordered[1:]:
        folded = resolve_citation_properties(folded, item)
    return folded


def _parse_timestamp(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def decide_rating_winner(stub: RatingEdge, target: RatingEdge) -> RatingMergeDecision:
    """Compare same-user ratings; newest ``created_at`` wins, ties keep target."""

    stub_time = _parse_timestamp(stub.created_at)
    target_time = _parse_timestamp(target.created_at)
    if stub_time is not None and target_time is not None:
        if stub_time > target_time:
            return RatingMergeDecision(winner="stub", reason="stub_newer")
        if stub_time < target_time:
            return RatingMergeDecision(winner="target", reason="target_newer")
        return RatingMergeDecision(winner="target", reason="tie_keeps_target")
    if stub.created_at > target.created_at:
        return RatingMergeDecision(winner="stub", reason="stub_newer")
    if stub.created_at < target.created_at:
        return RatingMergeDecision(winner="target", reason="target_newer")
    return RatingMergeDecision(winner="target", reason="tie_keeps_target")


def _snapshot_text(value: str) -> str:
    collapsed = " ".join(value.split())
    if len(collapsed) <= DETACHED_SNAPSHOT_MAX_LENGTH:
        return collapsed
    return collapsed[: DETACHED_SNAPSHOT_MAX_LENGTH - 3].rstrip() + "..."


def _optional_row_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _load_paper_node(tx: GraphTransaction, node_id: str, role: str) -> _PaperNode:
    rows = tx.run(
        "MATCH (n) WHERE n.id = $id RETURN labels(n) AS labels, properties(n) AS props",
        {"id": node_id},
    )
    if not rows:
        raise StubMergeTargetNotFoundError(role, node_id)
    papers: list[_PaperNode] = []
    non_paper_labels: set[str] = set()
    for row in rows:
        labels = frozenset(str(label) for label in (row["labels"] or []))
        if "Paper" in labels:
            papers.append(_PaperNode(labels=labels, props=dict(row["props"] or {})))
        else:
            non_paper_labels.update(labels)
    if not papers:
        raise StubMergeValidationError(
            f"{role.capitalize()} node is not a Paper",
            {"role": role, "id": node_id, "labels": sorted(non_paper_labels)},
        )
    if len(papers) > 1:
        raise StubMergeValidationError(
            f"Multiple Paper nodes found for {role} id",
            {"role": role, "id": node_id},
        )
    return papers[0]


def _validate_statuses(stub_props: Mapping[str, Any], target_props: Mapping[str, Any]) -> None:
    stub_status = stub_props.get("status")
    if stub_status != "stub":
        raise StubMergeValidationError(
            "Stub source must have status 'stub'",
            {"status": stub_status},
        )
    target_status = target_props.get("status")
    if target_status == "stub" or target_status not in PAPER_STATUSES:
        raise StubMergeValidationError(
            "Target paper must have a non-stub status",
            {"status": target_status},
        )


def _validate_allowlisted_rows(
    rows: list[Any],
    *,
    allowed_signatures: frozenset[tuple[str, str, str]],
    allowed_properties: Mapping[str, frozenset[str]],
    scope: str,
) -> None:
    for row in rows:
        rel_type = str(row["rel_type"])
        start_labels = {str(label) for label in (row["start_labels"] or [])}
        end_labels = {str(label) for label in (row["end_labels"] or [])}
        props = dict(row["props"] or {})

        matched_signature = any(
            rel_type == expected_type
            and expected_start in start_labels
            and expected_end in end_labels
            for expected_type, expected_start, expected_end in allowed_signatures
        )
        details = {
            "scope": scope,
            "relationship_type": rel_type,
            "start": {"id": row.get("start_id"), "labels": sorted(start_labels)},
            "end": {"id": row.get("end_id"), "labels": sorted(end_labels)},
            "properties": sorted(str(key) for key in props),
        }
        if not matched_signature:
            raise StubMergeUnsupportedRelationshipError(
                f"Unsupported relationship type in stub merge: {rel_type}",
                details,
            )

        allowed_keys = set(allowed_properties[rel_type])
        if rel_type == "CITES" and "Note" in start_labels:
            # Note citations carry only source (ADR 0004/0005).
            allowed_keys = {"source"}
        unexpected_props = sorted(set(props) - allowed_keys)
        if unexpected_props:
            details["unexpected_properties"] = unexpected_props
            raise StubMergeUnsupportedRelationshipError(
                f"Unsupported property on {rel_type} relationship in stub merge: "
                f"{', '.join(unexpected_props)}",
                details,
            )
        if rel_type == "CITES":
            source = props.get("source")
            if source is not None and source not in CITATION_SOURCES:
                details["source"] = source
                raise StubMergeUnsupportedRelationshipError(
                    f"Unsupported citation source in stub merge: {source!r}",
                    details,
                )


def _validate_relationships(
    tx: GraphTransaction,
    stub_id: str,
    target_id: str,
    *,
    derived_node_ids: list[str],
) -> None:
    paper_rows = tx.run(
        _MERGE_PAPER_RELATIONSHIPS_QUERY,
        {"paper_ids": [stub_id, target_id]},
    )
    _validate_allowlisted_rows(
        paper_rows,
        allowed_signatures=_PAPER_ALLOWED_SIGNATURES,
        allowed_properties=_PAPER_ALLOWED_PROPERTIES,
        scope="paper",
    )
    if derived_node_ids:
        derived_rows = tx.run(
            _MERGE_DERIVED_RELATIONSHIPS_QUERY,
            {"node_ids": derived_node_ids},
        )
        _validate_allowlisted_rows(
            derived_rows,
            allowed_signatures=_DERIVED_ALLOWED_SIGNATURES,
            allowed_properties=_DERIVED_ALLOWED_PROPERTIES,
            scope="stub_derived",
        )


def _validate_node_properties(
    labels: frozenset[str],
    props: Mapping[str, Any],
    *,
    allowed_labels: frozenset[str],
    scope: str,
    node_id: Any,
) -> None:
    known_labels = [label for label in labels if label in allowed_labels]
    if not known_labels:
        return
    allowed = set().union(*(_NODE_ALLOWED_PROPERTIES[label] for label in known_labels))
    unexpected = sorted(
        str(key)
        for key in props
        if str(key) not in allowed and not _EMBEDDING_PROPERTY_PATTERN.fullmatch(str(key))
    )
    if unexpected:
        raise StubMergeUnsupportedNodePropertyError(
            f"Unsupported node property in stub merge: {', '.join(unexpected)}",
            {
                "scope": scope,
                "id": node_id,
                "labels": sorted(labels),
                "properties": unexpected,
            },
        )


def _validate_paper_node_properties(stub_node: _PaperNode, target_node: _PaperNode) -> None:
    _validate_node_properties(
        stub_node.labels,
        stub_node.props,
        allowed_labels=_PAPER_NODE_LABELS,
        scope="stub",
        node_id=stub_node.props.get("id"),
    )
    _validate_node_properties(
        target_node.labels,
        target_node.props,
        allowed_labels=_PAPER_NODE_LABELS,
        scope="target",
        node_id=target_node.props.get("id"),
    )


def _validate_derived_node_properties(tx: GraphTransaction, derived_node_ids: list[str]) -> None:
    if not derived_node_ids:
        return
    rows = tx.run(
        "MATCH (n) WHERE n.id IN $node_ids "
        "RETURN n.id AS id, labels(n) AS labels, properties(n) AS props "
        "ORDER BY id",
        {"node_ids": derived_node_ids},
    )
    for row in rows:
        labels = frozenset(str(label) for label in (row["labels"] or []))
        _validate_node_properties(
            labels,
            dict(row["props"] or {}),
            allowed_labels=_DERIVED_NODE_LABELS,
            scope="stub_derived",
            node_id=row.get("id"),
        )


def _category_ids(tx: GraphTransaction, paper_id: str) -> tuple[str, ...]:
    rows = tx.run(
        "MATCH (:Paper {id: $paper_id})-[:IN_CATEGORY]->(c:Category) "
        "RETURN DISTINCT c.id AS category_id ORDER BY category_id",
        {"paper_id": paper_id},
    )
    return tuple(
        sorted(str(row["category_id"]) for row in rows if row.get("category_id") is not None)
    )


def _rating_edges(tx: GraphTransaction, paper_id: str) -> dict[str, RatingEdge]:
    rows = tx.run(
        "MATCH (u:User)-[r:RATED]->(:Paper {id: $paper_id}) "
        "RETURN u.id AS user_id, r.relevance AS relevance, r.created_at AS created_at "
        "ORDER BY u.id, r.created_at, r.relevance",
        {"paper_id": paper_id},
    )
    ratings: dict[str, RatingEdge] = {}
    for row in rows:
        if row.get("user_id") is None:
            continue
        ratings[str(row["user_id"])] = RatingEdge(
            relevance=int(row["relevance"]),
            created_at=str(row.get("created_at") or ""),
        )
    return ratings


def _direct_stub_notes(
    tx: GraphTransaction, stub_id: str, target_id: str
) -> list[tuple[str, bool]]:
    rows = tx.run(
        "MATCH (n:Note)-[r:PART_OF]->(:Paper {id: $stub_id}) "
        "WITH DISTINCT n "
        "OPTIONAL MATCH (n)-[t:PART_OF]->(:Paper {id: $target_id}) "
        "RETURN n.id AS note_id, count(t) > 0 AS on_target "
        "ORDER BY note_id",
        {"stub_id": stub_id, "target_id": target_id},
    )
    return [
        (str(row["note_id"]), bool(row["on_target"]))
        for row in rows
        if row.get("note_id") is not None
    ]


def _stub_sections(tx: GraphTransaction, stub_id: str) -> list[_SectionNode]:
    rows = tx.run(
        "MATCH (:Paper {id: $stub_id})-[:HAS_SECTION]->(s:Section) "
        "RETURN s.id AS id, s.title AS title, s.kind AS kind ORDER BY s.id",
        {"stub_id": stub_id},
    )
    return [
        _SectionNode(
            id=str(row["id"]),
            title=_optional_row_text(row.get("title")),
            kind=_optional_row_text(row.get("kind")),
        )
        for row in rows
        if row.get("id") is not None
    ]


def _stub_figures(tx: GraphTransaction, stub_id: str) -> list[_FigureNode]:
    rows = tx.run(
        "MATCH (:Paper {id: $stub_id})-[:HAS_FIGURE]->(f:Figure) "
        "RETURN f.id AS id, f.label AS label, f.caption AS caption, "
        "f.ocr_text AS ocr_text ORDER BY f.id",
        {"stub_id": stub_id},
    )
    return [
        _FigureNode(
            id=str(row["id"]),
            label=_optional_row_text(row.get("label")),
            caption=_optional_row_text(row.get("caption")),
            ocr_text=_optional_row_text(row.get("ocr_text")),
        )
        for row in rows
        if row.get("id") is not None
    ]


def _stub_chunk_ids(tx: GraphTransaction, stub_id: str) -> tuple[str, ...]:
    rows = tx.run(
        "MATCH (:Paper {id: $stub_id})-[:HAS_SECTION]->(:Section)"
        "-[:HAS_CHUNK]->(c:Chunk) "
        "RETURN DISTINCT c.id AS id ORDER BY id",
        {"stub_id": stub_id},
    )
    return tuple(sorted(str(row["id"]) for row in rows if row.get("id") is not None))


def _stub_author_ids(tx: GraphTransaction, stub_id: str) -> tuple[str, ...]:
    rows = tx.run(
        "MATCH (a:Author)-[:AUTHORED]->(:Paper {id: $stub_id}) "
        "RETURN DISTINCT a.id AS id ORDER BY id",
        {"stub_id": stub_id},
    )
    return tuple(sorted(str(row["id"]) for row in rows if row.get("id") is not None))


def _detachment_plan(
    tx: GraphTransaction,
    stub_id: str,
    sections: list[_SectionNode],
    figures: list[_FigureNode],
) -> list[DetachedNote]:
    section_by_id = {section.id: section for section in sections}
    figure_by_id = {figure.id: figure for figure in figures}
    entries: list[DetachedNote] = []

    section_note_rows = tx.run(
        "MATCH (n:Note)-[:PART_OF]->(s:Section)<-[:HAS_SECTION]-(:Paper {id: $stub_id}) "
        "RETURN DISTINCT n.id AS note_id, s.id AS anchor_id "
        "ORDER BY note_id, anchor_id",
        {"stub_id": stub_id},
    )
    for row in section_note_rows:
        note_id = row.get("note_id")
        anchor_id = row.get("anchor_id")
        if note_id is None or anchor_id is None:
            continue
        section = section_by_id.get(str(anchor_id))
        if section is None:
            continue
        title = section.title or ""
        kind = section.kind or ""
        snapshot = _snapshot_text(f"{kind}: {title}" if (kind or title) else "")
        entries.append(
            DetachedNote(
                note_id=str(note_id),
                detached_from_type="section",
                detached_from_id=section.id,
                detached_from_label=title,
                detached_from_snapshot=snapshot,
            )
        )

    figure_note_rows = tx.run(
        "MATCH (n:Note)-[:PART_OF]->(f:Figure)<-[:HAS_FIGURE]-(:Paper {id: $stub_id}) "
        "RETURN DISTINCT n.id AS note_id, f.id AS anchor_id "
        "ORDER BY note_id, anchor_id",
        {"stub_id": stub_id},
    )
    for row in figure_note_rows:
        note_id = row.get("note_id")
        anchor_id = row.get("anchor_id")
        if note_id is None or anchor_id is None:
            continue
        figure = figure_by_id.get(str(anchor_id))
        if figure is None:
            continue
        label = figure.label or figure.caption or ""
        snapshot_source = figure.caption or figure.ocr_text or figure.label or ""
        entries.append(
            DetachedNote(
                note_id=str(note_id),
                detached_from_type="figure",
                detached_from_id=figure.id,
                detached_from_label=label,
                detached_from_snapshot=_snapshot_text(snapshot_source),
            )
        )

    entries.sort(key=lambda item: (item.note_id, item.detached_from_type, item.detached_from_id))
    return entries


def _citation_rows(tx: GraphTransaction, stub_id: str, target_id: str) -> list[_CitationRow]:
    rows = tx.run(_CITATIONS_QUERY, {"paper_ids": [stub_id, target_id]})
    result: list[_CitationRow] = []
    for row in rows:
        result.append(
            _CitationRow(
                rel_id=str(row["rel_id"]),
                start_labels=frozenset(str(label) for label in (row["start_labels"] or [])),
                start_id=str(row["start_id"]),
                end_labels=frozenset(str(label) for label in (row["end_labels"] or [])),
                end_id=str(row["end_id"]),
                properties=citation_properties_from_props(dict(row["props"] or {})),
            )
        )
    return result


def _citation_sort_key(change: CitationChange) -> tuple[str, str, str, str, str]:
    return (
        change.kind,
        change.citing_id,
        change.cited_id,
        change.source,
        change.context or "",
    )


def _plan_citations(
    rows: list[_CitationRow], stub_id: str, target_id: str
) -> tuple[
    dict[tuple[CitationKind, str, str], list[_CitationRow]],
    dict[tuple[CitationKind, str, str], list[_CitationRow]],
    list[CitationChange],
]:
    existing_target: dict[tuple[CitationKind, str, str], list[_CitationRow]] = {}
    stub_by_key: dict[tuple[CitationKind, str, str], list[_CitationRow]] = {}
    dropped: list[CitationChange] = []

    for row in rows:
        is_stub_start = "Paper" in row.start_labels and row.start_id == stub_id
        is_stub_end = "Paper" in row.end_labels and row.end_id == stub_id
        if not (is_stub_start or is_stub_end):
            if "Note" in row.start_labels:
                key: tuple[CitationKind, str, str] = ("note", row.start_id, row.end_id)
            else:
                key = ("paper", row.start_id, row.end_id)
            existing_target.setdefault(key, []).append(row)
            continue

        if "Note" in row.start_labels:
            if row.end_id != target_id:
                key = ("note", row.start_id, target_id)
                stub_by_key.setdefault(key, []).append(row)
            continue

        citing_id = target_id if row.start_id == stub_id else row.start_id
        cited_id = target_id if row.end_id == stub_id else row.end_id
        if citing_id == cited_id:
            dropped.append(
                CitationChange(
                    kind="paper",
                    citing_id=citing_id,
                    cited_id=cited_id,
                    source=row.properties.source,
                    context=row.properties.context,
                )
            )
            continue
        key = ("paper", citing_id, cited_id)
        stub_by_key.setdefault(key, []).append(row)

    return stub_by_key, existing_target, dropped


def _write_citations(
    tx: GraphTransaction,
    stub_id: str,
    target_id: str,
    rows: list[_CitationRow],
) -> tuple[
    tuple[CitationChange, ...],
    tuple[CitationChange, ...],
    tuple[CitationChange, ...],
]:
    stub_by_key, existing_target, dropped = _plan_citations(rows, stub_id, target_id)
    stub_rows = [
        row
        for row in rows
        if ("Paper" in row.start_labels and row.start_id == stub_id)
        or ("Paper" in row.end_labels and row.end_id == stub_id)
    ]
    delete_rel_ids = [row.rel_id for row in stub_rows]

    moved: list[CitationChange] = []
    deduplicated: list[CitationChange] = []
    final_edges: list[tuple[tuple[CitationKind, str, str], CitationProperties]] = []

    for key in sorted(stub_by_key):
        stub_group = stub_by_key[key]
        existing_group = existing_target.get(key, [])
        stub_props = _fold_citation_properties([row.properties for row in stub_group])
        existing_props = (
            _fold_citation_properties([row.properties for row in existing_group])
            if existing_group
            else None
        )
        final_props = resolve_citation_properties(existing_props, stub_props)
        change = CitationChange(
            kind=key[0],
            citing_id=key[1],
            cited_id=key[2],
            source=final_props.source,
            context=final_props.context,
        )
        if existing_group:
            deduplicated.append(change)
            delete_rel_ids.extend(row.rel_id for row in existing_group)
        else:
            moved.append(change)
        final_edges.append((key, final_props))

    delete_rel_ids = list(dict.fromkeys(delete_rel_ids))
    if delete_rel_ids:
        tx.run(
            "MATCH ()-[r:CITES]->() WHERE elementId(r) IN $rel_ids DELETE r",
            {"rel_ids": delete_rel_ids},
        )

    for key, props in final_edges:
        payload: dict[str, Any] = {"source": props.source}
        if props.context is not None:
            payload["context"] = props.context
        kind, citing_id, cited_id = key
        if kind == "note":
            tx.run(
                "MATCH (n:Note {id: $citing_id}), (p:Paper {id: $cited_id}) "
                "CREATE (n)-[r:CITES]->(p) SET r += $props",
                {"citing_id": citing_id, "cited_id": cited_id, "props": payload},
            )
        else:
            tx.run(
                "MATCH (a:Paper {id: $citing_id}), (b:Paper {id: $cited_id}) "
                "CREATE (a)-[r:CITES]->(b) SET r += $props",
                {"citing_id": citing_id, "cited_id": cited_id, "props": payload},
            )

    return (
        tuple(sorted(moved, key=_citation_sort_key)),
        tuple(sorted(deduplicated, key=_citation_sort_key)),
        tuple(sorted(dropped, key=_citation_sort_key)),
    )


class PaperMergeRepository:
    """Neo4j-backed implementation of the explicit stub merge operation."""

    def __init__(self, client: GraphClient) -> None:
        self._client = client

    def merge_stub(self, stub_id: str, target_id: str) -> StubMergeSummary:
        """Merge the stub paper into the target paper in one transaction."""

        normalized_stub = _normalize_id(stub_id, "stub_id")
        normalized_target = _normalize_id(target_id, "target_id")
        if normalized_stub == normalized_target:
            raise StubMergeValidationError(
                "A paper cannot be merged into itself",
                {"stub_id": normalized_stub, "target_id": normalized_target},
            )

        return self._client.run_write(
            lambda tx: self._merge_in_transaction(tx, normalized_stub, normalized_target)
        )

    def _merge_in_transaction(
        self, tx: GraphTransaction, stub_id: str, target_id: str
    ) -> StubMergeSummary:
        stub_node = _load_paper_node(tx, stub_id, "stub")
        target_node = _load_paper_node(tx, target_id, "target")
        stub_props = stub_node.props
        target_props = target_node.props
        _validate_statuses(stub_props, target_props)
        _validate_paper_node_properties(stub_node, target_node)
        metadata_plan = plan_metadata_merge(stub_props, target_props)

        sections = _stub_sections(tx, stub_id)
        figures = _stub_figures(tx, stub_id)
        chunk_ids = _stub_chunk_ids(tx, stub_id)
        derived_node_ids = sorted(
            {section.id for section in sections}
            | {figure.id for figure in figures}
            | set(chunk_ids)
        )
        _validate_derived_node_properties(tx, derived_node_ids)
        _validate_relationships(
            tx,
            stub_id,
            target_id,
            derived_node_ids=derived_node_ids,
        )

        # Plan all relationship updates before mutating anything.
        stub_categories = _category_ids(tx, stub_id)
        target_categories = _category_ids(tx, target_id)
        categories_moved = tuple(sorted(set(stub_categories) - set(target_categories)))
        categories_deduplicated = tuple(sorted(set(stub_categories) & set(target_categories)))

        stub_ratings = _rating_edges(tx, stub_id)
        target_ratings = _rating_edges(tx, target_id)
        ratings_moved: list[str] = []
        ratings_merged: list[str] = []
        ratings_discarded: list[DiscardedRating] = []
        rating_writes: list[dict[str, Any]] = []
        rating_target_deletes: list[str] = []
        for user_id in sorted(stub_ratings):
            stub_rating = stub_ratings[user_id]
            target_rating = target_ratings.get(user_id)
            if target_rating is None:
                ratings_moved.append(user_id)
                rating_writes.append(
                    {
                        "user_id": user_id,
                        "relevance": stub_rating.relevance,
                        "created_at": stub_rating.created_at,
                    }
                )
                continue
            ratings_merged.append(user_id)
            decision = decide_rating_winner(stub_rating, target_rating)
            if decision.winner == "stub":
                ratings_discarded.append(
                    DiscardedRating(
                        user_id=user_id,
                        relevance=target_rating.relevance,
                        created_at=target_rating.created_at,
                        reason=decision.reason,
                        kept_relevance=stub_rating.relevance,
                        kept_created_at=stub_rating.created_at,
                    )
                )
                rating_target_deletes.append(user_id)
                rating_writes.append(
                    {
                        "user_id": user_id,
                        "relevance": stub_rating.relevance,
                        "created_at": stub_rating.created_at,
                    }
                )
            else:
                ratings_discarded.append(
                    DiscardedRating(
                        user_id=user_id,
                        relevance=stub_rating.relevance,
                        created_at=stub_rating.created_at,
                        reason=decision.reason,
                        kept_relevance=target_rating.relevance,
                        kept_created_at=target_rating.created_at,
                    )
                )

        direct_stub_notes = _direct_stub_notes(tx, stub_id, target_id)
        notes_reparented = tuple(
            sorted(note_id for note_id, on_target in direct_stub_notes if not on_target)
        )
        notes_deduplicated = tuple(
            sorted(note_id for note_id, on_target in direct_stub_notes if on_target)
        )
        detachments = _detachment_plan(tx, stub_id, sections, figures)

        citation_rows = _citation_rows(tx, stub_id, target_id)
        stub_author_ids = _stub_author_ids(tx, stub_id)

        # --- Writes below this point; any error rolls back the transaction. ---

        # Canonical identifiers have uniqueness constraints, so clear the stub's
        # values before filling the same properties on the target. The stub node
        # is deleted at the end of this transaction.
        if metadata_plan.identifiers_filled:
            tx.run(
                "MATCH (p:Paper {id: $stub_id}) "
                "REMOVE p.doi, p.arxiv_id, p.openalex_id, p.zotero_key",
                {"stub_id": stub_id},
            )
        metadata_updates = {**metadata_plan.updates, "updated_at": _now()}
        external_ids_update = metadata_updates.get("external_ids")
        if isinstance(external_ids_update, Mapping):
            metadata_updates["external_ids"] = encode_external_ids(external_ids_update)
        tx.run(
            "MATCH (p:Paper {id: $target_id}) SET p += $updates",
            {"target_id": target_id, "updates": metadata_updates},
        )

        tx.run(
            "MATCH (:Paper {id: $stub_id})-[r:IN_CATEGORY]->(:Category) DELETE r",
            {"stub_id": stub_id},
        )
        if categories_moved:
            tx.run(
                "UNWIND $category_ids AS category_id "
                "MATCH (p:Paper {id: $target_id}), (c:Category {id: category_id}) "
                "MERGE (p)-[:IN_CATEGORY]->(c)",
                {"target_id": target_id, "category_ids": list(categories_moved)},
            )

        if rating_target_deletes:
            tx.run(
                "UNWIND $user_ids AS user_id "
                "MATCH (:User {id: user_id})-[r:RATED]->(:Paper {id: $target_id}) DELETE r",
                {"target_id": target_id, "user_ids": rating_target_deletes},
            )
        if rating_writes:
            tx.run(
                "UNWIND $ratings AS item "
                "MATCH (u:User {id: item.user_id}), (p:Paper {id: $target_id}) "
                "CREATE (u)-[:RATED {relevance: item.relevance, created_at: item.created_at}]"
                "->(p)",
                {"target_id": target_id, "ratings": rating_writes},
            )
        tx.run(
            "MATCH (:User)-[r:RATED]->(:Paper {id: $stub_id}) DELETE r",
            {"stub_id": stub_id},
        )

        tx.run(
            "MATCH (n:Note)-[r:PART_OF]->(:Paper {id: $stub_id}) "
            "MATCH (p:Paper {id: $target_id}) "
            "MERGE (n)-[:PART_OF]->(p) DELETE r",
            {"stub_id": stub_id, "target_id": target_id},
        )
        if detachments:
            detachment_payload = [
                {
                    "note_id": item.note_id,
                    "anchor_id": item.detached_from_id,
                    "detached_from_type": item.detached_from_type,
                    "detached_from_label": item.detached_from_label,
                    "detached_from_snapshot": item.detached_from_snapshot,
                }
                for item in detachments
            ]
            tx.run(
                "UNWIND $detachments AS item "
                "MATCH (n:Note {id: item.note_id})-[r:PART_OF]->(anchor) "
                "WHERE anchor.id = item.anchor_id "
                "MATCH (p:Paper {id: $target_id}) "
                "MERGE (n)-[:PART_OF]->(p) DELETE r "
                "SET n.detached_from_type = item.detached_from_type, "
                "n.detached_from_id = item.anchor_id, "
                "n.detached_from_label = item.detached_from_label, "
                "n.detached_from_snapshot = item.detached_from_snapshot",
                {"target_id": target_id, "detachments": detachment_payload},
            )

        citations_moved, citations_deduplicated, citations_dropped = _write_citations(
            tx, stub_id, target_id, citation_rows
        )

        if stub_author_ids:
            tx.run(
                "MATCH (:Author)-[r:AUTHORED]->(:Paper {id: $stub_id}) DELETE r",
                {"stub_id": stub_id},
            )
            degree_rows = tx.run(
                "MATCH (a:Author) WHERE a.id IN $author_ids "
                "OPTIONAL MATCH (a)-[r]-() "
                "RETURN a.id AS author_id, count(r) AS degree ORDER BY author_id",
                {"author_ids": list(stub_author_ids)},
            )
            deleted_author_ids: list[str] = []
            preserved_author_ids: list[str] = []
            for row in degree_rows:
                if row.get("author_id") is None:
                    continue
                author_id = str(row["author_id"])
                if int(row["degree"]) == 0:
                    deleted_author_ids.append(author_id)
                else:
                    preserved_author_ids.append(author_id)
            if deleted_author_ids:
                tx.run(
                    "MATCH (a:Author) WHERE a.id IN $author_ids "
                    "AND NOT EXISTS { (a)--() } DELETE a",
                    {"author_ids": deleted_author_ids},
                )
        else:
            deleted_author_ids = []
            preserved_author_ids = []

        if chunk_ids:
            tx.run(
                "MATCH (c:Chunk) WHERE c.id IN $ids DETACH DELETE c",
                {"ids": list(chunk_ids)},
            )
        section_ids = tuple(sorted(section.id for section in sections))
        figure_ids = tuple(sorted(figure.id for figure in figures))
        if section_ids:
            tx.run(
                "MATCH (s:Section) WHERE s.id IN $ids DETACH DELETE s",
                {"ids": list(section_ids)},
            )
        if figure_ids:
            tx.run(
                "MATCH (f:Figure) WHERE f.id IN $ids DETACH DELETE f",
                {"ids": list(figure_ids)},
            )

        tx.run(
            "MATCH (p:Paper {id: $stub_id}) DETACH DELETE p",
            {"stub_id": stub_id},
        )

        return StubMergeSummary(
            stub_id=stub_id,
            target_id=target_id,
            metadata_filled=metadata_plan.metadata_filled,
            identifiers_filled=metadata_plan.identifiers_filled,
            external_ids_filled=metadata_plan.external_ids_filled,
            pdf_blob_filled=metadata_plan.pdf_blob_filled,
            manual_fields=metadata_plan.manual_fields,
            manual_fields_added=metadata_plan.manual_fields_added,
            categories_moved=categories_moved,
            categories_deduplicated=categories_deduplicated,
            ratings_moved=tuple(sorted(ratings_moved)),
            ratings_merged=tuple(sorted(ratings_merged)),
            ratings_discarded=tuple(sorted(ratings_discarded, key=lambda item: item.user_id)),
            notes_reparented=notes_reparented,
            notes_deduplicated=notes_deduplicated,
            notes_detached=tuple(detachments),
            citations_moved=citations_moved,
            citations_deduplicated=citations_deduplicated,
            citations_dropped=citations_dropped,
            structure_discarded=DiscardedStructure(
                section_ids=section_ids,
                chunk_ids=chunk_ids,
                figure_ids=figure_ids,
                author_edge_ids=stub_author_ids,
                deleted_author_ids=tuple(sorted(deleted_author_ids)),
                preserved_author_ids=tuple(sorted(preserved_author_ids)),
            ),
        )


# Singular aliases matching the other repositories in app/graph.
MergeRepository = PaperMergeRepository
StubMergeRepository = PaperMergeRepository


def merge_stub(client: GraphClient, stub_id: str, target_id: str) -> StubMergeSummary:
    """Module-level convenience wrapper around :class:`PaperMergeRepository`."""

    return PaperMergeRepository(client).merge_stub(stub_id, target_id)
