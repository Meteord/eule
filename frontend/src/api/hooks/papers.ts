import { computed, toValue, type MaybeRefOrGetter } from "vue";
import { useQuery, type UseQueryOptions } from "@tanstack/vue-query";
import { api } from "../client";
import { queryKeys } from "../queryKeys";
import type { Paper, PaperListResponse, PapersParams } from "../types";

export type QueryOptionsOverride<TData> = Omit<UseQueryOptions<TData, Error>, "queryKey" | "queryFn" | "enabled"> & {
    enabled?: MaybeRefOrGetter<boolean>;
};

function isEnabled(enabled: unknown): boolean {
    if (enabled === undefined) return true;
    return Boolean(toValue(enabled as MaybeRefOrGetter<boolean>));
}

export function usePapers(params: MaybeRefOrGetter<PapersParams> = {}, options: QueryOptionsOverride<PaperListResponse> = {}) {
    return useQuery<PaperListResponse, Error>({
        ...options,
        queryKey: computed(() => queryKeys.papers.list(toValue(params))),
        queryFn: ({ signal }) => api.get<PaperListResponse>("/papers", { query: toValue(params), signal }),
        enabled: computed(() => isEnabled(toValue(options.enabled)))
    });
}

export function usePaper(id: MaybeRefOrGetter<string>, options: QueryOptionsOverride<Paper> = {}) {
    const resolvedId = computed(() => toValue(id));
    return useQuery<Paper, Error>({
        ...options,
        queryKey: computed(() => queryKeys.papers.detail(resolvedId.value)),
        queryFn: ({ signal }) => api.get<Paper>(`/papers/${encodeURIComponent(resolvedId.value)}`, { signal }),
        enabled: computed(() => resolvedId.value.length > 0 && isEnabled(toValue(options.enabled)))
    });
}
