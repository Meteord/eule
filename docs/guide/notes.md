---
title: Notes & annotations
description: Your own notes, claims, annotations and summaries and how they connect.
---

# Notes & annotations

Notes are where your own thinking lives. A **Note** is a knowledge atom with the same identity and retrieval treatment as papers, but written and owned by a researcher. Notes are embedded from title and body when they are saved, so they show up in search immediately. Embedding is best-effort after the note write commits: if the provider is unavailable or rejects the call, the note is still saved and returned successfully, and the embedding backfill job repairs the missing vector later.

## Kinds

| `kind`       | Use it for                                               |
| ------------ | -------------------------------------------------------- |
| `note`       | Free-form thought about a paper, section, figure or note |
| `claim`      | A statement you want to track, support or challenge      |
| `annotation` | Commentary attached to a specific passage or figure      |
| `summary`    | A concise summary of a paper, section or argument        |

## What a note can hold

- **Markdown body** with a title.
- **One parent** (`{type: paper | section | figure | note, id}`) — the thing the note is about. Notes form trees under their parents. Changing the parent is an explicit `PATCH`; a note cannot be its own parent and the hierarchy cannot contain cycles.
- **Citations** — manual `CITES` links to papers the note cites.
- **Typed links to other notes**: `SUPPORTS`, `CONTRADICTS`, `REFINES`, `RELATED_TO`. Links are stored as directed edges; `RELATED_TO` is treated as symmetric in queries. A note cannot link to itself, and duplicate links are collapsed.
- **Categories** and a **relevance rating** (1–5), just like papers.

Notes are created and edited through the note editor (a dialog/drawer opened from a paper, section, figure or note): Markdown editing with preview, kind selector, citation picker and typed links. The API is:

- `POST /api/v1/notes` with `kind`, `title`, `body`, `parent` (`{type, id}`), optional `citations` (paper ids) and `links` (`[{type, note_id}]`). The note gets one `PART_OF` edge to its parent, a `WROTE` edge from the current user, manual citation edges and the typed links.
- `GET /api/v1/notes/{id}` returns the note with its parent, direct citation paper ids, outgoing typed links, optional `detached_from_*` reattachment context, `category_ids` and your `rating` (or `null`).
- `PATCH /api/v1/notes/{id}` updates any of `kind`, `title`, `body`, `parent`, `citations` or `links`. Omitted fields stay unchanged; providing `citations` or `links` replaces that full set. Reparenting must be explicit. The response also carries `category_ids` and `rating`.
- `GET /api/v1/notes?parent=<type>:<id>` lists the direct notes on a parent, where `<type>` is `paper`, `section`, `figure` or `note` and `<id>` is its UUID (for example `parent=paper:11111111-1111-1111-1111-111111111111`). Results are paginated with `limit` and `offset` (`items`, `limit`, `offset`, `total`); items include `category_ids` and `rating`.
- Category membership uses `POST/DELETE /api/v1/notes/{id}/categories/{categoryId}` and ratings use `PUT /api/v1/notes/{id}/rating`; see [Categories & ratings](./categories.md).
- `DELETE /api/v1/notes/{id}` deletes a note that has no child notes.

Missing notes or targets return the `404` envelope, invalid kinds/link types/payloads return `422`, and hierarchy cycles or deleting a note that still has child notes return `409`.

## Deleting notes

Deleting a note is only allowed for a **leaf** (a note with no child notes). If other notes are attached under it, `DELETE /api/v1/notes/{id}` returns `409` with the child note ids so deleting a parent never orphans or silently removes subnotes. Reparent or delete the children first. Deleting a leaf removes the note and its relationships (`PART_OF`, `WROTE`, citations and typed links); other notes remain intact.

## Notes survive re-ingestion

Sections, chunks, figures and parsed citation edges are derived content and may be replaced when a paper is re-ingested. Notes (and categories and ratings) are user data and are never removed by re-ingestion.

If a re-ingest produces the same section or figure, its identity is preserved and your notes stay attached. If a section or figure with notes disappears, each direct note is moved to the paper and records `detached_from_type` (`section` or `figure`), `detached_from_id`, `detached_from_label` and `detached_from_snapshot` (a short identifying snapshot of the old anchor). Notes attached under a moved note follow their parent note. The snapshot is informational only and is not a parent; until you reattach the note it inherits citation context from the paper. Re-ingest never clears these fields. Any explicit `PATCH` that sets `parent` clears `detached_from_*`; you can reattach to a current section, figure, paper or note. The graph model is in [ADR 0004](../adr/0004-graph-data-model.md), [ADR 0005](../adr/0005-notes-and-argument-model.md) and [ADR 0016](../adr/0016-reingest-preservation-and-stub-merge.md).

Merging a stub paper into an existing paper follows the same safety rules: notes directly on the stub paper are reparented to the target paper, notes on the stub's sections or figures are detached to the target with the same `detached_from_*` context and snapshots, subnotes follow their parent note, and notes already on the target stay untouched. Note citations pointing at the stub are retargeted to the target and deduplicated. Merging stays an explicit maintenance operation; fuzzy duplicate suggestions never merge automatically. See [Papers](./papers.md#identity-and-duplicates).
