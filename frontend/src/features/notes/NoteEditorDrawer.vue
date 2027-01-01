<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";

import { useCategoriesQuery } from "@/features/categories/hooks";
import MarkdownEditor from "@/features/markdown/MarkdownEditor.vue";
import CitationPicker from "@/features/pickers/CitationPicker.vue";
import LinksEditor from "@/features/pickers/LinksEditor.vue";
import ParentPicker from "@/features/pickers/ParentPicker.vue";
import RatingInput from "@/features/ratings/RatingInput.vue";
import CategoryChips from "@/features/papers/components/CategoryChips.vue";
import type { NoteKind, NoteLink, NoteParent } from "@/api/types";
import { describeNoteMutationError } from "./errors";
import { useCreateNote, useNoteRatingMutation, useUpdateNote } from "./hooks";
import { buildCreatePayload, buildUpdatePayload, hasFormErrors, validateNoteForm, type NoteFormErrors, type NoteFormState } from "./notePayload";
import { useNoteEditor } from "./useNoteEditor";

const editor = useNoteEditor();
const state = editor.state;

const KIND_ITEMS = [
    { title: "Note", value: "note" },
    { title: "Claim", value: "claim" },
    { title: "Annotation", value: "annotation" },
    { title: "Summary", value: "summary" }
];

const form = reactive<NoteFormState>({
    kind: "note",
    title: "",
    body: "",
    parent: { type: "paper", id: "" },
    citations: [],
    links: []
});

const confirmReattach = ref(false);
const clientErrors = reactive<NoteFormErrors>({});
const serverError = ref("");
const serverFieldErrors = ref<Record<string, string>>({});
const initializedKey = ref("");

const createMutation = useCreateNote();
const updateMutation = useUpdateNote();
const categoriesQuery = useCategoriesQuery();

const categories = computed(() => categoriesQuery.data.value?.items ?? []);
const isEdit = computed(() => state.mode === "edit");
const initialNote = computed(() => state.initialNote);
const currentNoteId = computed(() => state.noteId);
const pending = computed(() => createMutation.isPending.value || updateMutation.isPending.value);

const paperId = computed(
    () =>
        state.context?.paperId ??
        (form.parent.type === "paper" ? form.parent.id : initialNote.value?.parent.type === "paper" ? initialNote.value.parent.id : undefined)
);
const paperTitle = computed(() => state.context?.paperTitle);
const parentLabel = computed(() => {
    const context = state.context;
    if (context && context.parent.type === form.parent.type && context.parent.id === form.parent.id) return context.label;
    return undefined;
});
const detachedLabel = computed(() => {
    const note = initialNote.value;
    if (!note || !note.detached_from_type) return null;
    const anchor = note.detached_from_label ? `: ${note.detached_from_label}` : "";
    return `Detached from ${note.detached_from_type}${anchor}`;
});

const noteRatingMutation = useNoteRatingMutation(() => currentNoteId.value ?? "");

const titleError = computed(() => clientErrors.title || serverFieldErrors.value.title || "");
const parentError = computed(() => clientErrors.parent || serverFieldErrors.value.parent || "");
const linksError = computed(() => clientErrors.links || serverFieldErrors.value.links || "");
const citationsError = computed(() => clientErrors.citations || serverFieldErrors.value.citations || "");
const showErrorAlert = computed(() => Boolean(serverError.value));

function initForm() {
    const key = `${state.open}:${state.mode}:${state.noteId ?? "new"}:${state.initialNote?.updated_at ?? ""}`;
    if (key === initializedKey.value) return;
    initializedKey.value = key;

    serverError.value = "";
    serverFieldErrors.value = {};
    clientErrors.title = undefined;
    clientErrors.parent = undefined;
    clientErrors.links = undefined;
    confirmReattach.value = false;

    if (state.mode === "edit" && state.initialNote) {
        const note = state.initialNote;
        Object.assign(form, {
            kind: note.kind,
            title: note.title,
            body: note.body,
            parent: { ...note.parent },
            citations: [...note.citations],
            links: note.links.map(link => ({ ...link }))
        });
        return;
    }

    const parent: NoteParent = state.context?.parent ?? { type: "paper", id: "" };
    Object.assign(form, {
        kind: "note" as NoteKind,
        title: "",
        body: "",
        parent: { ...parent },
        citations: [],
        links: []
    });
}

watch(
    () => [state.open, state.mode, state.noteId, state.initialNote] as const,
    () => {
        if (state.open) {
            initForm();
        } else {
            initializedKey.value = "";
        }
    },
    { immediate: true }
);

function setParent(parent: NoteParent) {
    form.parent = parent;
    clientErrors.parent = undefined;
    serverFieldErrors.value = { ...serverFieldErrors.value, parent: "" };
}

function setLinks(links: NoteLink[]) {
    form.links = links;
    clientErrors.links = undefined;
}

function clearClientErrors() {
    clientErrors.title = undefined;
    clientErrors.parent = undefined;
    clientErrors.links = undefined;
}

