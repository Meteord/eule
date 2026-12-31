# 0023. Use PydanticAI for the LLM layer and agent runtime

- Status: Accepted
- Date: 2026-12-31
- Amends: [ADR 0021](0021-llm-provider-boundary.md), [ADR 0022](0022-agentic-graph-rag.md)

## Context

ADR 0021 defines a provider boundary for API-based chat models and ADR 0022 a bounded, read-only agent loop over search and graph tools. Hand-rolling the OpenAI-compatible HTTP client, tool-call schema generation and validation, retries, structured-output parsing, usage limits and deterministic test doubles is a lot of custom plumbing for basic chat, tool calling and structured output, and small protocol differences between OpenAI-compatible servers are easy to get wrong.

PydanticAI is a model-agnostic agent framework from the Pydantic team. It fits the existing stack (Python 3.12, pydantic v2, `uv`, FastAPI): typed tools built from Python functions and Pydantic models, structured output validation, an OpenAI-compatible provider with custom base URLs, usage/token limits, `FunctionModel`/`TestModel` for offline deterministic tests, message history for later multi-turn use and streaming. The decisions that matter to Eule — evidence ledger, quote-presence support checks, read-only tools, budgets, trace shape and API contracts — remain ours.

## Decision

**Use `pydantic-ai-slim[openai]` behind the existing boundaries.** It implements the LLM access of ADR 0021 and the agent loop mechanics of ADR 0022; embeddings and reranking keep their own providers. The dependency is pinned in `uv.lock`; the full `pydantic-ai` meta-package, Logfire instrumentation, MCP servers and the harness are not adopted.

**Thin `backend/app/llm/` wrapper stays.** It owns `EULE_LLM_*` settings (base URL, API key as `SecretStr`, model, timeout, output-token limit), validates configuration, constructs the model (explicit chat-completions interface for OpenAI-compatible endpoints, with a model profile/capability check), maps provider exceptions and usage-limit exhaustion to the application error envelope (`502` for upstream failure/timeout, clear configuration errors), and never logs prompts or secrets. Application modules use the wrapper for model construction and error mapping; agent code may use PydanticAI's `Agent`, tools and run results directly inside `backend/app/agent/`.

**Agent runtime is a PydanticAI `Agent` with explicit app-owned policy.** A dependency object carries the search, walk and reading services into typed tool functions. Tool parameters are Pydantic-validated, tools stay read-only and capped, and the agent uses a structured output type for the final answer with citations and gaps. `UsageLimits` enforces request, tool-call and token caps; a wall-clock timeout wraps each run and `RunUsage` plus message history feed Eule's trace. The evidence ledger, the ADR 0017 support check, citation validation (with at most one bounded feedback retry), persistence rules and the `POST /api/v1/ask` contract stay in Eule code; unsupported or absent evidence is an explicit outcome, not silently repaired by the model. Tool output remains untrusted data. Single-turn first; multi-turn later through `message_history`.

**Tests use PydanticAI's test models.** Scripted `FunctionModel` scenarios cover tool calls, refinement, caps and malformed tool calls; `TestModel` covers fast structural tests; `Agent.override(model=...)` swaps models per test and `ALLOW_MODEL_REQUESTS = False` blocks accidental network calls. No custom fake provider protocol is needed.

## Consequences

- Less custom LLM plumbing: typed tools, structured outputs, tool-call loops, usage accounting and offline test doubles come from a maintained library that matches the project's Pydantic conventions.
- `backend/` gains `pydantic-ai-slim[openai]` and its transitive dependencies (`openai`, HTTP client); still managed by `uv` and pinned by the lockfile.
- OpenAI-compatible endpoints differ in tool-calling and structured-output support; the wrapper must set/validate model capability profiles and fail clearly rather than degrade silently.
- The app depends on PydanticAI's API surface; the thin wrapper and app-owned policy keep the blast radius small for upgrades, and Logfire or harness features stay optional later additions.
- Streaming and multi-turn conversations become additive framework features without reworking the provider layer.
