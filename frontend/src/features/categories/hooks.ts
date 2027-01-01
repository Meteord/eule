import { computed, toValue, type MaybeRefOrGetter } from "vue";
import { useInfiniteQuery, useQuery, useQueryClient, type InfiniteData, type MutationOptions } from "@tanstack/vue-query";
import { useApiMutation } from "@/composables/useApiMutation";
import { api } from "@/api/client";
import { queryKeys } from "@/api/queryKeys";
import type { Category, CategoryCreateRequest, CategoryListResponse, CategoryResponse, CategoryUpdateRequest, PaperListResponse } from "@/api/types";
import type { QueryOptionsOverride } from "@/api/hooks/papers";
import {
    addNoteCategory,
    addPaperCategory,
    createCategory,
    deleteCategory,
    listCategories,
    listCategoryPapers,
    removeNoteCategory,
    removePaperCategory,
    updateCategory
} from "@/api/categories";

export {
    ancestorIds,
    categoryNameMap,
    descendantIds,
    findNode,
    findPath,
    flattenCategoryTree,
    flattenTree,
    type FlatCategory,
    type FlatCategoryNode
} from "./categoryTree";

export function useCategoriesQuery(options: QueryOptionsOverride<CategoryListResponse> = {}) {
    return useQuery<CategoryListResponse, Error>({
        ...options,
        queryKey: computed(() => queryKeys.categories.tree()),
        queryFn: ({ signal }) => listCategories(signal),
        enabled: computed(() => (options.enabled === undefined ? true : Boolean(toValue(options.enabled)))),
        staleTime: 60_000,
        retry: false
    });
}

export const CATEGORY_PAGE_SIZE = 20;

export function useCategoryPapers(categoryId: MaybeRefOrGetter<string | null>, enabled?: MaybeRefOrGetter<boolean>) {
    const resolvedId = computed(() => toValue(categoryId));
    return useInfiniteQuery<PaperListResponse, Error, InfiniteData<PaperListResponse, number>, readonly unknown[], number>({
        queryKey: computed(() => queryKeys.categories.categoryPapers(resolvedId.value ?? "")),
        queryFn: ({ pageParam, signal }) => listCategoryPapers(resolvedId.value ?? "", { limit: CATEGORY_PAGE_SIZE, offset: pageParam }, signal),
        initialPageParam: 0,
        getNextPageParam: lastPage => {
            const nextOffset = lastPage.offset + lastPage.items.length;
            if (lastPage.items.length === 0 || nextOffset >= lastPage.total) return undefined;
            return nextOffset;
        },
        enabled: computed(() => Boolean(resolvedId.value) && (enabled === undefined ? true : Boolean(toValue(enabled)))),
        retry: false
    });
}

type CategoryMutationOptions<TData, TVariables> = MutationOptions<TData, Error, TVariables, unknown> & {
    successMessage?: string;
};

export function useCreateCategory(options: CategoryMutationOptions<CategoryResponse, CategoryCreateRequest> = {}) {
    const queryClient = useQueryClient();
    const { successMessage, onSuccess, ...rest } = options;
    return useApiMutation<CategoryResponse, Error, CategoryCreateRequest, unknown>(
        {
            ...rest,
            mutationFn: payload => createCategory(payload),
            onSuccess: async (data, variables, result, context) => {
                await Promise.all([
                    queryClient.invalidateQueries({ queryKey: queryKeys.categories.all }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.searchAll })
                ]);
                await onSuccess?.(data, variables, result, context);
            }
        },
        { successMessage: successMessage ?? "Category created" }
    );
}

export function useUpdateCategory(options: CategoryMutationOptions<CategoryResponse, { id: string; body: CategoryUpdateRequest }> = {}) {
    const queryClient = useQueryClient();
    const { successMessage, onSuccess, ...rest } = options;
    return useApiMutation<CategoryResponse, Error, { id: string; body: CategoryUpdateRequest }, unknown>(
        {
            ...rest,
            mutationFn: ({ id, body }) => updateCategory(id, body),
            onSuccess: async (data, variables, result, context) => {
                await Promise.all([
                    queryClient.invalidateQueries({ queryKey: queryKeys.categories.all }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.searchAll }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.papers.all })
                ]);
                await onSuccess?.(data, variables, result, context);
            }
        },
        { successMessage: successMessage ?? "Category updated" }
    );
}

