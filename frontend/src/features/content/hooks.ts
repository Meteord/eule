import { computed, toValue, type MaybeRefOrGetter } from "vue";
import { useQuery } from "@tanstack/vue-query";
import { api, fetchContentBlob } from "@/api/client";
import { queryKeys } from "@/api/queryKeys";
import type { CitationListResponse, FigureResponse, PageParams, SectionResponse } from "@/api/types";
import type { QueryOptionsOverride } from "@/api/hooks/papers";

function enabledValue(enabled: MaybeRefOrGetter<boolean> | undefined): boolean {
    return enabled === undefined ? true : Boolean(toValue(enabled));
}

export function useSectionQuery(sectionId: MaybeRefOrGetter<string | null>, enabled?: MaybeRefOrGetter<boolean>) {
    const resolvedId = computed(() => toValue(sectionId));
    return useQuery<SectionResponse, Error>({
        queryKey: computed(() => queryKeys.sections.detail(resolvedId.value ?? "")),
        queryFn: ({ signal }) => api.get<SectionResponse>(`/sections/${encodeURIComponent(resolvedId.value ?? "")}`, { signal }),
        enabled: computed(() => Boolean(resolvedId.value) && enabledValue(enabled)),
        retry: false
    });
}

export function useFigureQuery(figureId: MaybeRefOrGetter<string | null>, enabled?: MaybeRefOrGetter<boolean>) {
    const resolvedId = computed(() => toValue(figureId));
    return useQuery<FigureResponse, Error>({
        queryKey: computed(() => queryKeys.figures.detail(resolvedId.value ?? "")),
        queryFn: ({ signal }) => api.get<FigureResponse>(`/figures/${encodeURIComponent(resolvedId.value ?? "")}`, { signal }),
        enabled: computed(() => Boolean(resolvedId.value) && enabledValue(enabled)),
        retry: false
    });
}

export function usePaperReferencesQuery(paperId: MaybeRefOrGetter<string>, page: MaybeRefOrGetter<PageParams>, enabled?: MaybeRefOrGetter<boolean>) {
    const resolvedId = computed(() => toValue(paperId));
    const resolvedPage = computed(() => toValue(page));
    return useQuery<CitationListResponse, Error>({
        queryKey: computed(() => queryKeys.papers.references(resolvedId.value, resolvedPage.value)),
        queryFn: ({ signal }) =>
            api.get<CitationListResponse>(`/papers/${encodeURIComponent(resolvedId.value)}/references`, { query: resolvedPage.value, signal }),
        enabled: computed(() => resolvedId.value.length > 0 && enabledValue(enabled)),
        placeholderData: previous => previous,
        retry: false
    });
}

export function usePaperCitationsQuery(paperId: MaybeRefOrGetter<string>, page: MaybeRefOrGetter<PageParams>, enabled?: MaybeRefOrGetter<boolean>) {
    const resolvedId = computed(() => toValue(paperId));
    const resolvedPage = computed(() => toValue(page));
    return useQuery<CitationListResponse, Error>({
        queryKey: computed(() => queryKeys.papers.citations(resolvedId.value, resolvedPage.value)),
        queryFn: ({ signal }) =>
            api.get<CitationListResponse>(`/papers/${encodeURIComponent(resolvedId.value)}/citations`, { query: resolvedPage.value, signal }),
        enabled: computed(() => resolvedId.value.length > 0 && enabledValue(enabled)),
        placeholderData: previous => previous,
        retry: false
    });
}

export interface ContentImageOptions {
    enabled?: MaybeRefOrGetter<boolean>;
    queryOptions?: QueryOptionsOverride<Blob>;
}

export function useContentImageBlob(url: MaybeRefOrGetter<string | null>, options: ContentImageOptions = {}) {
    const resolvedUrl = computed(() => toValue(url));
    return useQuery<Blob, Error>({
        ...options.queryOptions,
        queryKey: computed(() => queryKeys.contentImages.blob(resolvedUrl.value ?? "")),
        queryFn: ({ signal }) => fetchContentBlob(resolvedUrl.value ?? "", signal),
        enabled: computed(() => Boolean(resolvedUrl.value) && enabledValue(options.enabled)),
        staleTime: Infinity,
        retry: false
    });
}
