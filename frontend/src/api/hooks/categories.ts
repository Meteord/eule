import { useQuery, useQueryClient, type MutationOptions } from "@tanstack/vue-query";
import { useApiMutation } from "@/composables/useApiMutation";
import { api } from "../client";
import { queryKeys } from "../queryKeys";
import type { Category, CategoryCreateRequest, CategoryListResponse } from "../types";
import type { QueryOptionsOverride } from "./papers";

export function useCategories(options: QueryOptionsOverride<CategoryListResponse> = {}) {
    return useQuery<CategoryListResponse, Error>({
        ...options,
        queryKey: queryKeys.categories.tree(),
        queryFn: ({ signal }) => api.get<CategoryListResponse>("/categories", { signal }),
        enabled: options.enabled
    });
}

export type CreateCategoryOptions = MutationOptions<Category, Error, CategoryCreateRequest, unknown> & {
    successMessage?: string;
};

export function useCreateCategory(options: CreateCategoryOptions = {}) {
    const queryClient = useQueryClient();
    const { successMessage, onSuccess, ...mutationOptions } = options;
    return useApiMutation<Category, Error, CategoryCreateRequest, unknown>(
        {
            ...mutationOptions,
            mutationFn: payload => api.post<Category>("/categories", payload),
            onSuccess: async (data, variables, onMutateResult, context) => {
                await queryClient.invalidateQueries({ queryKey: queryKeys.categories.all });
                await onSuccess?.(data, variables, onMutateResult, context);
            }
        },
        { successMessage: successMessage ?? "Category created" }
    );
}