export function useDeleteCategory(options: CategoryMutationOptions<void, string> = {}) {
    const queryClient = useQueryClient();
    const { successMessage, onSuccess, ...rest } = options;
    return useApiMutation<void, Error, string, unknown>(
        {
            ...rest,
            mutationFn: id => deleteCategory(id),
            onSuccess: async (data, variables, result, context) => {
                await Promise.all([
                    queryClient.invalidateQueries({ queryKey: queryKeys.categories.all }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.papers.all }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.notes.all }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.searchAll })
                ]);
                await onSuccess?.(data, variables, result, context);
            }
        },
        { successMessage: successMessage ?? "Category deleted" }
    );
}

export function useAddPaperCategory(options: CategoryMutationOptions<void, { paperId: string; categoryId: string }> = {}) {
    const queryClient = useQueryClient();
    const { successMessage, onSuccess, ...rest } = options;
    return useApiMutation<void, Error, { paperId: string; categoryId: string }, unknown>(
        {
            ...rest,
            mutationFn: ({ paperId, categoryId }) => addPaperCategory(paperId, categoryId),
            onSuccess: async (data, variables, result, context) => {
                await Promise.all([
                    queryClient.invalidateQueries({ queryKey: queryKeys.papers.all }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.categories.all }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.searchAll })
                ]);
                await onSuccess?.(data, variables, result, context);
            }
        },
        { successMessage }
    );
}

export function useRemovePaperCategory(options: CategoryMutationOptions<void, { paperId: string; categoryId: string }> = {}) {
    const queryClient = useQueryClient();
    const { successMessage, onSuccess, ...rest } = options;
    return useApiMutation<void, Error, { paperId: string; categoryId: string }, unknown>(
        {
            ...rest,
            mutationFn: ({ paperId, categoryId }) => removePaperCategory(paperId, categoryId),
            onSuccess: async (data, variables, result, context) => {
                await Promise.all([
                    queryClient.invalidateQueries({ queryKey: queryKeys.papers.all }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.categories.all }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.searchAll })
                ]);
                await onSuccess?.(data, variables, result, context);
            }
        },
        { successMessage }
    );
}

export function useAddNoteCategory(options: CategoryMutationOptions<void, { noteId: string; categoryId: string }> = {}) {
    const queryClient = useQueryClient();
    const { successMessage, onSuccess, ...rest } = options;
    return useApiMutation<void, Error, { noteId: string; categoryId: string }, unknown>(
        {
            ...rest,
            mutationFn: ({ noteId, categoryId }) => addNoteCategory(noteId, categoryId),
            onSuccess: async (data, variables, result, context) => {
                await Promise.all([
                    queryClient.invalidateQueries({ queryKey: queryKeys.notes.all }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.categories.all }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.searchAll })
                ]);
                await onSuccess?.(data, variables, result, context);
            }
        },
        { successMessage }
    );
}

export function useRemoveNoteCategory(options: CategoryMutationOptions<void, { noteId: string; categoryId: string }> = {}) {
    const queryClient = useQueryClient();
    const { successMessage, onSuccess, ...rest } = options;
    return useApiMutation<void, Error, { noteId: string; categoryId: string }, unknown>(
        {
            ...rest,
            mutationFn: ({ noteId, categoryId }) => removeNoteCategory(noteId, categoryId),
            onSuccess: async (data, variables, result, context) => {
                await Promise.all([
                    queryClient.invalidateQueries({ queryKey: queryKeys.notes.all }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.categories.all }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.searchAll })
                ]);
                await onSuccess?.(data, variables, result, context);
            }
        },
        { successMessage }
    );
}

export function categoryMutationError(error: unknown): string {
    if (error instanceof Error) return error.message;
    return "Category request failed";
}

// Legacy alias for the placeholder API hook consumers.
export async function fetchCategoryTree(): Promise<CategoryListResponse> {
    return api.get<CategoryListResponse>("/categories");
}

export type { Category };
