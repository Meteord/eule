"""Web page sources: URL identity, fetch metadata and extraction lifecycle.

A ``WebPage`` is either a cited-but-unfetched stub or a fetched page with
derived sections and chunks. Its node never carries paper identifiers, authors
or citation lists (ADR 0026). Cypher stays in this module and is parameterized.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, cast

from app.graph.driver import GraphClient

WebPageStatus = Literal["stub", "queued", "fetching", "extracting", "embedding", "ready", "failed"]
WEB_PAGE_STATUSES: tuple[WebPageStatus, ...] = (
    "stub",
    "queued",
    "fetching",
    "extracting",
    "embedding",
    "ready",
    "failed",
)


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class WebPageRecord:
    id: str
    url: str
    title: str | None = None
    description: str | None = None
    site_name: str | None = None
    author: str | None = None
    published_at: str | None = None
    final_url: str | None = None
    canonical_url: str | None = None
    language: str | None = None
    fetched_at: str | None = None
    raw_html_blob: str | None = None
    content_hash: str | None = None
    extractor_version: str | None = None
    status: WebPageStatus = "stub"
    ingest_error: str | None = None
    created_at: str | None = None
    updated_at: str | None = None

    @property
    def has_content(self) -> bool:
        return self.raw_html_blob is not None and self.status == "ready"


@dataclass(frozen=True, slots=True)
class WebPageSectionRecord:
    id: str
    title: str
    order: int
    level: int | None
    text: str


class WebPageRepositoryProtocol(Protocol):
    def get(self, page_id: str) -> WebPageRecord | None: ...
    def get_by_url(self, url: str) -> WebPageRecord | None: ...
    def create_or_get(self, url: str, *, queued: bool = True) -> tuple[WebPageRecord, bool]: ...
    def update_status(self, page_id: str, status: WebPageStatus) -> WebPageRecord | None: ...
    def record_fetch_started(self, page_id: str) -> WebPageRecord | None: ...
    def record_fetch_success(
        self,
        page_id: str,
        *,
        title: str | None,
        description: str | None,
        site_name: str | None,
        author: str | None,
        published_at: str | None,
        final_url: str,
        canonical_url: str | None,
        language: str | None,
        raw_html_blob: str | None,
        content_hash: str | None,
        extractor_version: str,
    ) -> WebPageRecord | None: ...
    def record_failure(self, page_id: str, message: str) -> WebPageRecord | None: ...
    def content(self, page_id: str) -> tuple[WebPageSectionRecord, ...]: ...
    def find_urls(self, urls: list[str]) -> dict[str, str]: ...


_PAGE_RETURN = """
RETURN w.id AS id, w.url AS url, w.title AS title, w.description AS description,
       w.site_name AS site_name, w.author AS author,
       w.published_at AS published_at, w.final_url AS final_url,
       w.canonical_url AS canonical_url, w.language AS language,
       w.fetched_at AS fetched_at, w.raw_html_blob AS raw_html_blob,
       w.content_hash AS content_hash, w.extractor_version AS extractor_version,
       w.status AS status, w.ingest_error AS ingest_error,
       w.created_at AS created_at, w.updated_at AS updated_at
