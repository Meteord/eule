---
title: Notes & annotations
description: Your own notes, claims, annotations and summaries and how they connect.
---

# Notes & annotations

Notes are where your own thinking lives. A **Note** is a knowledge atom with the same identity and retrieval treatment as papers, but written and owned by a researcher. Notes are embedded when they are saved, so they show up in search immediately.

## Kinds

| `kind`       | Use it for                                               |
| ------------ | -------------------------------------------------------- |
| `note`       | Free-form thought about a paper, section, figure or note |
| `claim`      | A statement you want to track, support or challenge      |
| `annotation` | Commentary attached to a specific passage or figure      |
| `summary`    | A concise summary of a paper, section or argument        |

## What a note can hold

- **Markdown body** with a title.
- **One parent** (`{type: paper | section | figure | note, id}`) — the thing the note is about. Notes form trees under their parents.
- **Citations** — links to papers the note cites.
- **Typed links to other notes**: `SUPPORTS`, `CONTRADICTS`, `REFINES`, `RELATED_TO`. These build an argument graph over your reading.
- **Categories** and a **relevance rating** (1–5), just like papers.

Notes are created and edited through the note editor (a dialog/drawer opened from a paper, section, figure or note): Markdown editing with preview, kind selector, citation picker and typed links. The API is `POST /api/v1/notes`, `GET/PATCH/DELETE /api/v1/notes/{id}`; `GET /api/v1/notes?parent=...` lists notes under a parent.

## Notes survive re-ingestion

Sections, chunks, figures and parsed citation edges are derived content and may be replaced when a paper is re-ingested. Notes (and categories and ratings) are user data and are never removed by re-ingestion.

If a re-ingest produces the same section or figure, its identity is preserved and your notes stay attached. If a section or figure with notes disappears, those notes are moved to the paper and marked with the old anchor as context; you can reattach them to a current section, figure or note. The graph model is in [ADR 0004](../adr/0004-graph-data-model.md), [ADR 0005](../adr/0005-notes-and-argument-model.md) and [ADR 0016](../adr/0016-reingest-preservation-and-stub-merge.md).
