// Hand-written API request/response types matching the FastAPI schemas (ADR 0015).
// Field names stay in snake_case; generated types from OpenAPI are a follow-up.

// --- Errors and pagination ---

export interface ErrorDetail {
    code: string;
    message: string;
    details: Record<string, unknown>;
}

export interface ApiErrorEnvelope {
    error: ErrorDetail;
}

export interface Paginated<T> {
    items: T[];
    limit: number;
    offset: number;
    total: number;
}

// --- Health ---

export interface HealthResponse {
    status: "ok";
    neo4j: "ok";
}

// --- Papers ---

export type EditableField = "title" | "venue" | "year" | "abstract";
export type PaperStatus = "stub" | "queued" | "fetching" | "parsing" | "embedding" | "ready" | "failed";

export interface Paper {
    id: string;
    title: string | null;
    venue: string | null;
    year: number | null;
    abstract: string | null;
    manual_fields: EditableField[];
    doi: string | null;
    arxiv_id: string | null;
    openalex_id: string | null;
    zotero_key: string | null;
    external_ids: Record<string, unknown>;
    status: PaperStatus;
    source: string | null;
    has_pdf: boolean;
    ingest_error: string | null;
    created_at: string;
    updated_at: string;
    category_ids: string[];
    rating: number | null;
}

export type PaperListResponse = Paginated<Paper>;

export type PaperUpdateRequest = {
    title?: string | null;
    venue?: string | null;
    year?: number | null;
    abstract?: string | null;
};

export type PapersParams = {
    limit?: number;
    offset?: number;
    status?: PaperStatus;
    year?: number;
    category?: string;
};

export type PaperListParams = {
    limit?: number;
    offset?: number;
    status?: PaperStatus | null;
    year?: number | null;
    category?: string | null;
};

// --- Ingestion and jobs ---

export type JobStage = "resolve" | "fetch" | "parse" | "structure" | "embed" | "finalize";
export type JobState = "queued" | "running" | "retrying" | "succeeded" | "failed";

export interface PaperIngestResponse {
    paper_id: string;
    job_id: string;
    status: PaperStatus;
}

export interface JobResponse {
    id: string;
    paper_id: string;
    stage: JobStage;
    state: JobState;
    attempt_count: number;
    max_attempts: number;
    last_error: string | null;
    created_at: string;
    updated_at: string;
    started_at: string | null;
    finished_at: string | null;
    next_attempt_at: string | null;
}

export interface IngestJsonRequest {
    source: "url" | "identifier";
    value: string;
}

export interface UploadMetadata {
    title?: string;
    venue?: string;
    year?: number;
    abstract?: string;
    doi?: string;
    arxiv_id?: string;
    openalex_id?: string;
}

export type IngestInput = { mode: "upload"; file: File; metadata?: UploadMetadata } | { mode: "url"; value: string } | { mode: "identifier"; value: string };

// --- Search ---

export type SearchMode = "hybrid" | "keyword" | "semantic";
export type SearchType = "paper" | "note" | "figure";
export type SectionKind = "abstract" | "introduction" | "methods" | "results" | "discussion" | "references" | "other";

export interface SearchPaperContext {
    id: string;
    title: string | null;
    year: number | null;
    venue: string | null;
}

export interface SearchSectionContext {
    id: string | null;
    title: string | null;
    kind: string | null;
}

export interface SearchSourceDebug {
    source: string;
    rank: number;
    score: number;
    rrf_score: number;
}

export interface SearchDebug {
    sources: SearchSourceDebug[];
}

export interface SearchPaperPayload {
    paper: SearchPaperContext;
    section: SearchSectionContext | null;
    chunk_id: string | null;
}

export interface SearchNotePayload {
    title: string | null;
    kind: string | null;
    paper: SearchPaperContext | null;
}

export interface SearchFigurePayload {
    label: string | null;
    caption: string | null;
    ocr_text: string | null;
    page: number | null;
    image_url: string | null;
    paper: SearchPaperContext | null;
}

export interface SearchPaperHit {
    type: "paper";
    id: string;
    score: number;
    snippet: string | null;
    payload: SearchPaperPayload;
    debug: SearchDebug | null;
}

export interface SearchNoteHit {
    type: "note";
    id: string;
    score: number;
    snippet: string | null;
    payload: SearchNotePayload;
    debug: SearchDebug | null;
}

export interface SearchFigureHit {
    type: "figure";
    id: string;
    score: number;
    snippet: string | null;
    payload: SearchFigurePayload;
    debug: SearchDebug | null;
}

export type SearchHit = SearchPaperHit | SearchNoteHit | SearchFigureHit;

export interface SearchResponse {
    query: string;
    mode: SearchMode;
    top_k: number;
    offset: number;
    total: number;
    hits: SearchHit[];
}

export type SearchParams = {
    q: string;
    mode?: SearchMode;
    types?: SearchType[];
    top_k?: number;
    offset?: number;
    category?: string;
    year_from?: number;
    year_to?: number;
    author?: string;
    paper_id?: string;
    section_kind?: SectionKind;
    debug?: boolean;
};

// --- Categories ---

export interface Category {
    id: string;
    name: string;
    description: string | null;
    parent_id: string | null;
}

export interface CategoryTreeNode extends Category {
    children: CategoryTreeNode[];
}

export interface CategoryListResponse {
    items: CategoryTreeNode[];
    total: number;
}

export type CategoryCreateRequest = {
    name: string;
    description?: string | null;
    parent_id?: string | null;
};
