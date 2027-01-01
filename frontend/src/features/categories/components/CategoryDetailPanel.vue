<script setup lang="ts">
import { computed } from "vue";
import EmptyState from "@/components/EmptyState.vue";
import ErrorState from "@/components/ErrorState.vue";
import LoadingState from "@/components/LoadingState.vue";
import type { CategoryTreeNode, Paper } from "@/api/types";
import { findPath, useCategoryPapers } from "../hooks";

const props = defineProps<{
    category: CategoryTreeNode;
    tree: CategoryTreeNode[];
}>();

const emit = defineEmits<{
    addChild: [node: CategoryTreeNode];
    edit: [node: CategoryTreeNode];
    reparent: [node: CategoryTreeNode];
    delete: [node: CategoryTreeNode];
}>();

const papersQuery = useCategoryPapers(() => props.category.id);

const path = computed(() => findPath(props.tree, props.category.id));
const papers = computed<Paper[]>(() => {
    const pages = papersQuery.data.value?.pages ?? [];
    const seen = new Set<string>();
    const result: Paper[] = [];
    for (const page of pages) {
        for (const paper of page.items) {
            if (seen.has(paper.id)) continue;
            seen.add(paper.id);
            result.push(paper);
        }
    }
    return result;
});
const loading = computed(() => papersQuery.isLoading.value && papers.value.length === 0);
const error = computed(() => (papersQuery.isError.value && papers.value.length === 0 ? papersQuery.error.value : null));
const parentName = computed(() => {
    const parentId = props.category.parent_id;
    if (!parentId) return "Top level";
    const parent = path.value.length > 1 ? path.value[path.value.length - 2] : null;
    return parent?.name ?? parentId;
});
</script>

<template>
    <v-card variant="outlined" data-testid="category-detail">
        <v-card-text>
            <div class="d-flex flex-wrap align-start justify-space-between ga-2">
                <div>
                    <div class="text-caption text-medium-emphasis mb-1" data-testid="category-breadcrumb">{{ path.map(node => node.name).join(" / ") }}</div>
                    <h2 class="text-h6 mb-1">{{ category.name }}</h2>
                    <p class="text-body-2 text-medium-emphasis mb-0">Parent: {{ parentName }}</p>
                </div>
                <div class="d-flex flex-wrap ga-2">
                    <v-btn size="small" variant="outlined" prepend-icon="mdi-plus" data-testid="detail-add-child" @click="emit('addChild', category)">
                        Add child
                    </v-btn>
                    <v-btn size="small" variant="outlined" prepend-icon="mdi-pencil" data-testid="detail-edit" @click="emit('edit', category)">Edit</v-btn>
                    <v-btn size="small" variant="outlined" prepend-icon="mdi-folder-move" data-testid="detail-reparent" @click="emit('reparent', category)">
                        Move
                    </v-btn>
                    <v-btn
                        size="small"
                        variant="outlined"
                        color="error"
                        prepend-icon="mdi-delete"
                        data-testid="detail-delete"
                        @click="emit('delete', category)"
                    >
                        Delete
                    </v-btn>
                </div>
            </div>

            <p class="text-body-1 mt-3 mb-0" data-testid="category-description">
                {{ category.description || "No description" }}
            </p>

            <div class="d-flex flex-wrap align-center ga-2 mt-3">
                <v-btn size="small" variant="tonal" prepend-icon="mdi-magnify" :to="{ name: 'search', query: { category: category.id } }">
                    Search in category
                </v-btn>
                <span class="text-caption text-medium-emphasis">Includes subcategories</span>
            </div>

            <div v-if="category.children.length > 0" class="mt-4">
                <div class="text-subtitle-2 mb-1">Child categories</div>
                <div class="d-flex flex-wrap ga-2">
                    <v-chip v-for="child in category.children" :key="child.id" size="small" variant="tonal">{{ child.name }}</v-chip>
                </div>
            </div>
        </v-card-text>

        <v-divider />

        <v-card-text>
            <div class="d-flex align-center justify-space-between flex-wrap ga-2 mb-2">
                <h3 class="text-subtitle-1 mb-0">Papers in this category</h3>
                <span class="text-caption text-medium-emphasis">Includes papers in subcategories</span>
            </div>

            <LoadingState v-if="loading" label="Loading papers..." />
            <ErrorState v-else-if="error" :error="error" title="Could not load papers" retryable @retry="papersQuery.refetch()" />
            <EmptyState
                v-else-if="papers.length === 0"
                title="No papers in this category"
                description="Assign papers to this category or one of its subcategories."
                icon="mdi-file-document-outline"
            />
            <template v-else>
                <v-list density="comfortable" class="pt-0" data-testid="category-papers">
                    <v-list-item
                        v-for="paper in papers"
                        :key="paper.id"
                        :to="{ name: 'paper-detail', params: { id: paper.id } }"
                        :data-testid="`category-paper-${paper.id}`"
                    >
                        <template #title>{{ paper.title || "Untitled paper" }}</template>
                        <template #subtitle>
                            {{ [paper.year, paper.venue, paper.status].filter(Boolean).join(" · ") }}
                            <span v-if="paper.rating !== null"> · Rating: {{ paper.rating }}/5</span>
                        </template>
                    </v-list-item>
                </v-list>
                <div v-if="papersQuery.hasNextPage.value" class="d-flex justify-center mt-2">
                    <v-btn
                        variant="outlined"
                        size="small"
                        :loading="papersQuery.isFetchingNextPage.value"
                        data-testid="category-papers-load-more"
                        @click="papersQuery.fetchNextPage()"
                    >
                        Load more papers
                    </v-btn>
                </div>
            </template>
        </v-card-text>
    </v-card>
</template>
