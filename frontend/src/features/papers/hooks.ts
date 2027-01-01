import { computed, toValue, type MaybeRefOrGetter } from "vue";
import { useQuery, useQueryClient } from "@tanstack/vue-query";
import { api, headPaperPdf } from "@/api/client";
import { useApiMutation } from "@/composables/useApiMutation";
import { queryKeys } from "@/api/queryKeys";
import type { NoteListResponse, PageParams, Paper, PaperOutlineResponse, PaperUpdateRequest, RatingResponse, RelatedPaperListResponse } from "@/api/types";
import { isActivePaperStatus } from "@/features/ingest/validation";

function enabledValue(enabled: MaybeRefOrGetter<boolean> | undefined): boolean {
    return enabled === undefined ? true : Boolean(toValue(enabled));
}

export function usePaperQuery(id: MaybeRefOrGetter<string>) {
    const resolvedId = computed(() => toValue(id));
    return useQuery<Paper, Error>({
        queryKey: computed(() => queryKeys.papers.detail(resolvedId.value)),
        queryFn: ({ signal }) => api.get<Paper>(`/papers/${encodeURIComponent(resolvedId.value)}`, { signal }),
        enabled: computed(() => resolvedId.value.length > 0),
        staleTime: 30_000,
        retry: false,
        refetchInterval: query => {
            const paper = query.state.data;
            return paper && isActivePaperStatus(paper.status) ? 2000 : false;
        },
        refetchIntervalInBackground: false
    });
}

export function usePaperOutlineQuery(id: MaybeRefOrGetter<string>, enabled?: MaybeRefOrGetter<boolean>) {
    const resolvedId = computed(() => toValue(id));
    return useQuery<PaperOutlineResponse, Error>({
        queryKey: computed(() => queryKeys.papers.outline(resolvedId.value)),
        queryFn: ({ signal }) => api.get<PaperOutlineResponse>(`/papers/${encodeURIComponent(resolvedId.value)}/outline`, { signal }),
        enabled: computed(() => resolvedId.value.length > 0 && enabledValue(enabled)),
        retry: false
    });
}

export function usePaperPdfHeadQuery(id: MaybeRefOrGetter<string>, hasPdf: MaybeRefOrGetter<boolean>) {
    const resolvedId = computed(() => toValue(id));
    return useQuery<boolean, Error>({
        queryKey: computed(() => queryKeys.papers.pdfHead(resolvedId.value)),
        queryFn: async ({ signal }) => {
            await headPaperPdf(resolvedId.value, signal);
            return true;
        },
        enabled: computed(() => resolvedId.value.length > 0 && Boolean(toValue(hasPdf))),
        staleTime: 30_000,
        retry: false
    });
}

export function usePaperRelatedQuery(paperId: MaybeRefOrGetter<string>, page: MaybeRefOrGetter<PageParams>, enabled?: MaybeRefOrGetter<boolean>) {
    const resolvedId = computed(() => toValue(paperId));
    const resolvedPage = computed(() => toValue(page));
    return useQuery<RelatedPaperListResponse, Error>({
        queryKey: computed(() => queryKeys.papers.related(resolvedId.value, resolvedPage.value)),
        queryFn: ({ signal }) =>
            api.get<RelatedPaperListResponse>(`/papers/${encodeURIComponent(resolvedId.value)}/related`, { query: resolvedPage.value, signal }),
        enabled: computed(() => resolvedId.value.length > 0 && enabledValue(enabled)),
        placeholderData: previous => previous,
        retry: false
    });
}

export function usePaperNotesQuery(paperId: MaybeRefOrGetter<string>, page: MaybeRefOrGetter<PageParams>, enabled?: MaybeRefOrGetter<boolean>) {
    const resolvedId = computed(() => toValue(paperId));
    const resolvedPage = computed(() => toValue(page));
    return useQuery<NoteListResponse, Error>({
        queryKey: computed(() => queryKeys.papers.notes(resolvedId.value, resolvedPage.value)),
        queryFn: ({ signal }) =>
            api.get<NoteListResponse>("/notes", {
                query: { parent: `paper:${resolvedId.value}`, ...resolvedPage.value },
                signal
            }),
        enabled: computed(() => resolvedId.value.length > 0 && enabledValue(enabled)),
        placeholderData: previous => previous,
        retry: false
    });
}

export function usePaperRatingMutation(id: MaybeRefOrGetter<string>) {
    const queryClient = useQueryClient();
    return useApiMutation<RatingResponse, Error, 1 | 2 | 3 | 4 | 5>(
        {
            mutationFn: relevance => {
                const resolvedId = toValue(id);
                return api.put<RatingResponse>(`/papers/${encodeURIComponent(resolvedId)}/rating`, { relevance });
            },
            onSuccess: async data => {
                const resolvedId = toValue(id);
                queryClient.setQueryData<Paper>(queryKeys.papers.detail(resolvedId), old => (old ? { ...old, rating: data.relevance } : old));
                await queryClient.invalidateQueries({ queryKey: queryKeys.papers.lists() });
            }
        },
        { successMessage: "Rating saved" }
    );
}

export function usePaperMetadataMutation(id: MaybeRefOrGetter<string>) {
    const queryClient = useQueryClient();
    return useApiMutation<Paper, Error, PaperUpdateRequest>(
        {
            mutationFn: body => {
                const resolvedId = toValue(id);
                return api.patch<Paper>(`/papers/${encodeURIComponent(resolvedId)}`, body);
            },
            onSuccess: async updated => {
                const resolvedId = toValue(id);
                queryClient.setQueryData<Paper>(queryKeys.papers.detail(resolvedId), updated);
                await Promise.all([
                    queryClient.invalidateQueries({ queryKey: queryKeys.papers.lists() }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.papers.outline(resolvedId) }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.searchAll })
                ]);
            }
        },
        { successMessage: "Metadata updated" }
    );
}