"""


def _record(row: Any) -> WebPageRecord:
    return WebPageRecord(
        id=str(row["id"]),
        url=str(row["url"]),
        title=row.get("title"),
        description=row.get("description"),
        site_name=row.get("site_name"),
        author=row.get("author"),
        published_at=row.get("published_at"),
        final_url=row.get("final_url"),
        canonical_url=row.get("canonical_url"),
        language=row.get("language"),
        fetched_at=row.get("fetched_at"),
        raw_html_blob=row.get("raw_html_blob"),
        content_hash=row.get("content_hash"),
        extractor_version=row.get("extractor_version"),
        status=cast(WebPageStatus, row.get("status") or "stub"),
        ingest_error=row.get("ingest_error"),
        created_at=row.get("created_at"),
        updated_at=row.get("updated_at"),
    )


class WebPagesRepository:
    def __init__(self, client: GraphClient) -> None:
        self._client = client

    def get(self, page_id: str) -> WebPageRecord | None:
        rows = self._client.query(f"MATCH (w:WebPage {{id: $id}}) {_PAGE_RETURN}", {"id": page_id})
        return _record(rows[0]) if rows else None

    def get_by_url(self, url: str) -> WebPageRecord | None:
        rows = self._client.query(f"MATCH (w:WebPage {{url: $url}}) {_PAGE_RETURN}", {"url": url})
        return _record(rows[0]) if rows else None

    def create_or_get(self, url: str, *, queued: bool = True) -> tuple[WebPageRecord, bool]:
        candidate = str(uuid.uuid4())
        now = _now()
        status = "queued" if queued else "stub"
        rows = self._client.query(
            f"""
            MERGE (w:WebPage {{url: $url}})
            ON CREATE SET w.id = $candidate, w.status = $status,
                          w.created_at = $now, w.updated_at = $now
            WITH w, w.id = $candidate AS created
            SET w.updated_at = CASE WHEN created THEN w.updated_at ELSE $now END
            {_PAGE_RETURN}
            """,
            {"url": url, "candidate": candidate, "status": status, "now": now},
        )
        page = _record(rows[0])
        created = page.id == candidate
        if created:
            return page, True
        if queued and page.status == "stub":
            updated = self.update_status(page.id, "queued")
            return (updated or page), False
        return page, False

    def update_status(self, page_id: str, status: WebPageStatus) -> WebPageRecord | None:
        rows = self._client.query(
            f"""
            MATCH (w:WebPage {{id: $id}})
            SET w.status = $status, w.updated_at = $now
            {_PAGE_RETURN}
            """,
            {"id": page_id, "status": status, "now": _now()},
        )
        return _record(rows[0]) if rows else None

    def record_fetch_started(self, page_id: str) -> WebPageRecord | None:
        return self.update_status(page_id, "fetching")

    def record_fetch_success(
        self,
        page_id: str,
        *,
        title: str | None,
        description: str | None,
        site_name: str | None,
        author: str | None,
        published_at: str | None,
        final_url: str,
        canonical_url: str | None,
        language: str | None,
        raw_html_blob: str | None,
        content_hash: str | None,
        extractor_version: str,
    ) -> WebPageRecord | None:
        """Commit a successful extraction while retaining user-visible content on refresh."""

        rows = self._client.query(
            f"""
            MATCH (w:WebPage {{id: $id}})
            SET w.title = coalesce($title, w.title),
                w.description = coalesce($description, w.description),
                w.site_name = coalesce($site_name, w.site_name),
                w.author = coalesce($author, w.author),
                w.published_at = coalesce($published_at, w.published_at),
                w.final_url = $final_url,
                w.canonical_url = $canonical_url,
                w.language = coalesce($language, w.language),
                w.raw_html_blob = $raw_html_blob,
                w.content_hash = $content_hash,
                w.extractor_version = $extractor_version,
                w.fetched_at = $now,
                w.ingest_error = NULL,
                w.status = 'ready',
                w.updated_at = $now
            {_PAGE_RETURN}
            """,
            {
                "id": page_id,
                "title": title,
                "description": description,
                "site_name": site_name,
                "author": author,
                "published_at": published_at,
                "final_url": final_url,
                "canonical_url": canonical_url,
                "language": language,
                "raw_html_blob": raw_html_blob,
                "content_hash": content_hash,
                "extractor_version": extractor_version,
                "now": _now(),
            },
        )
        return _record(rows[0]) if rows else None

    def record_failure(self, page_id: str, message: str) -> WebPageRecord | None:
        """Record a failure without discarding previously fetched content."""

        rows = self._client.query(
            f"""
            MATCH (w:WebPage {{id: $id}})
            SET w.ingest_error = $message, w.updated_at = $now,
                w.status = CASE WHEN w.raw_html_blob IS NULL THEN 'failed' ELSE 'ready' END
            {_PAGE_RETURN}
            """,
            {"id": page_id, "message": message, "now": _now()},
        )
        return _record(rows[0]) if rows else None

    def content(self, page_id: str) -> tuple[WebPageSectionRecord, ...]:
        rows = self._client.query(
            """
            MATCH (w:WebPage {id: $id})-[:HAS_SECTION]->(s:Section)
            OPTIONAL MATCH (s)-[:HAS_CHUNK]->(c:Chunk)
            WITH s, c
            ORDER BY s.order ASC, c.order ASC, c.id ASC
            RETURN s.id AS id, s.title AS title, s.order AS order, s.level AS level,
                   [item IN collect(c.text) WHERE item IS NOT NULL] AS chunks
            ORDER BY s.order ASC, id ASC
            """,
            {"id": page_id},
        )
        return tuple(
            WebPageSectionRecord(
                id=str(row["id"]),
                title=str(row.get("title") or ""),
                order=int(row.get("order") or 0),
                level=row.get("level"),
                text="\n\n".join(str(item) for item in row.get("chunks") or []),
            )
            for row in rows
        )

    def find_urls(self, urls: list[str]) -> dict[str, str]:
        if not urls:
            return {}
        rows = self._client.query(
            "MATCH (w:WebPage) WHERE w.url IN $urls RETURN w.url AS url, w.id AS id",
            {"urls": urls},
        )
        return {str(row["url"]): str(row["id"]) for row in rows}
