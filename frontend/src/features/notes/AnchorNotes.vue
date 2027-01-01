<script setup lang="ts">
import { ref } from "vue";
import type { CategoryTreeNode, NoteParent } from "@/api/types";
import NoteTree from "./NoteTree.vue";
import { useNoteEditor } from "./useNoteEditor";

const props = withDefaults(
    defineProps<{
        parent: NoteParent;
        label: string;
        paperId: string;
        paperTitle?: string;
        categories: CategoryTreeNode[];
    }>(),
    { paperTitle: undefined }
);

const editor = useNoteEditor();
const expanded = ref(false);

function toggle() {
    expanded.value = !expanded.value;
}

function addNote() {
    expanded.value = true;
    editor.openCreate({
        parent: { ...props.parent },
        label: props.label,
        paperId: props.paperId,
        paperTitle: props.paperTitle
    });
}
</script>

<template>
    <div class="mt-3" :data-testid="`anchor-notes-${parent.type}-${parent.id}`">
        <div class="d-flex flex-wrap align-center ga-2">
            <v-btn size="small" variant="text" :aria-expanded="expanded" @click="toggle">
                {{ expanded ? "Hide notes" : "Notes" }}
            </v-btn>
            <v-btn size="small" variant="text" prepend-icon="mdi-plus" @click="addNote">Add note</v-btn>
        </div>
        <div v-if="expanded" class="mt-2">
            <NoteTree :parent="parent" :categories="categories" :paper-id="paperId" :paper-title="paperTitle" :anchor-label="label" nested />
        </div>
    </div>
</template>
