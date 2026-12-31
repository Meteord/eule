"""Rating repository: one RATED edge per user and paper/note (ADR 0005).

Ratings are always attributed through an explicit ``user_id`` parameter; the
API layer supplies the acting user id so multi-user support stays additive
(ADR 0006). All Cypher is parameterized.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from app.graph.driver import GraphClient, GraphTransaction

RatingTarget = Literal["paper", "note"]

RATING_TARGETS: tuple[RatingTarget, ...] = ("paper", "note")
_RATING_LABELS: dict[RatingTarget, str] = {
    "paper": "Paper",
    "note": "Note",
}
_TARGET_LABELS = {
    "paper": "Paper",
    "note": "Note",
    "user": "User",
}


class RatingValidationError(ValueError):
    """Raised when a rating payload or target type is invalid."""

    def __init__(self, message: str, details: Mapping[str, Any] | None = None) -> None:
        self.details = dict(details or {})
        super().__init__(message)


class RatingTargetNotFoundError(LookupError):
    """Raised when the rated paper/note or attributing user is missing."""

    def __init__(self, target: str, target_id: str) -> None:
        self.target = target
        self.target_id = target_id
        self.details = {"target": target, "id": target_id}
        label = _TARGET_LABELS.get(target, target)
        super().__init__(f"{label} not found: {target_id}")


@dataclass(frozen=True, slots=True)
class RatingRecord:
    """Graph properties of a RATED edge."""

    relevance: int
    created_at: str


class RatingRepositoryProtocol(Protocol):
    """Repository interface consumed by the API."""

    def set_rating(
        self,
        target_type: RatingTarget,
        target_id: str,
        relevance: int,
        *,
        user_id: str,
    ) -> RatingRecord: ...

    def get_rating(
        self,
        target_type: RatingTarget,
        target_id: str,
        *,
        user_id: str,
    ) -> RatingRecord | None: ...

    def get_ratings(
        self,
        target_type: RatingTarget,
        target_ids: Sequence[str],
        *,
        user_id: str,
    ) -> dict[str, RatingRecord]: ...


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _normalize_target_type(value: Any) -> RatingTarget:
    if value not in RATING_TARGETS:
        raise RatingValidationError(f"Unknown rating target type: {value!r}", {"type": value})
    return value


def _normalize_id(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise RatingValidationError(f"{field_name} must be a string", {"field": field_name})
    cleaned = value.strip()
    if not cleaned:
        raise RatingValidationError(f"{field_name} must not be blank", {"field": field_name})
    return cleaned


def _normalize_relevance(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 5:
        raise RatingValidationError(
            "relevance must be an integer between 1 and 5",
            {"field": "relevance", "value": value},
        )
    return value


def _require_node(tx: GraphTransaction, label: str, node_id: str, target: str) -> None:
    rows = tx.run(
        f"MATCH (n:{label} {{id: $id}}) RETURN n.id AS id LIMIT 1",
        {"id": node_id},
    )
    if not rows:
        raise RatingTargetNotFoundError(target, node_id)


class RatingsRepository:
    """Neo4j-backed repository for User RATED edges."""

    def __init__(self, client: GraphClient) -> None:
        self._client = client

    def set_rating(
        self,
        target_type: RatingTarget,
        target_id: str,
        relevance: int,
        *,
        user_id: str,
    ) -> RatingRecord:
        normalized_type = _normalize_target_type(target_type)
        normalized_target = _normalize_id(target_id, "target_id")
        normalized_user = _normalize_id(user_id, "user_id")
        normalized_relevance = _normalize_relevance(relevance)
        label = _RATING_LABELS[normalized_type]

        def work(tx: GraphTransaction) -> RatingRecord:
            _require_node(tx, label, normalized_target, normalized_type)
            _require_node(tx, "User", normalized_user, "user")
            now = _now()
            rows = tx.run(
                f"MATCH (u:User {{id: $user_id}}), (t:{label} {{id: $target_id}}) "
                "MERGE (u)-[r:RATED]->(t) "
                "SET r.relevance = $relevance, r.created_at = $created_at "
                "RETURN r.relevance AS relevance, r.created_at AS created_at",
                {
                    "user_id": normalized_user,
                    "target_id": normalized_target,
                    "relevance": normalized_relevance,
                    "created_at": now,
                },
            )
            if not rows:
                raise RuntimeError("Rating could not be written")
            return RatingRecord(
                relevance=int(rows[0]["relevance"]),
                created_at=str(rows[0]["created_at"]),
            )

        return self._client.run_write(work)

    def get_rating(
        self,
        target_type: RatingTarget,
        target_id: str,
        *,
        user_id: str,
    ) -> RatingRecord | None:
        normalized_type = _normalize_target_type(target_type)
        normalized_target = _normalize_id(target_id, "target_id")
        normalized_user = _normalize_id(user_id, "user_id")
        label = _RATING_LABELS[normalized_type]

        def work(tx: GraphTransaction) -> RatingRecord | None:
            rows = tx.run(
                f"MATCH (u:User {{id: $user_id}})-[r:RATED]->"
                f"(t:{label} {{id: $target_id}}) "
                "RETURN r.relevance AS relevance, r.created_at AS created_at LIMIT 1",
                {"user_id": normalized_user, "target_id": normalized_target},
            )
            if not rows:
                return None
            return RatingRecord(
                relevance=int(rows[0]["relevance"]),
                created_at=str(rows[0]["created_at"]),
            )

        return self._client.run_read(work)

    def get_ratings(
        self,
        target_type: RatingTarget,
        target_ids: Sequence[str],
        *,
        user_id: str,
    ) -> dict[str, RatingRecord]:
        normalized_type = _normalize_target_type(target_type)
        normalized_user = _normalize_id(user_id, "user_id")
        ids = [str(target_id) for target_id in target_ids]
        if not ids:
            return {}
        label = _RATING_LABELS[normalized_type]

        def work(tx: GraphTransaction) -> dict[str, RatingRecord]:
            rows = tx.run(
                f"MATCH (u:User {{id: $user_id}})-[r:RATED]->(t:{label}) "
                "WHERE t.id IN $ids "
                "RETURN t.id AS target_id, r.relevance AS relevance, "
                "r.created_at AS created_at",
                {"user_id": normalized_user, "ids": ids},
            )
            return {
                str(row["target_id"]): RatingRecord(
                    relevance=int(row["relevance"]),
                    created_at=str(row["created_at"]),
                )
                for row in rows
                if row.get("target_id") is not None
            }

        return self._client.run_read(work)


# Singular class name for callers that prefer it; both instantiate the same class.
RatingRepository = RatingsRepository
