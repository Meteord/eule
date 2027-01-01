import { computed, toValue } from "vue";
import { useQuery } from "@tanstack/vue-query";
import { api } from "@/api/client";
import { queryKeys } from "@/api/queryKeys";
import type { CategoryListResponse, CategoryTreeNode } from "@/api/types";
import type { QueryOptionsOverride } from "@/api/hooks/papers";

export interface FlatCategory {
    id: string;
    name: string;
    depth: number;
    path: string;
}

export function flattenCategoryTree(nodes: CategoryTreeNode[], depth = 0, parentPath = ""): FlatCategory[] {
    const result: FlatCategory[] = [];
    for (const node of nodes) {
        const path = parentPath ? `${parentPath} / ${node.name}` : node.name;
        result.push({ id: node.id, name: node.name, depth, path });
        if (node.children.length > 0) {
            result.push(...flattenCategoryTree(node.children, depth + 1, path));
        }
    }
    return result;
}

export function categoryNameMap(nodes: CategoryTreeNode[]): Map<string, string> {
    const map = new Map<string, string>();
    const visit = (items: CategoryTreeNode[]) => {
        for (const node of items) {
            map.set(node.id, node.name);
            visit(node.children);
        }
    };
    visit(nodes);
    return map;
}

export function useCategoriesQuery(options: QueryOptionsOverride<CategoryListResponse> = {}) {
    return useQuery<CategoryListResponse, Error>({
        ...options,
        queryKey: computed(() => queryKeys.categories.tree()),
        queryFn: ({ signal }) => api.get<CategoryListResponse>("/categories", { signal }),
        enabled: computed(() => (options.enabled === undefined ? true : Boolean(toValue(options.enabled)))),
        staleTime: 60_000,
        retry: false
    });
}
