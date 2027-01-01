# 0024. Figure-to-section association for inline placement

- Status: Proposed
- Date: 2027-01-01

## Context

Figures are attached to a paper only: `(:Paper)-[:HAS_FIGURE {order}]->(:Figure)`. A `Figure` carries `page`, `bbox`, `image_blob` and `order`, but no link to the section where it appears. A `Section` carries `id`, `title`, `kind`, `order` and its text reconstructed from ordered chunks; chunks carry section-relative `char_start`/`char_end` spans, but sections have no page range or source offsets. The paper detail view (#71) therefore renders figure anchors in outline order rather than inline in the section text.

Parser output does not currently provide a reliable section association:

- **GROBID TEI** supplies figure `coords` (page and bbox), which the TEI mapper already converts to `page`/`bbox`. Placement information in TEI (a `<figure>` nested in a `<div>` or between top-level `<div>` elements) is discarded because `_parse_figures` walks `body.iter()` flat. Section text is normalized paragraph-by-paragraph, with no page or character offsets recorded. GROBID output also varies: figures are not guaranteed to sit inside the section they belong to.
- **Mistral OCR** builds sections per page from headings or paragraph windows; the source page is known during splitting but not retained on `ParsedSection`. Figures on this path are not parsed from OCR Markdown at all: the shared PyMuPDF asset stage detects embedded images/vector regions after parsing and sorts them by page and bbox. Exact placement within a section would require matching PDF text blocks against normalized section offsets, and would still only be an approximation.
- **Re-ingest** treats sections, chunks and figures as derived content (ADR 0004, ADR 0016). Sections match by `(kind, title)` plus occurrence; figures match by `image_blob` hash or label plus occurrence. Any placement attribute would be recomputed on every ingest and must not affect note preservation.

## Options

1. **Keep paper-level ordered anchors (recommended for now).** Keep `Paper HAS_FIGURE` and the outline contract from #71. The UI renders figure anchors ordered by figure `order`/`page`/`bbox` next to sections and accepts that they are approximate.
2. **Add page ranges to `Section` and infer placement from page/bbox.** Store optional `page_start`/`page_end` on `Section` and associate figures on the same page. This is coarse: a page can contain several sections and figures, multi-column reading order is ambiguous, and GROBID does not reliably report coordinates for every section boundary. It still provides no position within section text.
3. **Add an optional derived placement anchor on `Figure`.** Keep `Paper HAS_FIGURE`, and record section-relative placement only when a parser can determine it, for example optional derived scalar properties (`section_order`, `anchor_char` in the normalized section-text coordinate system) or an optional `Section HAS_FIGURE {anchor_char}` edge. The UI renders a figure at that offset when present and falls back to outline/paper-level anchors when absent. GROBID can populate it best-effort from TEI nesting and document order; the OCR/PyMuPDF path would leave it absent or only section-level unless new text-block mapping is added.

## Decision (proposed)

Adopt option 1 for the first iteration: keep figures anchored to the paper with ordered anchors in the outline, and do not add section page/character ranges or a figure-to-section edge yet. Revisit inline placement after frontend feedback, at which point option 3 is the preferred shape because it is additive, degrades gracefully when a parser cannot locate a figure, and stays compatible with derived-content re-ingest. Option 2 is not recommended: it adds schema surface for a coarse approximation without answering exact placement.

## Consequences

- The graph model (ADR 0004), extraction contract (ADR 0008), re-ingest matching (ADR 0016) and API surface (ADR 0015) stay unchanged; no migration is needed and the issue is not blocked on parser work.
- Paper detail remains an approximation: figures can be listed next to the outline/sections in reading order, but not guaranteed inline at the exact position in section text.
- If inline placement becomes a requirement, a follow-up decision must define the placement shape (scalar on `Figure` vs. `Section HAS_FIGURE` relationship), parser coverage (best-effort GROBID offsets, OCR fallback left unanchored), additive outline/section API fields, UI fallback, and `replace_paper_structure` cleanup for re-ingest, then update `docs/architecture.md` §3, §4 and §6.
