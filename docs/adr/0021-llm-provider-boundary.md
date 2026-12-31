# 0021. LLM provider boundary for API-based models

- Status: Accepted
- Date: 2026-12-31

## Context

LLM features (query expansion, reranking, claim extraction, summaries, RAG answer synthesis) were deferred until the data model and retrieval existed; ADR 0017 and ADR 0018 already decide how LLM output must be gated and audited. The agentic Graph RAG layer (ADR 0022) needs chat models with tool calling. Models are external APIs chosen and changed by configuration, like embedding models (ADR 0009). Tests must stay offline, upstream failures must be explicit rather than silently degrading (as in issue #38), and prompts or keys must not leak into logs or graphs.

## Decision

**One provider interface, configured like embeddings.** A new `backend/app/llm/` package defines a vendor-neutral chat provider protocol: a request carries typed messages (system, user, assistant, tool result), tool definitions and generation limits; a response returns the assistant text and/or tool calls with structured token usage and the model name. The provider executes nothing: no tool calls are run and no loops live here. Provider configuration is validated like the embedding registry, and missing configuration fails clearly when an LLM-backed feature is requested instead of pretending the feature works.

**First adapter is `openai_compatible`.** It targets the OpenAI-compatible chat-completions API so OpenAI and any compatible endpoint (gateways, hosted models) work through one implementation and configuration (`EULE_LLM_BASE_URL`, key, model, timeout, retry bounds, response-size bound, output-token limit). Settings are validated at startup when present, secrets use `SecretStr` and are never logged. Timeouts, response-size bounds, bounded retries with backoff for transient failures (timeouts, 429, 5xx) and typed errors (configuration, upstream, timeout, invalid response) follow the existing external-service behaviour; 4xx client errors are not retried. Calls go through the API process for interactive features and the worker for ingestion-time LLM jobs, using the same interface.

**Tool calling is part of the contract.** Request/response shapes carry tool definitions and tool calls so the agent layer (ADR 0022) can drive retrieval and graph tools. Parsing of malformed or unknown tool calls returns a typed invalid-response error rather than guessed arguments.

**Tests and operations.** A scripted fake provider makes unit and integration tests deterministic and network-free; the HTTP adapter is covered by contract tests against a local stub transport. Every response records model and token usage so callers can trace cost and enforce budgets. Upstream failures map to the standard error envelope (502); no automatic fallback to a non-LLM answer.

## Consequences

- Models are swappable by configuration, tests stay offline, and failure modes are explicit and consistent with embeddings and parsing.
- Nondeterministic model behaviour enters the system; evaluation runs must record the model and settings, and responses should be traceable (ADR 0022).
- Cost becomes a first-class operational concern: callers enforce rounds, tool-call and token budgets; usage is reported per request.
- LLM calls add latency and failure surface to `/ask`; streaming and prompt/model caching remain additive later changes.
- Reranking and embeddings keep their own provider boundaries rather than being forced through this chat interface.
