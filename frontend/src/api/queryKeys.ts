import type { PaperStatus, PapersParams, SearchParams } from "./types";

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
const jobsAll = ["jobs"] as const;
const categoriesAll = ["categories"] as const;

export const papersKeys = {
    all: papersAll,
    lists: () => [...papersAll, "list"] as const,
    list: (p: PapersParams | Partial<PapersListKeyParams> = {}) => [...papersAll, "list", normalizePapersListParams(p)] as const,
    detail: (id: string) => [...papersAll, "detail", id] as const
};

export const jobsKeys = {
    all: jobsAll,
    detail: (id: string) => [...jobsAll, "detail", id] as const
};

export const queryKeys = {
    papers: papersKeys,
    jobs: jobsKeys,
    search: (params: SearchParams) => ["search", params] as const,
    categories: {
        all: categoriesAll,
        tree: () => [...categoriesAll, "tree"] as const
    }
};
