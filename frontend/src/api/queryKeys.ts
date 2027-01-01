import type { PageParams, PaperStatus, PapersParams, SearchParams } from "./types";

export interface PapersListKeyParams {
    limit: number;
    offset: number;
    status: PaperStatus | null;
    year: number | null;
}

export function normalizePapersListParams(params: PapersParams | Partial<PapersListKeyParams> = {}): PapersListKeyParams {
    const rawLimit = params.limit;
    const rawOffset = params.offset;
    const limit = typeof rawLimit === "number" && Number.isFinite(rawLimit) ? Math.min(100, Math.max(1, Math.trunc(rawLimit))) : 20;
    const offset = typeof rawOffset === "number" && Number.isFinite(rawOffset) ? Math.max(0, Math.trunc(rawOffset)) : 0;
    const rawYear = params.year;
    const year = typeof rawYear === "number" && Number.isFinite(rawYear) && rawYear >= 1 && rawYear <= 9999 ? Math.trunc(rawYear) : null;
    const status = params.status ?? null;
    return { limit, offset, status, year };
}

const papersAll = ["papers"] as const;
const notesAll = ["notes"] as const;
const jobsAll = ["jobs"] as const;
const categoriesAll = ["categories"] as const;
const searchAll = ["search"] as const;
const sectionsAll = ["sections"] as const;
const figuresAll = ["figures"] as const;
const contentImagesAll = ["content", "image"] as const;

export const papersKeys = {
    all: papersAll,
    lists: () => [...papersAll, "list"] as const,
    list: (p: PapersParams | Partial<PapersListKeyParams> = {}) => [...papersAll, "list", normalizePapersListParams(p)] as const,
    detail: (id: string) => [...papersAll, "detail", id] as const,
    outline: (id: string) => [...papersAll, "detail", id, "outline"] as const,
    references: (id: string, page: PageParams) => [...papersAll, "detail", id, "references", page] as const,
    citations: (id: string, page: PageParams) => [...papersAll, "detail", id, "citations", page] as const,
    related: (id: string, page: PageParams) => [...papersAll, "detail", id, "related", page] as const,
    notes: (id: string, page: PageParams) => [...papersAll, "detail", id, "notes", page] as const,
    pdfHead: (id: string) => [...papersAll, "detail", id, "pdf-head"] as const
};

export const jobsKeys = {
    all: jobsAll,
    detail: (id: string) => [...jobsAll, "detail", id] as const
};

export const queryKeys = {
    papers: papersKeys,
    notes: {
        all: notesAll,
        lists: () => [...notesAll, "list"] as const,
        list: (parent: { type: string; id: string }) => [...notesAll, "list", parent.type, parent.id] as const,
        detail: (id: string) => [...notesAll, "detail", id] as const
    },
    jobs: jobsKeys,
    searchAll,
    search: (params: SearchParams) => [...searchAll, params] as const,
    sections: {
        all: sectionsAll,
        detail: (id: string) => [...sectionsAll, "detail", id] as const
    },
    figures: {
        all: figuresAll,
        detail: (id: string) => [...figuresAll, "detail", id] as const
    },
    categories: {
        all: categoriesAll,
        tree: () => [...categoriesAll, "tree"] as const,
        categoryPapers: (categoryId: string) => [...categoriesAll, "papers", categoryId] as const
    },
    contentImages: {
        all: contentImagesAll,
        blob: (url: string) => [...contentImagesAll, url] as const
    }
};
