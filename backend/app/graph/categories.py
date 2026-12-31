"""Category repository: taxonomy tree, hierarchy rules and membership edges.

Graph records and repository inputs live here, separate from the Pydantic API
schemas (ADR 0015). All Cypher is parameterized; the only dynamic identifiers
come from the fixed label mappings below.

Tree rules (ADR 0004):
- ``(:Category)-[:SUBCATEGORY_OF]->(:Category)`` points from child to parent.
- A category has at most one parent category; self-parenting and cycles are
  rejected on create and reparenting.
- Delete policy: a category with child categories is rejected with
  :class:`CategoryHasChildrenError` (mapped to 409). Deleting a leaf removes
  its ``IN_CATEGORY`` membership edges and its parent link but never deletes
  papers or notes.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from app.graph.driver import GraphClient, GraphTransaction

MemberTargetType = Literal["paper", "note"]

MEMBER_TARGET_TYPES: tuple[MemberTargetType, ...] = ("paper", "note")
_MEMBER_TARGET_LABELS: dict[MemberTargetType, str] = {
    "paper": "Paper",
    "note": "Note",
}

_TARGET_LABELS = {
    "paper": "Paper",
    "note": "Note",
    "category": "Category",
    "parent": "Parent category",
    "user": "User",
}


class CategoryValidationError(ValueError):
    """Raised when a category payload or reference violates a category invariant."""

    def __init__(self, message: str, details: Mapping[str, Any] | None = None) -> None:
        self.details = dict(details or {})
        super().__init__(message)


class CategoryTargetNotFoundError(LookupError):
    """Raised when a referenced paper, note, category, parent or user is missing."""

    def __init__(
        self,
        target: str,
        target_id: str,
        *,
        missing_ids: Sequence[str] | None = None,
    ) -> None:
        self.target = target
        self.target_id = target_id
        details: dict[str, Any] = {"target": target, "id": target_id}
        if missing_ids:
            details["missing_ids"] = [str(item) for item in missing_ids]
        self.details = details
        label = _TARGET_LABELS.get(target, target)
        super().__init__(f"{label} not found: {target_id}")


class CategoryHierarchyCycleError(RuntimeError):
    """Raised when reparenting a category would create a SUBCATEGORY_OF cycle."""

    def __init__(self, category_id: str, parent_id: str) -> None:
        self.category_id = category_id
        self.parent_id = parent_id
        self.details = {"id": category_id, "parent_id": parent_id}
        super().__init__(
            f"Reparenting category {category_id} under category {parent_id} "
            "would create a hierarchy cycle"
        )


class CategoryHasChildrenError(RuntimeError):
    """Raised when deleting a category that still has child categories."""

    def __init__(self, category_id: str, child_ids: Sequence[str]) -> None:
        self.category_id = category_id
        self.child_ids = tuple(child_ids)
        self.details = {"id": category_id, "child_ids": list(self.child_ids)}
        super().__init__(
            f"Category {category_id} still has child categories ({len(self.child_ids)}); "
            "delete or reparent them first"
        )


@dataclass(frozen=True, slots=True)
class CategoryRecord:
    """Graph record for a Category node. API schemas are defined separately."""

    id: str
    name: str
    description: str | None = None
    parent_id: str | None = None


@dataclass(frozen=True, slots=True)
class CategoryTreeNode:
    """A category record together with its direct child nodes."""

    category: CategoryRecord
    children: tuple[CategoryTreeNode, ...] = ()


@dataclass(frozen=True, slots=True)
class CategoryCreateInput:
    name: str
    description: str | None = None
    parent_id: str | None = None


@dataclass(frozen=True, slots=True)
class CategoryUpdateInput:
    """Partial update; ``set_description``/``set_parent`` distinguish null from omitted."""

    name: str | None = None
    description: str | None = None
    set_description: bool = False
    parent_id: str | None = None
    set_parent: bool = False


class CategoryRepositoryProtocol(Protocol):
    """Repository interface consumed by the API."""

    def get(self, category_id: str) -> CategoryRecord | None: ...

    def list_all(self) -> tuple[CategoryRecord, ...]: ...

    def list_tree(self) -> tuple[CategoryTreeNode, ...]: ...

    def descendant_ids(self, category_id: str, *, include_self: bool = True) -> tuple[str, ...]: ...

    def create(self, data: CategoryCreateInput) -> CategoryRecord: ...

    def update(self, category_id: str, changes: CategoryUpdateInput) -> CategoryRecord | None: ...

    def delete(self, category_id: str) -> bool: ...

    def add_membership(
        self, target_type: MemberTargetType, target_id: str, category_id: str
    ) -> None: ...

    def remove_membership(
        self, target_type: MemberTargetType, target_id: str, category_id: str
    ) -> None: ...

    def category_ids_for_target(
        self, target_type: MemberTargetType, target_id: str
    ) -> tuple[str, ...]: ...

    def category_ids_for_targets(
        self, target_type: MemberTargetType, target_ids: Sequence[str]
    ) -> dict[str, tuple[str, ...]]: ...


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if text != "" else None


def _normalize_name(value: Any) -> str:
    if not isinstance(value, str):
        raise CategoryValidationError("name must be a string", {"field": "name"})
    cleaned = value.strip()
    if not cleaned:
        raise CategoryValidationError("name must not be blank", {"field": "name"})
    return cleaned


def _normalize_description(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise CategoryValidationError("description must be a string", {"field": "description"})
    cleaned = value.strip()
    return cleaned or None


def _normalize_optional_id(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise CategoryValidationError(f"{field_name} must be a string", {"field": field_name})
    cleaned = value.strip()
    if not cleaned:
        raise CategoryValidationError(f"{field_name} must not be blank", {"field": field_name})
    return cleaned


def _normalize_target_type(value: Any) -> MemberTargetType:
    if value not in MEMBER_TARGET_TYPES:
        raise CategoryValidationError(f"Unknown category member type: {value!r}", {"type": value})
    return value


def _normalize_category_id(value: Any, field_name: str) -> str:
    normalized = _normalize_optional_id(value, field_name)
    if normalized is None:
        raise CategoryValidationError(f"{field_name} must not be blank", {"field": field_name})
    return normalized


def _record_from_row(row: Mapping[str, Any]) -> CategoryRecord:
    node = dict(row["category"])
    return CategoryRecord(
        id=str(node["id"]),
        name=str(node.get("name") or ""),
        description=_optional_text(node.get("description")),
        parent_id=_optional_text(row.get("parent_id")),
    )


def _normalize_create(data: CategoryCreateInput) -> CategoryCreateInput:
    return CategoryCreateInput(
        name=_normalize_name(data.name),
        description=_normalize_description(data.description),
        parent_id=_normalize_optional_id(data.parent_id, "parent_id"),
    )


def _normalize_update(changes: CategoryUpdateInput) -> CategoryUpdateInput:
    return CategoryUpdateInput(
        name=_normalize_name(changes.name) if changes.name is not None else None,
        description=(
            _normalize_description(changes.description) if changes.set_description else None
        ),
        set_description=changes.set_description,
        parent_id=(
            _normalize_optional_id(changes.parent_id, "parent_id") if changes.set_parent else None
        ),
        set_parent=changes.set_parent,
    )


def _require_node(tx: GraphTransaction, label: str, node_id: str, target: str) -> None:
    rows = tx.run(
        f"MATCH (n:{label} {{id: $id}}) RETURN n.id AS id LIMIT 1",
        {"id": node_id},
    )
    if not rows:
        raise CategoryTargetNotFoundError(target, node_id)


def _require_category(tx: GraphTransaction, category_id: str) -> None:
    _require_node(tx, "Category", category_id, "category")


def _fetch_category(tx: GraphTransaction, category_id: str) -> CategoryRecord | None:
    rows = tx.run(
        "MATCH (c:Category {id: $id}) "
        "OPTIONAL MATCH (c)-[:SUBCATEGORY_OF]->(p:Category) "
        "WITH c, collect(DISTINCT p)[0] AS parent "
        "RETURN c {.*} AS category, parent.id AS parent_id",
        {"id": category_id},
    )
    if not rows:
        return None
    return _record_from_row(rows[0])


def _would_cycle(tx: GraphTransaction, category_id: str, parent_id: str) -> bool:
    rows = tx.run(
        "MATCH (target:Category {id: $parent_id}) "
        "MATCH (target)-[:SUBCATEGORY_OF*1..]->(ancestor:Category) "
        "WHERE ancestor.id = $category_id "
        "RETURN count(ancestor) > 0 AS cycle",
        {"parent_id": parent_id, "category_id": category_id},
    )
    return bool(rows and rows[0]["cycle"])


def _build_tree(records: Sequence[CategoryRecord]) -> tuple[CategoryTreeNode, ...]:
    by_parent: dict[str | None, list[CategoryRecord]] = {}
    known_ids = {record.id for record in records}
    for record in records:
        parent_id = record.parent_id if record.parent_id in known_ids else None
        by_parent.setdefault(parent_id, []).append(record)

    def build(record: CategoryRecord, seen: set[str]) -> CategoryTreeNode:
        next_seen = {*seen, record.id}
        children = []
        for child in sorted(
            by_parent.get(record.id, []), key=lambda item: (item.name.lower(), item.id)
        ):
            if child.id in next_seen:
                continue
            children.append(build(child, next_seen))
        return CategoryTreeNode(category=record, children=tuple(children))

    roots = sorted(by_parent.get(None, []), key=lambda item: (item.name.lower(), item.id))
    return tuple(build(root, set()) for root in roots)


class CategoriesRepository:
    """Neo4j-backed repository for Category nodes and IN_CATEGORY membership."""

    def __init__(self, client: GraphClient) -> None:
        self._client = client

    def get(self, category_id: str) -> CategoryRecord | None:
        def work(tx: GraphTransaction) -> CategoryRecord | None:
            return _fetch_category(tx, category_id)

        return self._client.run_read(work)

    def list_all(self) -> tuple[CategoryRecord, ...]:
        def work(tx: GraphTransaction) -> tuple[CategoryRecord, ...]:
            rows = tx.run(
                "MATCH (c:Category) "
                "OPTIONAL MATCH (c)-[:SUBCATEGORY_OF]->(p:Category) "
                "WITH c, collect(DISTINCT p)[0] AS parent "
                "RETURN c {.*} AS category, parent.id AS parent_id "
                "ORDER BY toLower(c.name), c.id"
            )
            return tuple(_record_from_row(row) for row in rows)

        return self._client.run_read(work)

    def list_tree(self) -> tuple[CategoryTreeNode, ...]:
        return _build_tree(self.list_all())

    def descendant_ids(self, category_id: str, *, include_self: bool = True) -> tuple[str, ...]:
        normalized_id = _normalize_category_id(category_id, "category_id")

        def work(tx: GraphTransaction) -> tuple[str, ...]:
            rows = tx.run(
                "MATCH (c:Category {id: $id}) "
                "OPTIONAL MATCH (c)<-[:SUBCATEGORY_OF*1..]-(d:Category) "
                "RETURN c.id AS id, collect(DISTINCT d.id) AS descendant_ids",
                {"id": normalized_id},
            )
            if not rows:
                raise CategoryTargetNotFoundError("category", normalized_id)
            ids = {str(item) for item in (rows[0]["descendant_ids"] or []) if item is not None}
            if include_self:
                ids.add(str(rows[0]["id"]))
            return tuple(sorted(ids))

        return self._client.run_read(work)

    def create(self, data: CategoryCreateInput) -> CategoryRecord:
        normalized = _normalize_create(data)
        category_id = str(uuid.uuid4())

        def work(tx: GraphTransaction) -> CategoryRecord:
            if normalized.parent_id is not None:
                _require_category(tx, normalized.parent_id)
            properties: dict[str, Any] = {
                "id": category_id,
                "name": normalized.name,
            }
            if normalized.description is not None:
                properties["description"] = normalized.description
            tx.run(
                "CREATE (c:Category) SET c = $properties",
                {"properties": properties},
            )
            if normalized.parent_id is not None:
                tx.run(
                    "MATCH (c:Category {id: $id}), (p:Category {id: $parent_id}) "
                    "CREATE (c)-[:SUBCATEGORY_OF]->(p)",
                    {"id": category_id, "parent_id": normalized.parent_id},
                )
            record = _fetch_category(tx, category_id)
            if record is None:
                raise RuntimeError("Created category could not be read back")
            return record

        return self._client.run_write(work)

    def update(self, category_id: str, changes: CategoryUpdateInput) -> CategoryRecord | None:
        normalized = _normalize_update(changes)

        def work(tx: GraphTransaction) -> CategoryRecord | None:
            existing = _fetch_category(tx, category_id)
            if existing is None:
                return None

            if normalized.set_parent:
                if normalized.parent_id == category_id:
                    raise CategoryValidationError(
                        "A category cannot be its own parent",
                        {"id": category_id, "reason": "self_parent"},
                    )
                if normalized.parent_id is not None:
                    _require_category(tx, normalized.parent_id)
                    if _would_cycle(tx, category_id, normalized.parent_id):
                        raise CategoryHierarchyCycleError(category_id, normalized.parent_id)

            has_changes = (
                normalized.name is not None or normalized.set_description or normalized.set_parent
            )
            if not has_changes:
                return existing

            updates: dict[str, Any] = {}
            removals: list[str] = []
            if normalized.name is not None:
                updates["name"] = normalized.name
            if normalized.set_description:
                if normalized.description is not None:
                    updates["description"] = normalized.description
                else:
                    removals.append("description")

            if updates:
                tx.run(
                    "MATCH (c:Category {id: $id}) SET c += $updates",
                    {"id": category_id, "updates": updates},
                )
            for name in removals:
                tx.run(
                    f"MATCH (c:Category {{id: $id}}) REMOVE c.{name}",
                    {"id": category_id},
                )

            if normalized.set_parent:
                tx.run(
                    "MATCH (c:Category {id: $id})-[r:SUBCATEGORY_OF]->() DELETE r",
                    {"id": category_id},
                )
                if normalized.parent_id is not None:
                    tx.run(
                        "MATCH (c:Category {id: $id}), (p:Category {id: $parent_id}) "
                        "CREATE (c)-[:SUBCATEGORY_OF]->(p)",
                        {"id": category_id, "parent_id": normalized.parent_id},
                    )
            return _fetch_category(tx, category_id)

        return self._client.run_write(work)

    def delete(self, category_id: str) -> bool:
        def work(tx: GraphTransaction) -> bool:
            rows = tx.run(
                "MATCH (c:Category {id: $id}) "
                "OPTIONAL MATCH (child:Category)-[:SUBCATEGORY_OF]->(c) "
                "RETURN c.id AS id, collect(DISTINCT child.id) AS children",
                {"id": category_id},
            )
            if not rows or rows[0]["id"] is None:
                return False
            child_ids = sorted(
                {str(child) for child in (rows[0]["children"] or []) if child is not None}
            )
            if child_ids:
                raise CategoryHasChildrenError(category_id, child_ids)
            # DETACH DELETE removes the parent link and IN_CATEGORY membership
            # edges; papers and notes stay intact.
            tx.run(
                "MATCH (c:Category {id: $id}) DETACH DELETE c",
                {"id": category_id},
            )
            return True

        return self._client.run_write(work)

    def add_membership(
        self, target_type: MemberTargetType, target_id: str, category_id: str
    ) -> None:
        normalized_type = _normalize_target_type(target_type)
        normalized_target = _normalize_category_id(target_id, "target_id")
        normalized_category = _normalize_category_id(category_id, "category_id")
        label = _MEMBER_TARGET_LABELS[normalized_type]

        def work(tx: GraphTransaction) -> None:
            _require_node(tx, label, normalized_target, normalized_type)
            _require_category(tx, normalized_category)
            tx.run(
                f"MATCH (t:{label} {{id: $target_id}}), "
                "(c:Category {id: $category_id}) "
                "MERGE (t)-[:IN_CATEGORY]->(c)",
                {"target_id": normalized_target, "category_id": normalized_category},
            )

        self._client.run_write(work)

    def remove_membership(
        self, target_type: MemberTargetType, target_id: str, category_id: str
    ) -> None:
        normalized_type = _normalize_target_type(target_type)
        normalized_target = _normalize_category_id(target_id, "target_id")
        normalized_category = _normalize_category_id(category_id, "category_id")
        label = _MEMBER_TARGET_LABELS[normalized_type]

        def work(tx: GraphTransaction) -> None:
            _require_node(tx, label, normalized_target, normalized_type)
            _require_category(tx, normalized_category)
            tx.run(
                f"MATCH (t:{label} {{id: $target_id}})-[r:IN_CATEGORY]->"
                "(c:Category {id: $category_id}) DELETE r",
                {"target_id": normalized_target, "category_id": normalized_category},
            )

        self._client.run_write(work)

    def category_ids_for_target(
        self, target_type: MemberTargetType, target_id: str
    ) -> tuple[str, ...]:
        normalized_type = _normalize_target_type(target_type)
        label = _MEMBER_TARGET_LABELS[normalized_type]

        def work(tx: GraphTransaction) -> tuple[str, ...]:
            rows = tx.run(
                f"MATCH (t:{label} {{id: $id}})-[:IN_CATEGORY]->(c:Category) "
                "RETURN DISTINCT c.id AS id ORDER BY id",
                {"id": target_id},
            )
            return tuple(sorted(str(row["id"]) for row in rows if row["id"] is not None))

        return self._client.run_read(work)

    def category_ids_for_targets(
        self, target_type: MemberTargetType, target_ids: Sequence[str]
    ) -> dict[str, tuple[str, ...]]:
        normalized_type = _normalize_target_type(target_type)
        label = _MEMBER_TARGET_LABELS[normalized_type]
        ids = [str(target_id) for target_id in target_ids]
        if not ids:
            return {}

        def work(tx: GraphTransaction) -> dict[str, tuple[str, ...]]:
            rows = tx.run(
                f"MATCH (t:{label}) WHERE t.id IN $ids "
                "OPTIONAL MATCH (t)-[:IN_CATEGORY]->(c:Category) "
                "RETURN t.id AS target_id, collect(DISTINCT c.id) AS category_ids",
                {"ids": ids},
            )
            result: dict[str, tuple[str, ...]] = {target_id: () for target_id in ids}
            for row in rows:
                target_id = row.get("target_id")
                if target_id is None:
                    continue
                category_ids = sorted(
                    str(item) for item in (row.get("category_ids") or []) if item is not None
                )
                result[str(target_id)] = tuple(category_ids)
            return result

        return self._client.run_read(work)


# Singular class name for callers that prefer it; both instantiate the same class.
CategoryRepository = CategoriesRepository
