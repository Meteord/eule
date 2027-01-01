import type {
    CategoryListResponse,
    CitationItem,
    CitationListResponse,
    FigureAnchor,
    FigureResponse,
    JobResponse,
    NoteListResponse,
    NoteResponse,
    Paper,
    PaperOutlineResponse,
    RelatedPaperListResponse,
    SearchFigureHit,
    SearchNoteHit,
    SearchPaperHit,
    SearchResponse,
    SectionResponse
} from "@/api/types";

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

export const PAPER: Paper = {
    id: "p1",
    title: "Attention Is All You Need",
    venue: "NeurIPS",
    year: 2017,
    abstract: "The Transformer architecture.",
    manual_fields: [],
    doi: "10.1000/xyz",
    arxiv_id: "1706.03762",
    openalex_id: "W123",
    zotero_key: null,
    external_ids: {},
    status: "ready",
    source: "arxiv",
    has_pdf: true,
    ingest_error: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    category_ids: ["c1"],
    rating: null
};

export const CATEGORIES: CategoryListResponse = {
    items: [
        {
            id: "c1",
            name: "Machine Learning",
            description: null,
            parent_id: null,
            children: [
                {
                    id: "c2",
                    name: "Transformers",
                    description: null,
                    parent_id: "c1",
                    children: []
                }
            ]
        }
    ],
    total: 2
};

export const OUTLINE: PaperOutlineResponse = {
    paper_id: "p1",
    title: PAPER.title,
    sections: [
        { id: "s1", title: "Introduction", kind: "introduction", order: 0, chunk_count: 2 },
        { id: "s2", title: "Methods", kind: "methods", order: 1, chunk_count: 1 }
    ],
    figures: [
        {
            id: "f1",
            label: "Figure 1",
            caption: "Transformer architecture",
            page: 2,
            bbox: [0, 0, 10, 10],
            order: 0,
            image_url: "/api/v1/figures/f1/image"
        }
    ]
};

export const SECTION: SectionResponse = {
    id: "s1",
    paper_id: "p1",
    title: "Introduction",
    kind: "introduction",
    order: 0,
    text: "Transformers changed natural language processing.\n\nThey rely on attention.",
    chunks: [
        {
            id: "ch1",
            order: 0,
            text: "Transformers changed natural language processing.\n\nThey rely on",
            token_count: 8,
            char_start: 0,
            char_end: 63
        },
        { id: "ch2", order: 1, text: "They rely on attention.", token_count: 4, char_start: 51, char_end: 74 }
    ]
};

export function makeSection(overrides: Partial<SectionResponse> = {}): SectionResponse {
    return { ...SECTION, ...overrides };
}

export const FIGURE: FigureResponse = {
    id: "f1",
    paper_id: "p1",
    label: "Figure 1",
    caption: "Transformer architecture",
    ocr_text: "Encoder Decoder",
    page: 2,
    bbox: [0, 0, 10, 10],
    order: 0,
    image_url: "/api/v1/figures/f1/image"
};

export const FIGURE_ANCHOR: FigureAnchor = {
    id: "f1",
    label: "Figure 1",
    caption: "Transformer architecture",
    page: 2,
    bbox: [0, 0, 10, 10],
    order: 0,
    image_url: "/api/v1/figures/f1/image"
};

export const PAPER_HIT: SearchPaperHit = {
    type: "paper",
    id: "p1",
    score: 0.032,
    snippet: "Transformers rely on attention.",
    payload: {
        paper: { id: "p1", title: "Attention Is All You Need", year: 2017, venue: "NeurIPS" },
        section: { id: "s1", title: "Introduction", kind: "introduction" },
        chunk_id: "ch1"
    },
    debug: {
        sources: [{ source: "text_fulltext", rank: 1, score: 4.2, rrf_score: 0.016 }]
    }
};

export const NOTE_HIT: SearchNoteHit = {
    type: "note",
    id: "n1",
    score: 0.016,
    snippet: "My note on attention",
    payload: {
        title: "Attention note",
        kind: "note",
        paper: { id: "p1", title: "Attention Is All You Need", year: 2017, venue: "NeurIPS" }
    },
    debug: null
};

export const FIGURE_HIT: SearchFigureHit = {
    type: "figure",
    id: "f1",
    score: 0.02,
    snippet: "Transformer architecture diagram",
    payload: {
        label: "Figure 1",
        caption: "Transformer architecture",
        ocr_text: "Encoder Decoder",
        page: 2,
        image_url: "/api/v1/figures/f1/image",
        paper: { id: "p1", title: "Attention Is All You Need", year: 2017, venue: "NeurIPS" }
    },
    debug: null
};

export function searchResponse(overrides: Partial<SearchResponse> = {}): SearchResponse {
    return {
        query: "attention",
        mode: "hybrid",
        top_k: 10,
        offset: 0,
        total: 3,
        hits: [PAPER_HIT, NOTE_HIT, FIGURE_HIT],
        ...overrides
    };
}

export const CITATION_ITEM: CitationItem = {
    paper_id: "p2",
    title: "Cited Paper",
    venue: "ICML",
    year: 2018,
    status: "ready",
    doi: null,
    arxiv_id: null,
    openalex_id: null,
    source: "parsed",
    context: "as shown in [12]"
};

export const MANUAL_CITATION_ITEM: CitationItem = {
    ...CITATION_ITEM,
    paper_id: "p3",
    title: "Manually Linked Paper",
    source: "manual",
    context: null
};

export function citationList(overrides: Partial<CitationListResponse> = {}): CitationListResponse {
    return { items: [CITATION_ITEM, MANUAL_CITATION_ITEM], limit: 20, offset: 0, total: 2, ...overrides };
}

export function relatedList(overrides: Partial<RelatedPaperListResponse> = {}): RelatedPaperListResponse {
    return {
        items: [
            {
                id: "p9",
                title: "Related Paper",
                year: 2019,
                venue: "ICLR",
                score: 0.7,
                reasons: [{ type: "citation", description: "Shares citation", detail: "both cite p4" }]
            }
        ],
        limit: 10,
        offset: 0,
        total: 1,
        ...overrides
    };
}

export const NOTE: NoteResponse = {
    id: "n1",
    kind: "note",
    title: "Attention note",
    body: "This is a long note body about attention and transformers.",
    parent: { type: "paper", id: "p1" },
    citations: [],
    links: [],
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    detached_from_type: null,
    detached_from_id: null,
    detached_from_label: null,
    detached_from_snapshot: null,
    category_ids: [],
    rating: 4
};

export function noteList(overrides: Partial<NoteListResponse> = {}): NoteListResponse {
    return { items: [NOTE], limit: 5, offset: 0, total: 1, ...overrides };
}
