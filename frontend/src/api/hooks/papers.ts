import { computed, toValue, type MaybeRefOrGetter } from "vue";
import { keepPreviousData, useQuery, type UseQueryOptions } from "@tanstack/vue-query";
import { api } from "../client";
import { listPapers } from "../papers";
import { normalizePapersListParams, papersKeys, type PapersListKeyParams } from "../queryKeys";
import type { Paper, PaperListResponse, PapersParams } from "../types";
import { isActivePaperStatus } from "@/features/ingest/validation";

export type QueryOptionsOverride<TData> = Omit<UseQueryOptions<TData, Error>, "queryKey" | "queryFn" | "enabled"> & {
    enabled?: MaybeRefOrGetter<boolean>;
};

function isEnabled(enabled: unknown): boolean {
    if (enabled === undefined) return true;
    return Boolean(toValue(enabled as MaybeRefOrGetter<boolean>));
}

function toQueryParams(params: PapersListKeyParams): PapersParams {
    const query: PapersParams = { limit: params.limit, offset: params.offset };
    if (params.status !== null) query.status = params.status;
    if (params.year !== null) query.year = params.year;
    return query;
}

export function usePapers(params: MaybeRefOrGetter<PapersParams | Partial<PapersListKeyParams>> = {}, options: QueryOptionsOverride<PaperListResponse> = {}) {
    const normalizedParams = computed(() => normalizePapersListParams(toValue(params)));
    return useQuery<PaperListResponse, Error>({
        ...options,
        queryKey: computed(() => papersKeys.list(normalizedParams.value)),
        queryFn: ({ signal }) => listPapers(toQueryParams(normalizedParams.value), signal),
        enabled: computed(() => isEnabled(options.enabled)),
        placeholderData: keepPreviousData,
        staleTime: 0,
        refetchInterval: query => {
            const items = query.state.data?.items;
            if (!items) return false;
            return items.some(item => isActivePaperStatus(item.status)) ? 4000 : false;
        },
        refetchIntervalInBackground: false
    });
}

export function usePaper(id: MaybeRefOrGetter<string>, options: QueryOptionsOverride<Paper> = {}) {
    const resolvedId = computed(() => toValue(id));
    return useQuery<Paper, Error>({
        ...options,
        queryKey: computed(() => papersKeys.detail(resolvedId.value)),
        queryFn: ({ signal }) => api.get<Paper>(`/papers/${encodeURIComponent(resolvedId.value)}`, { signal }),
        enabled: computed(() => resolvedId.value.length > 0 && isEnabled(options.enabled))
    });
}
