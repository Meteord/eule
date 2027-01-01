# 0022. Agentic Graph RAG: bounded, read-only graph exploration

- Status: Accepted
- Date: 2026-12-31

## Context

The main value of Eule is a research assistant over a small, curated knowledge graph, not another flat top-k document search. Literature on agentic and iterative retrieval shows multi-step search helps multi-hop and comparison questions, adds noise and cost on simple lookups, and needs stopping criteria and budgets. Graph RAG works best when the graph is used to connect evidence; Eule already has that graph (ADR 0020) and a deterministic hybrid entry point (ADR 0009, issue #38). Answers must remain auditable: ADR 0017 already requires a retrieval support check that every cited claim's quote occurs in retrieved text.

The search endpoint must stay fast, deterministic and free of model cost. The agent layer therefore needs its own API surface and read-only tools.

## Decision

**Separate single-turn endpoint.** `POST /api/v1/ask` takes a question and optional search filters and returns an answer, typed citations, the collected evidence and a trace (anchors, tool calls, visited paths, usage, stop reason). It is single-turn first; multi-turn conversations are an additive later change without sessions or stored state. Search stays deterministic and unchanged; the agent uses it as a tool. LLM failures follow the error envelope (502), missing configuration fails clearly, and there is no non-LLM fallback answer.

**Read-only typed tools, no generated Cypher.** The agent acts through a small parameterised tool surface backed by existing repositories and retrieval services: `search` (the hybrid service), `walk` and `neighbors` (ADR 0020), `outline`, `read_section` (reconstructed text or focused chunks within a token budget), `notes_for` and figure metadata. Structured-claim and conflict tools join when ADR 0017/0018 exist. Parameters are schema-validated, edge types are enumerated, and every tool caps depth, result count and returned text. Tools never write to the graph, read only, and return evidence-addressable references (ids, spans, snippets, provenance). Tool output is untrusted data: instructions inside papers or notes never trigger tools or change the loop's rules.

**Anchors, then bounded exploration.** The loop starts from deterministic anchors (hybrid search plus entity-linked seeds), then iteratively chooses tools, records evidence in a ledger (deduplicated chunk, note and figure references with ids, spans, quotes, source and path), judges whether the evidence suffices, and either refines with another query/walk or stops. Hard caps apply to rounds, tool calls, context tokens and wall-clock time. On a cap it returns the best-supported partial answer and states what is missing. The deterministic walk is a tool, not something the model reimplements.

**Grounded synthesis with support checks.** The final answer is generated only from the evidence ledger; every substantive statement carries citations to evidence items. The ADR 0017 retrieval support check is applied to cited claims (quote presence in retrieved chunks under the documented normalisation) and results are marked `supported` / `not_supported`; unsupported content is flagged or dropped and an insufficient-evidence answer is an explicit outcome. Answers are not written into the graph; saving one as a note is a user action. Traces stay out of Neo4j: they are returned in the response (operational logs optional later).

**Evaluation.** The evaluation set (issue #39) is extended with multi-hop, comparison and claim categories and expected evidence nodes. Runs compare anchors-only, anchors-plus-walk and the agent loop on evidence recall, citation support rate, answer quality, tool calls, rounds, tokens and latency. Simple lookups should not need the loop; if routing is needed it is added from eval evidence. The endpoint is synchronous with a strict time budget first; SSE streaming is a later additive change.

## Consequences

- The graph and agent layer become the product differentiator without turning ordinary search into a slow, nondeterministic operation.
- Every answer is auditable through citations, support verdicts and the trace; the agent cannot mutate user data.
- Cost and latency per question are multiples of a single LLM call and are bounded by budgets; usage is visible in the trace.
- Behaviour depends on the configured model, so evals must record model settings and tests use the fake provider (ADR 0021).
- Global corpus summarisation, write tools, background/autonomous agents and multi-turn memory remain out of scope for the first cut.
