<script setup lang="ts">
import { computed, ref } from "vue";
import type { CategoryTreeNode } from "@/api/types";
import {
    categoryNameMap,
    flattenTree,
    useAddNoteCategory,
    useAddPaperCategory,
    useRemoveNoteCategory,
    useRemovePaperCategory
} from "@/features/categories/hooks";

const props = withDefaults(
    defineProps<{
        categoryIds: string[];
        categories: CategoryTreeNode[];
        target?: { type: "paper" | "note"; id: string };
        editable?: boolean;
    }>(),
    {
        target: undefined,
        editable: undefined
    }
);

const names = computed(() => categoryNameMap(props.categories));
const canEdit = computed(() => props.editable ?? Boolean(props.target));
const adding = ref(false);
const pendingId = ref<string | null>(null);

const addPaper = useAddPaperCategory();
const removePaper = useRemovePaperCategory();
const addNote = useAddNoteCategory();
const removeNote = useRemoveNoteCategory();

const resolved = computed(() =>
    props.categoryIds.map(id => ({
        id,
        label: names.value.get(id) ?? (id.length > 12 ? `${id.slice(0, 8)}…` : id),
        unknown: !names.value.has(id)
    }))
);

const available = computed(() => {
    const assigned = new Set(props.categoryIds);
    return flattenTree(props.categories)
        .filter(item => !assigned.has(item.id))
        .map(item => ({ id: item.id, label: item.path }));
});

const isPending = computed(() => pendingId.value !== null);

async function addCategory(categoryId: string) {
    if (!props.target || pendingId.value) return;
    pendingId.value = categoryId;
    try {
        if (props.target.type === "paper") {
            await addPaper.mutateAsync({ paperId: props.target.id, categoryId });
        } else {
            await addNote.mutateAsync({ noteId: props.target.id, categoryId });
        }
        adding.value = false;
    } catch {
        // Errors are surfaced via the snackbar by the mutation hook.
    } finally {
        pendingId.value = null;
    }
}

async function removeCategory(categoryId: string) {
    if (!props.target || pendingId.value) return;
    pendingId.value = categoryId;
    try {
        if (props.target.type === "paper") {
            await removePaper.mutateAsync({ paperId: props.target.id, categoryId });
        } else {
            await removeNote.mutateAsync({ noteId: props.target.id, categoryId });
        }
    } catch {
        // Errors are surfaced via the snackbar by the mutation hook.
    } finally {
        pendingId.value = null;
    }
}
</script>

<template>
    <div v-if="resolved.length > 0 || canEdit" class="d-flex flex-wrap align-center ga-2 mt-2" data-testid="category-chips">
        <v-chip
            v-for="category in resolved"
            :key="category.id"
            size="small"
            variant="tonal"
            :color="category.unknown ? 'warning' : 'secondary'"
            :closable="canEdit && !isPending"
            :data-testid="`category-chip-${category.id}`"
            @click:close="removeCategory(category.id)"
        >
            {{ category.label }}
        </v-chip>

        <template v-if="canEdit && target">
            <v-btn size="small" variant="text" prepend-icon="mdi-plus" :disabled="isPending" data-testid="add-category-button" @click="adding = !adding">
                Add category
            </v-btn>
            <div v-if="adding" class="w-100 mt-1 pa-2 border rounded" data-testid="add-category-panel">
                <div v-if="categories.length === 0" class="text-caption text-medium-emphasis">Categories unavailable.</div>
                <div v-else-if="available.length === 0" class="text-caption text-medium-emphasis">All categories are already assigned.</div>
                <div v-else class="d-flex flex-wrap ga-2">
                    <v-btn
                        v-for="category in available"
                        :key="category.id"
                        size="small"
                        variant="outlined"
                        :loading="pendingId === category.id"
                        :data-testid="`add-category-${category.id}`"
                        @click="addCategory(category.id)"
                    >
                        {{ category.label }}
                    </v-btn>
                </div>
            </div>
        </template>
    </div>
</template>
