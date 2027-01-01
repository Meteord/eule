# 0026. Web page sources and citations

- Status: Accepted
- Date: 2027-01-01

## Context

Researchers collect mutable web articles and documentation alongside papers. A web page has a URL rather than scholarly identity, changes when refreshed and has no reliable authors or reference list. Papers also cite websites, including sites that have not been or cannot be fetched. Treating pages as papers without PDFs would mix paper identity with mutable content and guessed metadata; storing only fetched pages would leave an incomplete citation graph.

## Decision

- A **web page** is a separate `WebPage` node identified by the conservative normalization of its submitted URL. It stores fetch metadata, the current content hash and raw HTML blob, extractor version and status (`stub`, `queued`, `fetching`, `extracting`, `embedding`, `ready`, `failed`). Redirect and canonical URLs are recorded but never silently replace identity.
- Web pages own `Section` and `Chunk` nodes through the existing relationships, so they share chunk embeddings and search indexes. Headings are ordered sections with a level; they are not mapped to paper section kinds. The first version extracts text, lists, tables as text and code blocks only. It does not extract page figures, run JavaScript or follow links.
- Page ingestion is a worker job with fetch, extract, structure, embed and finalize stages. Direct PDF URLs remain paper sources; a URL returning a PDF or a non-HTML response is rejected by the web source. No crawling, site mirroring, automatic refresh or authentication is supported.
- Fetching resolves DNS and rejects non-public, loopback, link-local, private, multicast and metadata addresses on the initial URL and every redirect. Connections use a checked address with the original hostname for Host and TLS SNI, compression is disabled and response size, redirects and timeouts are bounded. Parsing never executes fetched scripts or renders untrusted HTML in the application origin.
- Extraction keeps raw HTML in the blob store and versioned, deterministic extracted sections in the graph. Re-fetch replaces derived content transactionally, preserves matching section IDs and detaches notes from vanished sections to the page with the existing snapshot properties. A failed refresh keeps the last successful content and records the error.
- URL-only references without a scholarly identifier become unfetched `WebPage` stubs through `CITES {source: "parsed"}` edges. References with a DOI, arXiv or OpenAlex identifier remain paper citations. Existing pages are matched only by exact normalized URL; title matching and automatic merging of redirect or canonical duplicates are not used. Parsing a paper never fetches a cited URL; the user chooses to fetch the stub, which upgrades the same node in place.
- Derived structure handling preserves notes on matching web sections and detaches notes from vanished sections to the page. Creating page notes, categories and ratings through the UI/API is not part of this increment. Ordinary hyperlinks on fetched pages are not citations, and pages do not create `Author` nodes from bylines.

## Consequences

- Papers and pages share structure, embeddings and retrieval without making `Paper` a catch-all document type.
- Operational jobs carry a target type (`paper` or `web_page`); the SQLite queue changes are additive.
- Page content and citations survive refresh, and citation links survive upgrading a stub to a fetched page. Redirect aliases can still create two page nodes; resolving that remains an explicit user action.
- JavaScript-rendered, paywalled and private-network pages fail explicitly. Supporting them requires a separate browser or authenticated-fetch decision.
