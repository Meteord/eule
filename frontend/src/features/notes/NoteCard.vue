<script setup lang="ts">
import { computed, ref } from "vue";
import type { CategoryTreeNode, NoteResponse } from "@/api/types";
import CategoryChips from "@/features/papers/components/CategoryChips.vue";
import PaperLabel from "@/features/pickers/PaperLabel.vue";
import NoteLabel from "@/features/pickers/NoteLabel.vue";
import RatingInput from "@/features/ratings/RatingInput.vue";
import { plainTextPreview } from "@/features/markdown/markdown";
import DetachedAlert from "./DetachedAlert.vue";
import { describeNoteMutationError } from "./errors";
import { useDeleteNote, useNoteRatingMutation } from "./hooks";
import { noteKindLabel } from "./notePayload";
import { useNoteEditor } from "./useNoteEditor";
import NoteTree from "./NoteTree.vue";

const props = withDefaults(
    defineProps<{
        note: NoteResponse;
        categories: CategoryTreeNode[];
        paperId?: string;
        paperTitle?: string;
        depth?: number;
    }>(),
    { paperId: undefined, paperTitle: undefined, depth: 0 }
);

const editor = useNoteEditor();
const deleteMutation = useDeleteNote();
const ratingMutation = useNoteRatingMutation(() => props.note.id);

const confirmDelete = ref(false);
const deleteError = ref("");
const childrenOpen = ref(false);

const preview = computed(() => plainTextPreview(props.note.body, 200));
const kindLabel = computed(() => noteKindLabel(props.note.kind));
const parentLabel = computed(() => {
    const note = props.note;
    if (note.parent.type === "paper" && props.paperTitle) return `Paper: ${props.paperTitle}`;
    return undefined;
});

function editContext() {
    return {
        parent: { ...props.note.parent },
        label: parentLabel.value,
        paperId: props.paperId,
        paperTitle: props.paperTitle
    };
}

function edit() {
    editor.openEdit(props.note, editContext());
}

function reattach() {
    editor.openEdit(props.note, editContext());
}

function addSubnote() {
    editor.openCreate({
        parent: { type: "note", id: props.note.id },
        label: `Note: ${props.note.title}`,
        paperId: props.paperId,
        paperTitle: props.paperTitle
    });
}

function requestDelete() {
    deleteError.value = "";
    confirmDelete.value = true;
}

async function confirmDeleteNote() {
    if (deleteMutation.isPending.value) return;
    deleteError.value = "";
    try {
        await deleteMutation.mutateAsync(props.note.id);
        confirmDelete.value = false;
        if (props.note.id) childrenOpen.value = false;
    } catch (error) {
        deleteError.value = describeNoteMutationError(error).message;
    }
}

async function rate(value: 1 | 2 | 3 | 4 | 5) {
    try {
        await ratingMutation.mutateAsync(value);
    } catch {
        // Mutation errors are surfaced in the snackbar; keep the previous rating.
    }
}
</script>

<template>
    <v-card variant="outlined" class="mb-2" :data-testid="`note-card-${note.id}`">
        <v-card-text class="py-3">
            <div class="d-flex align-start justify-space-between flex-wrap ga-2">
                <div class="flex-grow-1 min-width-0">
                    <div class="d-flex align-center flex-wrap ga-2">
                        <v-chip size="x-small" color="secondary" variant="flat">{{ kindLabel }}</v-chip>
                        <span class="text-subtitle-2 font-weight-medium">{{ note.title }}</span>
                    </div>
                    <p v-if="preview" class="text-body-2 mt-1 mb-0">{{ preview }}</p>
                </div>
                <div class="d-flex flex-wrap ga-1">
                    <v-btn size="small" variant="text" prepend-icon="mdi-pencil" :data-testid="`edit-note-${note.id}`" @click="edit">Edit</v-btn>
                    <v-btn size="small" variant="text" prepend-icon="mdi-plus" :data-testid="`add-subnote-${note.id}`" @click="addSubnote">Subnote</v-btn>
                    <v-btn size="small" variant="text" color="error" prepend-icon="mdi-delete" :data-testid="`delete-note-${note.id}`" @click="requestDelete">
                        Delete
                    </v-btn>
                </div>
            </div>

            <DetachedAlert :note="note" @reattach="reattach" />

            <div class="d-flex flex-wrap align-center ga-3 mt-2">
                <RatingInput :model-value="note.rating" :pending="ratingMutation.isPending.value" :test-id="`note-${note.id}-rating`" @set="rate" />
                <v-btn
                    size="small"
                    variant="text"
                    :aria-expanded="childrenOpen"
                    :data-testid="`toggle-subnotes-${note.id}`"
                    @click="childrenOpen = !childrenOpen"
                >
                    {{ childrenOpen ? "Hide subnotes" : "Subnotes" }}
                </v-btn>
            </div>

            <CategoryChips :category-ids="note.category_ids" :categories="categories" :target="{ type: 'note', id: note.id }" />

            <div v-if="note.citations.length > 0" class="d-flex flex-wrap align-center ga-2 mt-2">
                <span class="text-caption text-medium-emphasis">Cites:</span>
                <PaperLabel v-for="paperId in note.citations" :key="paperId" :id="paperId" />
            </div>

            <div v-if="note.links.length > 0" class="d-flex flex-wrap align-center ga-2 mt-2">
                <span class="text-caption text-medium-emphasis">Links:</span>
                <span v-for="link in note.links" :key="`${link.type}-${link.note_id}`" class="d-inline-flex align-center ga-1">
                    <v-chip size="x-small" variant="outlined">{{ link.type }}</v-chip>
                    <NoteLabel :id="link.note_id" />
                </span>
            </div>
        </v-card-text>

        <div v-if="childrenOpen" class="pa-3 pt-0">
            <NoteTree
                :parent="{ type: 'note', id: note.id }"
                :categories="categories"
                :paper-id="paperId"
                :paper-title="paperTitle"
                :depth="depth + 1"
                :anchor-label="`Note: ${note.title}`"
                nested
            />
        </div>

        <v-dialog v-model="confirmDelete" max-width="520">
            <v-card title="Delete note">
                <v-card-text>
                    <p>
                        Delete “{{ note.title }}”? This cannot be undone. Links pointing to this note will also be removed. Notes attached under this note must
                        be moved or deleted first.
                    </p>
                    <v-alert v-if="deleteError" type="error" variant="tonal" class="mt-3" data-testid="note-delete-error">{{ deleteError }}</v-alert>
                </v-card-text>
                <v-card-actions>
                    <v-spacer />
                    <v-btn variant="text" @click="confirmDelete = false">Cancel</v-btn>
                    <v-btn color="error" :loading="deleteMutation.isPending.value" data-testid="confirm-delete-note" @click="confirmDeleteNote">Delete</v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>
    </v-card>
</template>
