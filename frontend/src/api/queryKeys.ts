import type { PapersParams, SearchParams } from "./types";

const papersAll = ["papers"] as const;
const categoriesAll = ["categories"] as const;

export const queryKeys = {
    papers: {
        all: papersAll,
        list: (params: PapersParams = {}) => [...papersAll, "list", params] as const,
        detail: (id: string) => [...papersAll, "detail", id] as const
    },
    search: (params: SearchParams) => ["search", params] as const,
    categories: {
        all: categoriesAll,
        tree: () => [...categoriesAll, "tree"] as const
    }
};
