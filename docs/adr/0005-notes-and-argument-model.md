# 0005. Notes and argument model

- Status: Accepted
- Date: 2026-12-31

## Context

Researchers want to capture ideas at different granularities: a remark on a whole paper, a comment on a section, a subnote on another note, a claim that supports or contradicts another claim. A paper's sections are ideas themselves, and the abstract summarises everything. Subnotes should share the citation context of the paper they belong to, and annotations carry a relevance rating. We want enough structure for later analysis without imposing a heavy argumentation ontology that users have to learn.

## Decision

- Notes are Markdown nodes with `kind` ∈ `note | claim | annotation | summary`. The kind is a lightweight label (filterable, display hint), not a different schema.
- **Hierarchy:** `(:Note)-[:PART_OF]->(:Paper|:Section|:Figure|:Note)`. Every note has exactly one parent target; a note can have many children. Queries that need "all notes on a paper" traverse the parent chain.
- **Citation context is inherited, not duplicated:** a note under a paper can reach the papers that paper cites through `PART_OF` → `CITES`; the parent's citation edges are not copied onto subnotes. A note gets its own `[:CITES]` edge for direct citations, e.g. a claim citing a paper its parent does not cite.
- **Typed argument links:** `SUPPORTS`, `CONTRADICTS`, `REFINES`, `RELATED_TO` between notes. Stored as directed edges; `RELATED_TO` is treated as symmetric in queries and UI.
- **Annotations** are notes with `kind='annotation'`, typically attached to a `Section` or `Figure`; an optional text anchor can be added later.
- **Ratings** are separate from notes: `(:User)-[:RATED {relevance, created_at}]->(:Paper|:Note)` with integer relevance 1–5. Updating a rating overwrites the user's edge; one rating per user and target.
- **Abstract:** `Paper.abstract` is the canonical text; the abstract section also exists as a `Section` with `kind='abstract'` if the parser produces one. `summary` notes are reserved for later LLM or user-written summaries and do not replace the abstract.
- A note's author is recorded once via `(:User)-[:WROTE]->(:Note)`; the local user for now (ADR 0006).

## Consequences

- Users can write a note at any level without learning an ontology; structure can be added later by adding links.
- Inheriting citations via the parent chain means a citation change on the parent automatically affects its subnotes; queries and search need to traverse `PART_OF` to include inherited citations.
- The UI has to make the parent and inherited citations visible; renaming or reparenting a note may change inherited context, so reparenting is an explicit action.
- Typed links are intentionally shallow: no weighted or mutually exclusive argument semantics are enforced. If we later need a real argument structure, it can be added as new relationship types without changing existing notes.
