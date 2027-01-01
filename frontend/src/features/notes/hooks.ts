import { computed, toValue, type MaybeRefOrGetter } from "vue";
import { useInfiniteQuery, useQuery, useQueryClient, type InfiniteData, type MutationOptions } from "@tanstack/vue-query";
import { isApiError } from "@/api/client";
import { queryKeys } from "@/api/queryKeys";
import { createNote, deleteNote, getNote, listNotes, updateNote } from "@/api/notes";
import { setNoteRating } from "@/api/ratings";
import type { NoteCreateRequest, NoteListResponse, NoteParent, NoteResponse, NoteUpdateRequest, RatingResponse } from "@/api/types";
import { useApiMutation } from "@/composables/useApiMutation";

export const NOTES_PAGE_SIZE = 20;

export function useNotesByParent(parent: MaybeRefOrGetter<NoteParent>, enabled?: MaybeRefOrGetter<boolean>) {
    const resolvedParent = computed(() => toValue(parent));
    return useInfiniteQuery<NoteListResponse, Error, InfiniteData<NoteListResponse, number>, readonly unknown[], number>({
        queryKey: computed(() => queryKeys.notes.list(resolvedParent.value)),
        queryFn: ({ pageParam, signal }) =>
            listNotes(
                {
                    parent: resolvedParent.value,
                    limit: NOTES_PAGE_SIZE,
                    offset: pageParam
                },
                signal
            ),
        initialPageParam: 0,
        getNextPageParam: lastPage => {
            const nextOffset = lastPage.offset + lastPage.items.length;
            if (lastPage.items.length === 0 || nextOffset >= lastPage.total) return undefined;
            return nextOffset;
        },
        enabled: computed(() => Boolean(resolvedParent.value.id) && (enabled === undefined ? true : Boolean(toValue(enabled)))),
        retry: false
    });
}

export function useNoteQuery(id: MaybeRefOrGetter<string>, enabled?: MaybeRefOrGetter<boolean>) {
    const resolvedId = computed(() => toValue(id));
    return useQuery<NoteResponse, Error>({
        queryKey: computed(() => queryKeys.notes.detail(resolvedId.value)),
        queryFn: ({ signal }) => getNote(resolvedId.value, signal),
        enabled: computed(() => resolvedId.value.length > 0 && (enabled === undefined ? true : Boolean(toValue(enabled)))),
        retry: false
    });
}

type NoteMutationOptions<TData, TVariables> = MutationOptions<TData, Error, TVariables, unknown> & {
    successMessage?: string;
};

async function invalidateNotes(queryClient: ReturnType<typeof useQueryClient>) {
    await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.notes.all }),
        queryClient.invalidateQueries({ queryKey: queryKeys.papers.all }),
        queryClient.invalidateQueries({ queryKey: queryKeys.searchAll })
    ]);
}

export function useCreateNote(options: NoteMutationOptions<NoteResponse, NoteCreateRequest> = {}) {
    const queryClient = useQueryClient();
    const { successMessage, onSuccess, ...rest } = options;
    return useApiMutation<NoteResponse, Error, NoteCreateRequest, unknown>(
        {
            ...rest,
            mutationFn: payload => createNote(payload),
            onSuccess: async (data, variables, result, context) => {
                await invalidateNotes(queryClient);
                await onSuccess?.(data, variables, result, context);
            }
        },
        { successMessage: successMessage ?? "Note created" }
    );
}

export function useUpdateNote(options: NoteMutationOptions<NoteResponse, { id: string; body: NoteUpdateRequest }> = {}) {
    const queryClient = useQueryClient();
    const { successMessage, onSuccess, ...rest } = options;
    return useApiMutation<NoteResponse, Error, { id: string; body: NoteUpdateRequest }, unknown>(
        {
            ...rest,
            mutationFn: ({ id, body }) => updateNote(id, body),
            onSuccess: async (data, variables, result, context) => {
                queryClient.setQueryData(queryKeys.notes.detail(variables.id), data);
                await invalidateNotes(queryClient);
                await onSuccess?.(data, variables, result, context);
            }
        },
        { successMessage: successMessage ?? "Note saved" }
    );
}

export function useDeleteNote(options: NoteMutationOptions<void, string> = {}) {
    const queryClient = useQueryClient();
    const { successMessage, onSuccess, onError, ...rest } = options;
    return useApiMutation<void, Error, string, unknown>(
        {
            ...rest,
            mutationFn: id => deleteNote(id),
            onSuccess: async (data, variables, result, context) => {
                await invalidateNotes(queryClient);
                await onSuccess?.(data, variables, result, context);
            },
            onError: async (error, variables, result, context) => {
                if (isApiError(error) && error.code === "note_has_children") {
                    await queryClient.invalidateQueries({ queryKey: queryKeys.notes.lists() });
                }
                await onError?.(error, variables, result, context);
            }
        },
        { successMessage: successMessage ?? "Note deleted" }
    );
}

export function useNoteRatingMutation(noteId: MaybeRefOrGetter<string>, options: NoteMutationOptions<RatingResponse, 1 | 2 | 3 | 4 | 5> = {}) {
    const queryClient = useQueryClient();
    const { successMessage, onSuccess, ...rest } = options;
    return useApiMutation<RatingResponse, Error, 1 | 2 | 3 | 4 | 5, unknown>(
        {
            ...rest,
            mutationFn: relevance => setNoteRating(toValue(noteId), relevance),
            onSuccess: async (data, variables, result, context) => {
                const resolvedId = toValue(noteId);
                queryClient.setQueryData<NoteResponse>(queryKeys.notes.detail(resolvedId), old => (old ? { ...old, rating: data.relevance } : old));
                await queryClient.invalidateQueries({ queryKey: queryKeys.notes.all });
                await queryClient.invalidateQueries({ queryKey: queryKeys.papers.all });
                await onSuccess?.(data, variables, result, context);
            }
        },
        { successMessage: successMessage ?? "Rating saved" }
    );
}
