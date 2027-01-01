<script setup lang="ts">
import { formatApiError } from "@/api/client";
import ErrorState from "@/components/ErrorState.vue";
import EmptyState from "@/components/EmptyState.vue";
import LoadingState from "@/components/LoadingState.vue";
import type { CategoryTreeNode, NoteResponse } from "@/api/types";
import CategoryChips from "./CategoryChips.vue";
import PaginationControls from "@/features/content/components/PaginationControls.vue";

withDefaults(
    defineProps<{
        items: NoteResponse[];
        total: number;
        limit: number;
        offset: number;
        categories?: CategoryTreeNode[];
        loading?: boolean;
        fetching?: boolean;
        error?: unknown | null;
    }>(),
    {
        categories: () => [],
        loading: false,
        fetching: false
    }
);

const emit = defineEmits<{ retry: []; page: [offset: number] }>();

function previewBody(body: string): string {
    const collapsed = body.replace(/\s+/g, " ").trim();
    if (collapsed.length <= 200) return collapsed;
    return `${collapsed.slice(0, 197)}...`;
}

function detachedLabel(note: NoteResponse): string | null {
    if (!note.detached_from_type) return null;
    return `Detached from ${note.detached_from_type}${note.detached_from_label ? `: ${note.detached_from_label}` : ""}`;
}
</script>

<template>
    <div data-testid="paper-notes">
        <h2 class="text-subtitle-1 mb-3">Notes</h2>
        <LoadingState v-if="loading && items.length === 0" label="Loading notes..." />
        <ErrorState v-else-if="error && items.length === 0" :error="error" retryable @retry="emit('retry')" />
        <template v-else>
            <v-alert v-if="error" type="error" variant="tonal" class="mb-3">
                <div class="d-flex align-center justify-space-between flex-wrap ga-2">
                    <span>{{ formatApiError(error) }}</span>
                    <v-btn variant="text" color="error" @click="emit('retry')">Retry</v-btn>
                </div>
            </v-alert>
            <v-progress-linear v-if="fetching && items.length > 0" indeterminate color="primary" class="mb-3" />
            <EmptyState v-if="items.length === 0" title="No notes on this paper yet" icon="mdi-note-text-outline" />
            <template v-else>
                <v-card v-for="note in items" :key="note.id" variant="outlined" class="mb-2" data-testid="note-row">
                    <v-card-text class="py-3">
                        <div class="d-flex align-center flex-wrap ga-2">
                            <v-chip size="x-small" color="secondary" variant="flat">{{ note.kind }}</v-chip>
                            <span class="text-subtitle-2 font-weight-medium">{{ note.title }}</span>
                            <span v-if="note.rating !== null" class="text-caption text-medium-emphasis">Rating: {{ note.rating }}/5</span>
                        </div>
                        <p class="text-body-2 mt-1 mb-0">{{ previewBody(note.body) }}</p>
                        <p v-if="detachedLabel(note)" class="text-caption text-medium-emphasis mt-1 mb-0">{{ detachedLabel(note) }}</p>
                        <CategoryChips v-if="note.category_ids.length > 0" :category-ids="note.category_ids" :categories="categories" />
                    </v-card-text>
                </v-card>
                <PaginationControls :total="total" :limit="limit" :offset="offset" :disabled="fetching" @change="offset => emit('page', offset)" />
            </template>
        </template>
    </div>
</template>
