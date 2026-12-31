# 0018. Contradiction surfacing

- Status: Accepted
- Date: 2026-12-31

## Context

Papers disagree with each other: two sources report different headquarters, chairs or founding years for the same entity. Eule already models user-authored disagreement as `(:Note)-[:CONTRADICTS]->(:Note)` links (ADR 0005), and ADR 0017 introduces machine-extracted claims with verbatim evidence. Nothing yet points a researcher at disagreements they have not noticed themselves.

Open Ontologies surfaces contradictions by finding claims about the same entity and single-valued property with different values, showing both source sentences, and listing the entity and relation normalisations that made the comparison possible. Eule adopts that pattern as a derived view over its own claims.

## Decision

### Structured claim tuple

A `claim` Note may carry optional properties `claim_subject`, `claim_predicate` and `claim_value`. Only structured claims are comparable; human claims are welcome to leave these fields empty. Extracted claims get them from the extractor (ADR 0017).

### Predicate cardinality registry

Configuration declares the known predicates with a `single_valued` flag and any synonym mapping. Predicates such as headquarters location, board chair or founding year are single-valued; predicates such as "cites" or "evaluated on" are not. Only claims with single-valued predicates produce contradiction candidates. The configuration mechanism is chosen at implementation.

### Candidate rule

Two structured claims form a candidate when they share the same normalised subject and predicate and have different normalised values. Candidates are found both within one paper and across papers, and the candidate records which it is. A claim is never paired with itself, and values that normalise equal do not produce a candidate.

### Normalisations are visible

Entity alias rules and predicate synonym rules from the registry map surface forms to canonical subjects and predicates. Every candidate lists the steps that made its two claims comparable (for example "treated 'Pellingham Freight' as 'Pellingham Freight LLP' — legal form"), so a wrong match is explainable and can be fixed in the registry.

### Derived on read, never user data

Candidates are computed on read from claims and registry configuration. No `Conflict` node, relationship or stored candidate is written to the graph. A candidate carries both claim ids, both values, both evidence quotes with paper and section context, whether the pair is within or across papers, and the normalisation steps applied.

### Human confirms

Candidates never create `CONTRADICTS` edges automatically. Confirming a candidate creates the existing `(:Note)-[:CONTRADICTS]->(:Note)` link (ADR 0005) between the two claim notes, authored by the acting user; pairs already linked by `CONTRADICTS` in either direction are not shown as candidates again.

No dismiss action exists in the first cut. A candidate that stays wrong until an alias or claim is corrected remains visible; suppression of candidates is out of scope, in the same way ADR 0016 leaves parsed-citation suppression out of scope.

### API and UI

`GET /api/v1/conflicts` returns candidates with the standard list envelope and filters (paper, within/cross-paper), following ADR 0015. The SPA has a conflicts view listing each candidate with both quotes side by side and a confirm action that creates the `CONTRADICTS` link; paper detail links to the paper's candidates.

### Non-goals

Automatic resolution of disagreements, contradiction detection over free-text notes without structured claims, and NLP matching beyond the normalisation registry.

## Consequences

- Disagreements between papers become discoverable without trusting the extractor or the researcher's memory.
- The feature has no value until structured claims exist, so implementation follows claim extraction; the registry also needs occasional maintenance.
- False positives persist until the underlying claim or alias rule is fixed, because there is no dismiss action.
- Computing candidates on read is adequate for a small local graph; a materialised view is a later change if the graph grows.
- Confirmed contradictions add user-authored `CONTRADICTS` links, so the existing note-link API and UI represent them without a new relationship type.