async function save() {
    if (pending.value) return;
    clearClientErrors();
    serverError.value = "";
    serverFieldErrors.value = {};

    const errors = validateNoteForm(form, currentNoteId.value);
    if (hasFormErrors(errors)) {
        Object.assign(clientErrors, errors);
        return;
    }

    try {
        if (isEdit.value && initialNote.value) {
            const payload = buildUpdatePayload(initialNote.value, form, confirmReattach.value);
            if (Object.keys(payload).length === 0) {
                editor.close();
                return;
            }
            await updateMutation.mutateAsync({ id: initialNote.value.id, body: payload });
        } else {
            await createMutation.mutateAsync(buildCreatePayload(form));
        }
        editor.close();
    } catch (error) {
        const described = describeNoteMutationError(error);
        serverError.value = described.message;
        if (described.fieldErrors) serverFieldErrors.value = described.fieldErrors;
    }
}

async function rateNote(value: 1 | 2 | 3 | 4 | 5) {
    if (!currentNoteId.value) return;
    try {
        await noteRatingMutation.mutateAsync(value);
        if (state.initialNote) state.initialNote = { ...state.initialNote, rating: value };
    } catch {
        // Mutation errors are surfaced in the snackbar; keep the previous rating.
    }
}

function close() {
    editor.close();
}

function onModelValue(value: boolean) {
    if (!value) close();
}
</script>

<template>
    <v-navigation-drawer
        :model-value="state.open"
        temporary
        disable-route-watcher
        location="right"
        width="640"
        class="note-editor-drawer"
        data-testid="note-editor-drawer"
        @update:model-value="onModelValue"
    >
        <div class="d-flex flex-column h-100">
            <div class="d-flex align-center justify-space-between pa-4 pb-2">
                <h2 class="text-h6 mb-0">{{ isEdit ? "Edit note" : "New note" }}</h2>
                <v-btn icon variant="text" aria-label="Close note editor" data-testid="note-editor-close" @click="close">
                    <v-icon>mdi-close</v-icon>
                </v-btn>
            </div>

            <div class="flex-grow-1 overflow-y-auto px-4 pb-4">
                <div v-if="state.loading" class="d-flex justify-center pa-6">
                    <v-progress-circular indeterminate color="primary" />
                </div>
                <template v-else>
                    <v-alert v-if="showErrorAlert" type="error" variant="tonal" class="mb-3" data-testid="note-editor-error">
                        {{ serverError }}
                    </v-alert>

                    <v-alert v-if="detachedLabel" type="warning" variant="tonal" density="compact" class="mb-3" data-testid="detached-alert">
                        <div class="font-weight-medium">{{ detachedLabel }}</div>
                        <div v-if="initialNote?.detached_from_snapshot" class="text-caption mt-1">{{ initialNote.detached_from_snapshot }}</div>
                        <v-checkbox
                            v-model="confirmReattach"
                            label="Keep this note on its current paper (confirm reattachment)"
                            density="compact"
                            hide-details
                            class="mt-2"
                            data-testid="confirm-reattach"
                        />
                    </v-alert>

                    <form class="d-flex flex-column ga-3" @submit.prevent="save">
                        <v-select v-model="form.kind" :items="KIND_ITEMS" label="Kind" data-testid="note-kind" hide-details />
                        <v-text-field
                            v-model="form.title"
                            label="Title"
                            maxlength="300"
                            counter
                            autocomplete="off"
                            :error-messages="titleError"
                            data-testid="note-title"
                            hide-details="auto"
                        />
                        <MarkdownEditor v-model="form.body" label="Body" :error-messages="serverFieldErrors.body ?? []" />

                        <div>
                            <div class="text-subtitle-2 mb-1">Parent</div>
                            <ParentPicker
                                :model-value="form.parent"
                                :paper-id="paperId"
                                :paper-title="paperTitle"
                                :current-label="parentLabel"
                                :current-note-id="currentNoteId"
                                :error="parentError"
                                @update:model-value="setParent"
                            />
                        </div>

                        <div>
                            <div class="text-subtitle-2 mb-1">Citations</div>
                            <CitationPicker v-model="form.citations" :error="citationsError" />
                        </div>

                        <div>
                            <div class="text-subtitle-2 mb-1">Typed links</div>
                            <LinksEditor :model-value="form.links" :current-note-id="currentNoteId" :error="linksError" @update:model-value="setLinks" />
                        </div>

                        <template v-if="isEdit && initialNote">
                            <div>
                                <div class="text-subtitle-2 mb-1">Rating</div>
                                <RatingInput
                                    :model-value="initialNote.rating"
                                    :pending="noteRatingMutation.isPending.value"
                                    test-id="note-rating"
                                    @set="rateNote"
                                />
                            </div>
                            <div>
                                <div class="text-subtitle-2 mb-1">Categories</div>
                                <CategoryChips
                                    :category-ids="initialNote.category_ids"
                                    :categories="categories"
                                    :target="{ type: 'note', id: initialNote.id }"
                                />
                            </div>
                        </template>
                        <v-alert v-else type="info" variant="tonal" density="compact">
                            Rating and categories become available after the note is saved.
                        </v-alert>
                    </form>
                </template>
            </div>

            <div class="d-flex justify-end ga-2 pa-4 border-t">
                <v-btn variant="text" :disabled="pending" @click="close">Cancel</v-btn>
                <v-btn color="primary" :loading="pending" :disabled="state.loading" data-testid="note-save" @click="save">
                    {{ isEdit ? "Save" : "Create note" }}
                </v-btn>
            </div>
        </div>
    </v-navigation-drawer>
</template>
