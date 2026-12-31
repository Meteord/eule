# 0016. Re-ingest preservation and stub merge

- Status: Accepted
- Date: 2026-12-31

## Context

ADR 0004 and ADR 0007 promise that re-ingesting a paper replaces derived content while preserving user data, but they do not define how that is represented or enforced. Manual metadata corrections need a record of which fields are protected. Notes attached to sections and figures need a defined fate when the parser produces different structure. Merging a duplicate stub into an existing paper needs deterministic conflict rules. Backend steps 4 (`PATCH /papers/{id}`, issue #11), 7 (derived-structure writer, issue #14) and 8 (stub merge, issue #15) depend on these mechanisms.

## Decision

### Manual metadata

The existing top-level `Paper` properties `title`, `venue`, `year` and `abstract` remain the effective values used by reads, full-text indexes and search. Two additional properties record provenance:

- `manual_fields` — array of protected field names, a subset of `["title", "venue", "year", "abstract"]`.
- `auto_title`, `auto_venue`, `auto_year`, `auto_abstract` — the last non-empty automatic value received from ingestion (identifier resolution, reference metadata or PDF parsing). These are scalar properties rather than a map because Neo4j does not store map values as node properties.

Rules:

- Automatic metadata writes update the `auto_*` value only when the incoming value is non-empty; an empty value never overwrites a non-empty automatic value. After updating, each non-protected top-level field is set from its `auto_*` value.
- A field listed in `manual_fields` is never changed by ingestion or re-ingest.
- `PATCH /api/v1/papers/{id}` distinguishes omitted, non-null and null fields. Omitted fields are unchanged. A non-null value sets the top-level field and adds the field name to `manual_fields`. An explicit `null` removes the field from `manual_fields` and restores the top-level field from `auto_*`, or removes the top-level property when no automatic value exists. Reverting a correction is therefore immediate and does not require a re-ingest.
- Only the four editable metadata fields may be listed in `manual_fields`; repositories reject unknown names.
- `GET` returns the effective top-level fields and `manual_fields`. The `auto_*` shadow values are internal.

### Manual citations

Paper-to-paper citation edges keep the shape `(:Paper)-[:CITES {source, context?}]->(:Paper)` with one edge per ordered pair of papers.

- `source` is `"parsed"` for automatic extraction and `"manual"` for a user-created citation.
- If the parser discovers a citation that already exists as manual, the existing manual edge is kept unchanged. If a user manually adds a citation that already exists as parsed, the existing edge is promoted to `source="manual"`; no duplicate edge is created.
- A structure write owns only outgoing `source="parsed"` edges of that paper. It deletes stale parsed edges and writes current ones, but never deletes, downgrades or overwrites a manual edge. Incoming citations belong to the citing paper and are not touched.
- Removing a manual citation deletes the edge. It does not record a suppression: if a later parse still finds the citation, it is re-added as `source="parsed"`. Suppression of parsed citations is out of scope.
- Note-to-paper citations are user data and are never touched by re-ingest.

### Notes on sections and figures

Re-ingest preserves section and figure node identities where structure matches, so notes stay attached without churn:

- Sections match by normalized `(kind, title)` with occurrence ordinal among duplicates. Matching sections keep their UUID; `title`, `kind`, `order` and their chunks are updated in place.
- Figures match first by identical `image_blob` content hash, then by normalized label with occurrence ordinal. Matching figures keep their UUID and are updated in place. Unlabeled figures that match neither rule are unmatched.
- Chunks are always replaced; they carry no user data.

When an old section or figure has no match in the new structure:

- If it has directly attached notes (`(:Note)-[:PART_OF]->(:Section|:Figure)`), each such note is reparented to the paper (`PART_OF` the `Paper`) and the note records the retired anchor in scalar properties: `detached_from_type` (`"section" | "figure"`), `detached_from_id`, `detached_from_label` (section title or figure label/caption) and `detached_from_snapshot` (a short identifying snapshot: section kind/title or figure caption/OCR excerpt). Subnotes stay attached to their parent note and move with it. The old section or figure is then deleted.
- If it has no directly attached notes, it is deleted normally.
- Re-ingest never clears `detached_from_*`. Reparenting the note explicitly or confirming the detachment clears those properties. The snapshot is informational, is not a parent and is not traversed for citation inheritance; until reattached, the note inherits citation context from the paper.
- Retired sections and figures are not kept as obsolete nodes. This avoids stale content leaking into structural reads and search.

### Stub merge

`merge_stub(stub_id, target_id)` requires two distinct `Paper` nodes where the source has `status = "stub"` and the target has a non-stub status. It runs in one transaction and returns a summary of moved, deduplicated, dropped and detached items.

Metadata:

- Non-empty target metadata always wins. Empty target metadata fields, including empty identifier fields and `pdf_blob`, are filled from the stub.
- If a filled field was manual on the stub, the target field becomes manual with the copied value. Target `manual_fields` already present are never overwritten.
- If both papers have non-empty, different values for the same canonical identifier (`doi`, `arxiv_id`, `openalex_id`, `zotero_key`), the merge aborts with a conflict instead of losing an identifier.
- The target's derived structure, status, embeddings and source are kept. The stub's derived structure is discarded after applying the note detachment rule below; shared `Author` nodes are not deleted.

Relationships:

- Categories: move `IN_CATEGORY` edges; an equivalent category already on the target is not duplicated.
- Ratings: move `RATED` edges whose user has not rated the target. If the same user rated both papers, keep the most recent `created_at`; equal timestamps keep the target's rating. The summary reports the discarded rating.
- Notes: notes `PART_OF` the stub are reparented to the target; multiple notes have no conflict. Notes attached to sections or figures of the stub are detached to the target using the `detached_from_*` properties above. Notes already on the target stay untouched.
- Citations: retarget stub endpoints to the target and merge colliding edges into one, with `manual` taking precedence over `parsed`. Existing target context wins when both sides carry context; missing context is filled from the other edge. Any resulting self-loop between the stub and target is dropped because after the merge it is an identity, not a citation.
- Any relationship type not covered by these rules aborts the merge rather than being silently dropped. The merge never leaves self-loops or duplicate equivalent edges, and a failure rolls back the whole transaction.
- Stub matching remains an explicit manual operation; fuzzy matches are suggestions only and never invoke the merge.

## Consequences

- Repositories need small metadata helpers that set/clear effective values and maintain `auto_*` and `manual_fields` consistently. Step 4 implements and tests these.
- The structure writer must apply matching keys before deleting old sections and figures, and detach notes before deleting unmatched parents. Repeating the same structure is stable: matched UUIDs are reused and no notes are detached.
- Detached notes visibly lose their section/figure anchor but keep a snapshot and remain reachable from the paper. The UI can prompt the user to reattach them; no data is silently deleted.
- The manual/parsed citation provenance is a single `source` property, so reads that count citations must not double-count parallel edges because none are created.
- Stub merges are lossy only where two user values are mutually exclusive (a second rating for the same user/paper, or conflicting identifiers); those cases are deterministic, reported in the summary or rejected.
- The affected step issues (#11, #14, #15) carry the concrete acceptance criteria derived from this decision.
