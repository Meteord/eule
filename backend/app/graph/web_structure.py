"""Derived web page structure writer (sections and chunks only).

Re-fetching a page replaces derived content in one transaction. Matching
sections keep their UUIDs so notes stay anchored; unmatched sections with notes
are detached to the page with the existing snapshot properties. Chunks are
always replaced. Papers, figures, authors and citations are never touched here.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from app.graph.driver import GraphClient, GraphTransaction
from app.ingest.structure.chunking import ChunkingConfig, chunk_section_text


@dataclass(frozen=True, slots=True)
class PageSectionInput:
    title: str
    level: int | None
    order: int
    text: str


class WebPageStructureWriter(Protocol):
    def replace_web_page_structure(
        self, page_id: str, sections: Sequence[PageSectionInput]
    ) -> None: ...


def _title_key(title: str | None) -> str:
    return " ".join((title or "").split()).casefold()


class WebPageStructureRepository:
    def __init__(self, client: GraphClient, *, chunking: ChunkingConfig | None = None) -> None:
        self._client = client
        self._chunking = chunking or ChunkingConfig()

    def replace_web_page_structure(
        self, page_id: str, sections: Sequence[PageSectionInput]
    ) -> None:
        prepared = [
            (section, chunk_section_text(section.text, config=self._chunking))
            for section in sections
        ]
        prepared = [(section, chunks) for section, chunks in prepared if chunks]

        def work(tx: GraphTransaction) -> None:
            page_rows = tx.run("MATCH (w:WebPage {id: $id}) RETURN w.id AS id", {"id": page_id})
            if not page_rows:
                raise LookupError(f"Web page not found: {page_id}")
            old_rows = tx.run(
                "MATCH (w:WebPage {id: $id})-[:HAS_SECTION]->(s:Section) "
                "RETURN s.id AS id, s.title AS title, s.order AS order",
                {"id": page_id},
            )
            old_by_key: dict[str, list[str]] = defaultdict(list)
            for row in sorted(old_rows, key=lambda item: (item.get("order") or 0, str(item["id"]))):
                old_by_key[_title_key(row.get("title"))].append(str(row["id"]))

            new_by_key: dict[str, list[tuple[PageSectionInput, tuple[Any, ...]]]] = defaultdict(
                list
            )
            for section, chunks in prepared:
                new_by_key[_title_key(section.title)].append((section, chunks))

            resolved: list[tuple[str, PageSectionInput, tuple[Any, ...], bool]] = []
            matched: set[str] = set()
            for key, new_items in new_by_key.items():
                old_ids = old_by_key.get(key, [])
                for index, (section, chunks) in enumerate(new_items):
                    if index < len(old_ids):
                        old_id = old_ids[index]
                        matched.add(old_id)
                        resolved.append((old_id, section, chunks, True))
                    else:
                        resolved.append((str(uuid.uuid4()), section, chunks, False))

            # Move notes from vanished sections to the page before deleting them.
            for old_ids in old_by_key.values():
                for old_id in old_ids:
                    if old_id in matched:
                        continue
                    tx.run(
                        """
                        MATCH (n:Note)-[r:PART_OF]->(s:Section {id: $old_id})
                        MATCH (w:WebPage {id: $page_id})
                        DELETE r
                        CREATE (n)-[:PART_OF]->(w)
                        SET n.detached_from_type = 'section', n.detached_from_id = s.id,
                            n.detached_from_label = s.title,
                            n.detached_from_snapshot = left(coalesce(s.title, 'Section'), 200)
                        """,
                        {"page_id": page_id, "old_id": old_id},
                    )
                    tx.run(
                        """
                        MATCH (w:WebPage {id: $page_id})-[:HAS_SECTION]->(s:Section {id: $old_id})
                        OPTIONAL MATCH (s)-[:HAS_CHUNK]->(c:Chunk)
                        DETACH DELETE c
                        DETACH DELETE s
                        """,
                        {"page_id": page_id, "old_id": old_id},
                    )

            for section_id, section, chunks, existed in resolved:
                if existed:
                    tx.run(
                        "MATCH (s:Section {id: $id}) "
                        "OPTIONAL MATCH (s)-[:HAS_CHUNK]->(c:Chunk) "
                        "DETACH DELETE c WITH s SET s.title = $title, s.order = $order, "
                        "s.level = $level, s.kind = 'other'",
                        {
                            "id": section_id,
                            "title": section.title,
                            "order": section.order,
                            "level": section.level,
                        },
                    )
                else:
                    tx.run(
                        "MATCH (w:WebPage {id: $page_id}) "
                        "CREATE (w)-[:HAS_SECTION]->(s:Section {"
                        "id: $id, title: $title, kind: 'other', order: $order, level: $level})",
                        {
                            "page_id": page_id,
                            "id": section_id,
                            "title": section.title,
                            "order": section.order,
                            "level": section.level,
                        },
                    )
                for chunk in chunks:
                    tx.run(
                        """
                        MATCH (s:Section {id: $section_id})
                        CREATE (s)-[:HAS_CHUNK]->(c:Chunk {
                            id: $id, text: $text, order: $order, token_count: $token_count,
                            char_start: $char_start, char_end: $char_end
                        })
                        """,
                        {
                            "section_id": section_id,
                            "id": str(uuid.uuid4()),
                            "text": chunk.text,
                            "order": chunk.order,
                            "token_count": chunk.token_count,
                            "char_start": chunk.char_start,
                            "char_end": chunk.char_end,
                        },
                    )

        self._client.run_write(work)
