import { computed, toValue, type MaybeRefOrGetter } from "vue";
import { useQuery } from "@tanstack/vue-query";
import { api } from "../client";
import { queryKeys } from "../queryKeys";
import type { SearchParams, SearchResponse } from "../types";
import type { QueryOptionsOverride } from "./papers";

export function useSearch(params: MaybeRefOrGetter<SearchParams>, options: QueryOptionsOverride<SearchResponse> = {}) {
    const resolved = computed(() => toValue(params));
    return useQuery<SearchResponse, Error>({
        ...options,
        queryKey: computed(() => queryKeys.search(resolved.value)),
        queryFn: ({ signal }) => api.get<SearchResponse>("/search", { query: resolved.value, signal }),
        enabled: computed(() => {
            const requested = resolved.value.q.trim().length > 0;
            const optionEnabled = options.enabled === undefined ? true : Boolean(toValue(options.enabled));
            return requested && optionEnabled;
        })
    });
}
