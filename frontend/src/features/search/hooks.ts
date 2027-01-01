import { computed, toValue, type MaybeRefOrGetter } from "vue";
import { useInfiniteQuery, type InfiniteData } from "@tanstack/vue-query";
import { search } from "@/api/client";
import { queryKeys } from "@/api/queryKeys";
import type { SearchParams, SearchResponse } from "@/api/types";
import { canonicalTypes, isAllTypes } from "./composables/useSearchUrlState";

export const SEARCH_PAGE_SIZE = 10;
export const MAX_SEARCH_DEPTH = 500;

export interface NormalizedSearchParams extends SearchParams {
    q: string;
}

export function normalizeSearchParams(params: SearchParams): NormalizedSearchParams {
    const normalized: NormalizedSearchParams = { q: params.q.trim() };
    if (params.mode && params.mode !== "hybrid") normalized.mode = params.mode;
    if (params.types && params.types.length > 0) {
        const types = canonicalTypes(params.types);
        if (!isAllTypes(types)) normalized.types = types;
    }
    if (params.category) normalized.category = params.category;
    if (params.year_from !== undefined) normalized.year_from = params.year_from;
    if (params.year_to !== undefined) normalized.year_to = params.year_to;
    if (params.author) normalized.author = params.author;
    if (params.paper_id) normalized.paper_id = params.paper_id;
    if (params.section_kind) normalized.section_kind = params.section_kind;
    if (params.debug) normalized.debug = true;
    return normalized;
}

export function useSearchInfiniteQuery(params: MaybeRefOrGetter<SearchParams | null>) {
    const resolved = computed(() => {
        const value = toValue(params);
        return value ? normalizeSearchParams(value) : null;
    });

    return useInfiniteQuery<SearchResponse, Error, InfiniteData<SearchResponse, number>, readonly unknown[], number>({
        queryKey: computed(() => queryKeys.search(resolved.value ?? { q: "" })),
        queryFn: async ({ pageParam, signal }) => {
            const current = resolved.value;
            if (!current) throw new Error("Search is not active");
            return search({ ...current, top_k: SEARCH_PAGE_SIZE, offset: pageParam }, signal);
        },
        initialPageParam: 0,
        getNextPageParam: (lastPage, allPages) => {
            const fetched = allPages.reduce((sum, page) => sum + page.hits.length, 0);
            if (lastPage.hits.length < SEARCH_PAGE_SIZE) return undefined;
            if (fetched + SEARCH_PAGE_SIZE > MAX_SEARCH_DEPTH) return undefined;
            return fetched;
        },
        enabled: computed(() => resolved.value !== null),
        retry: false
    });
}
