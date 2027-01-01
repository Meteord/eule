import type { JobResponse, Paper } from "@/api/types";

export function makePaper(overrides: Partial<Paper> = {}): Paper {
    return {
        id: "p1",
        title: "Attention Is All You Need",
        venue: "NeurIPS",
        year: 2017,
        abstract: null,
        manual_fields: [],
        doi: null,
        arxiv_id: null,
        openalex_id: null,
        zotero_key: null,
        external_ids: {},
        status: "ready",
        source: "arxiv",
        has_pdf: true,
        ingest_error: null,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
        category_ids: [],
        rating: null,
        ...overrides
    };
}

export function makeJob(overrides: Partial<JobResponse> = {}): JobResponse {
    return {
        id: "job-1",
        paper_id: "p1",
        stage: "resolve",
        state: "queued",
        attempt_count: 0,
        max_attempts: 3,
        last_error: null,
        created_at: "2026-01-01T00:00:00.000Z",
        updated_at: "2026-01-01T00:00:00.000Z",
        started_at: null,
        finished_at: null,
        next_attempt_at: null,
        ...overrides
    };
}
