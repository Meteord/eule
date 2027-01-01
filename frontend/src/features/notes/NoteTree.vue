<script setup lang="ts">
import { computed } from "vue";
import EmptyState from "@/components/EmptyState.vue";
import ErrorState from "@/components/ErrorState.vue";
import LoadingState from "@/components/LoadingState.vue";
import type { CategoryTreeNode, NoteParent, NoteResponse } from "@/api/types";
import NoteCard from "./NoteCard.vue";
import { useNotesByParent } from "./hooks";
import { useNoteEditor } from "./useNoteEditor";

const props = withDefaults(
    defineProps<{
        parent: NoteParent;
        categories: CategoryTreeNode[];
        paperId?: string;
        paperTitle?: string;
        anchorLabel?: string;
        depth?: number;
        nested?: boolean;
    }>(),
    {
        paperId: undefined,
        paperTitle: undefined,
        anchorLabel: undefined,
        depth: 0,
        nested: false
    }
);

const editor = useNoteEditor();
const query = useNotesByParent(() => props.parent);

const items = computed<NoteResponse[]>(() => {
    const pages = query.data.value?.pages ?? [];
    const seen = new Set<string>();
    const result: NoteResponse[] = [];
    for (const page of pages) {
        for (const note of page.items) {
            if (seen.has(note.id)) continue;
            seen.add(note.id);
            result.push(note);
        }
    }
    return result;
});

const loading = computed(() => query.isLoading.value && items.value.length === 0);
const error = computed(() => (query.isError.value && items.value.length === 0 ? query.error.value : null));

function createNote() {
    const label =
        props.anchorLabel ?? (props.parent.type === "paper" && props.paperTitle ? `Paper: ${props.paperTitle}` : `${props.parent.type}: ${props.parent.id}`);
    editor.openCreate({
        parent: { ...props.parent },
        label,
        paperId: props.paperId,
        paperTitle: props.paperTitle
    });
}

function loadMore() {
    if (query.hasNextPage.value && !query.isFetchingNextPage.value) void query.fetchNextPage();
}
</script>

<template>
    <div :data-testid="nested ? `note-tree-child-${parent.id}` : `note-tree-${parent.type}-${parent.id}`">
        <div v-if="!nested" class="d-flex align-center justify-space-between flex-wrap ga-2 mb-3">
            <h2 class="text-subtitle-1 mb-0">Notes</h2>
            <v-btn color="primary" variant="tonal" size="small" prepend-icon="mdi-plus" data-testid="new-note-button" @click="createNote"> New note </v-btn>
        </div>
        <LoadingState v-if="loading" label="Loading notes..." />
        <ErrorState v-else-if="error" :error="error" title="Could not load notes" retryable @retry="query.refetch()" />
        <template v-else>
            <EmptyState
                v-if="items.length === 0"
                :title="nested ? 'No subnotes yet' : 'No notes here yet'"
                description="Create a note to capture an observation, claim, annotation or summary."
                icon="mdi-note-text-outline"
            />
            <template v-else>
                <NoteCard
                    v-for="note in items"
                    :key="note.id"
                    :note="note"
                    :categories="categories"
                    :paper-id="paperId"
                    :paper-title="paperTitle"
                    :depth="depth"
                />
                <div v-if="query.hasNextPage.value" class="d-flex justify-center mt-2">
                    <v-btn variant="outlined" size="small" :loading="query.isFetchingNextPage.value" data-testid="load-more-notes" @click="loadMore">
                        Load more notes
                    </v-btn>
                </div>
            </template>
        </template>
    </div>
</template>
