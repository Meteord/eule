# 0017. Evidence-gated claims

- Status: Accepted
- Date: 2026-12-31

## Context

The architecture defers LLM features (summaries, claim extraction, RAG Q&A with citations). When claim extraction is added, the extractor's output is model output: it can invent facts, paraphrase away from the source, or drift from what the paper actually says. A research knowledge base must be able to show the evidence behind each extracted claim and must not silently trust the model.

Open Ontologies is prior art for the pieces that make this trustworthy without a heavyweight ontology stack: every extracted fact must pass verbatim-quote gates, rejected facts are kept with a reason, and a RAG answer's cited claims are checked against what was actually retrieved. Eule keeps its property-graph model and does not adopt RDF, OWL, SHACL, a reasoner or proof certificates.

## Decision

### Claims stay Notes

Machine-extracted and human-written claims are both `Note` nodes with `kind='claim'` (ADR 0004, ADR 0005), written by a user via `WROTE`. There is no separate claim label, parallel claim store or second source of truth.

### Evidence is a verbatim quote anchored to a Section

A machine-extracted claim carries:

- `evidence_quote` — the verbatim sentence or passage from the paper that supports the claim.
- `evidence_section_id` — the `Section` the quote came from.
- A character span of the quote within the section's current text, resolved when the claim is written or checked.

The durable anchor is the Section, not the Chunk. Re-ingest preserves matching Sections but always replaces Chunks (ADR 0016), so chunk ids would dangle; the quote is re-located in the section's current chunk text on read or check. Human-written claims may omit evidence; when evidence is present it uses the same fields and is checked by the same quote gate.

### Extraction gates

Before an extracted claim is written, its candidate passes these gates in order:

1. **Shape** — subject, predicate, object/value and quote are all present and non-empty.
2. **Quote** — the quote occurs verbatim in the source chunk under one documented, conservative normalisation (Unicode quotes and dashes, whitespace collapsing). Nothing looser: no case folding beyond that normalisation, no stemming, no paraphrase and no fuzzy matching.
3. **Value in quote** — the object/value occurs in the quote under the same normalisation. The subject may be referred to by a pronoun in the sentence, so it is not required to appear.
4. **Vocabulary** — predicate and entity types come from a configurable controlled vocabulary; candidates using other terms are rejected. The vocabulary is declared in configuration and its exact mechanism is chosen at implementation.

A candidate that fails a gate is rejected with the reason for the first gate it failed. Rejected candidates and reasons are recorded on the extraction job result — they are not dropped silently and are not written as graph nodes.

### Derived vs. user data

Machine-extracted claims are derived data. Re-extracting a paper replaces its extracted claims and follows the preservation rules of ADR 0016: human-written claims, and user edits or links attached to claims, are never deleted. The exact matching rule for re-extracted claims is left to the implementation ADR for extraction.

### Contradiction candidates

Structured claims feed derived contradiction candidates; see ADR 0018. This ADR only requires that extracted claims can carry structured subject, predicate and value fields.

### Retrieval support check

When RAG answer synthesis is added, each cited claim is checked against the retrieved slice: its `evidence_quote` must still occur in a retrieved chunk. The result is a per-claim `supported` / `not_supported` verdict. This is a quote-presence check, not a claim of logical entailment.

### Non-goals

RDF/OWL/SHACL, reasoners, proof certificates, ontology crosswalks and a second knowledge store (ADR 0003). Claims are not automatically treated as true, and paraphrased or multi-sentence reasoning that fails the quote gate must be entered by a human as a note.

## Consequences

- Every extracted claim is auditable in the UI and API: quote, section and span are visible, and surviving re-ingest depends on the preserved Section anchor.
- Extraction jobs must retain rejected candidates and their reasons rather than discard them, which makes extraction quality measurable.
- Some correct claims will fail the strict quote gate; they need a human-written note, which is preferable to silently accepting unattributed model output.
- Implementation is deferred until ingestion, search and the LLM layer exist; the data model intentionally adds only optional properties to existing `Note` nodes.
